"""“다 풀었어요”부터 채점·힌트·재도전·풀이·취약점까지의 흐름을 실제 Neo4j로 시험한다."""
import re
import sys
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import pytest
import yaml

from assistant_hmi.mock_manager import read_intent
from assistant_hmi.server import load_yaml
from assistant_hmi.textbook import save_grades, save_hint
from helpers import NOW, OPERATOR, SOCKET, ask, begin, login, reply, solve, wait

DONE = '다 풀었어요'


def run(client, text=DONE):
    """작업을 요청하고 저장까지 끝난 화면 상태를 반환한다."""
    assert ask(client, text).status_code == 202
    return wait(client, 'SUCCEEDED', 'FAILED', storage='SAVED')


def by_number(client):
    """문항 번호별 시도를 오래된 것부터 모아 반환한다."""
    found = {}
    for row in reversed(client.get('/api/attempts').json()):
        found.setdefault(row['number'], []).append(row)
    return found


@pytest.mark.parametrize('text, expected', [
    ('다 풀었어요', ('GRADE', '')), ('채점해 주세요', ('GRADE', '')),
    ('3번 힌트 주세요', ('HINT', '3')), ('12 번 풀이해 주세요', ('SOLVE', '12')),
    ('이 문제 풀어 줘', ('SOLVE', '')), ('공부 끝났어. 정리해 줘', ('CLEANUP', '')),
    ('수학 공부 준비해 줘', ('PREPARE', '')), ('안녕', ('', '')), ('3번 풀어 주세요', ('SOLVE', '3')),
    ('수학책 주세요', ('FETCH', '')), ('펜과 지우개 주세요', ('FETCH', '')),
    ('정리해 주세요', ('CLEANUP', '')), ('펜 정리해 주세요', ('RETURN', ''))])
def test_intent(text, expected):
    """학생이 할 말을 정해진 의도와 문항 번호로 구분한다."""
    assert read_intent(text) == expected


def test_mock_never_gives_the_answer_away():
    """예시 피드백과 힌트에 정답이 없고, 판서 줄은 지금 쓸 수 있는 글자만 쓴다."""
    for problem in load_yaml('mock.yaml')['problems'].values():
        answer = problem['answer'].replace(' ', '')
        for found in problem['tries']:
            told = (found['feedback'] + found.get('hint', '')).replace(' ', '')
            assert answer not in told
        assert set(''.join(problem['board_lines'])) <= set('0123456789x+-=² ')


def test_grading_hides_hints_until_asked(env):
    """채점 결과는 바로 보이지만 힌트와 정답은 요청하기 전까지 어디에도 나가지 않는다."""
    client, _, prefix = env
    login(client, prefix + 'a')
    ask(client, DONE)
    with client.websocket_connect(SOCKET) as socket, client.websocket_connect(
            SOCKET + '/operator', headers=OPERATOR) as operator:
        seen_views = []
        while not (view := socket.receive_json())['finished']:
            assert '부호가 어떻게' not in str(view)
            seen_views.append(view)
        assert seen_views[-1]['retreating'] and '물러나고' in seen_views[-1]['message']
        while (seen := operator.receive_json())['task']['phase'] != 'SUCCEEDED':
            assert 'x = 5' not in str(seen)
        assert [step['status'] for step in seen['task']['steps']] == ['DONE'] * 5
    wait(client, 'SUCCEEDED', storage='SAVED')
    assert [grade['grade_state'] for grade in view['grades']] == [
        'CORRECT', 'INCORRECT', 'INCORRECT', 'BLANK', 'UNCERTAIN']
    assert view['page'] == '12' and view['answer'] == ''
    assert {grade['hint'] for grade in view['grades']} == {''}
    assert '부호가 어떻게' not in client.get('/api/attempts').text

    view = run(client, '2번 힌트 주세요')
    assert [bool(grade['hint']) for grade in view['grades']] == [
        False, True, False, False, False]
    assert by_number(client)['2'][0]['hint'].startswith('-2를')
    view = run(client, '2번 힌트 주세요')
    assert '다시 알려' in view['message']
    assert '힌트가 없어요' in run(client, '1번 힌트 주세요')['message']


def test_retry_is_a_new_attempt_of_the_same_problem(env):
    """다시 채점하면 같은 문제의 새 시도가 되고, 힌트를 본 문제만 도움 받음으로 남는다."""
    client, store, prefix = env
    login(client, prefix + 'a')
    run(client)
    run(client, '2번 힌트 주세요')
    run(client)
    tries = by_number(client)
    assert {len(rows) for rows in tries.values()} == {2}
    assert all(first['problem_id'] == second['problem_id'] for first, second in tries.values())
    assert [(row['grade_state'], row['help']) for row in tries['2']] == [
        ('INCORRECT', ''), ('CORRECT', 'HINT')]
    assert [(row['grade_state'], row['help']) for row in tries['4']] == [
        ('BLANK', ''), ('CORRECT', '')]

    body = client.get('/api/weakness').json()
    assert body['tried_count'] == 5        # 빈칸과 확인 필요였던 문제는 다시 풀어 맞힌 것만 센다.
    concepts = {item['id']: item for item in body['concepts']}
    wrong = {item['number'] for item in concepts['solve_equation']['evidence']}
    assert wrong == {'2', '3'}             # 힌트를 보고 맞힌 2번은 처음 틀린 기록이 남는다.
    assert concepts['transpose']['evidence'][0]['cause'] is True
    real = store.get_problem_results(prefix + 'a', 'REAL')
    assert real == []                      # 모의 실행 기록은 실기 분석에 섞이지 않는다.


def test_solution_marks_later_attempts(env):
    """채점한 문제의 풀이는 다시 촬영하지 않고, 그 뒤의 시도는 풀이를 받은 것으로 남는다."""
    client, _, prefix = env
    login(client, prefix + 'a')
    run(client)
    task = solve(client, '3번 풀이해 주세요')
    view = wait(client, 'SUCCEEDED', storage='SAVED')
    assert view['answer'] == 'x = 4' and view['page'] == '12'
    phases = [e['phase'] for e in client.get(f'/api/tasks/{task}').json()['events']]
    assert 'OBSERVING' not in phases
    run(client)
    assert [row['help'] for row in by_number(client)['3']] == ['', 'SOLUTION']


def test_solution_before_grading_counts_as_help(env):
    """채점한 적 없는 문제도 풀이를 먼저 받았으면 나중에 채점할 때 도움 받음이다."""
    client, _, prefix = env
    login(client, prefix + 'a')
    solve(client, '3번 풀이해 주세요')
    wait(client, 'SUCCEEDED', storage='SAVED')
    run(client)
    assert {key: rows[0]['help'] for key, rows in by_number(client).items()} == {
        '1': '', '2': '', '3': 'SOLUTION', '4': '', '5': ''}


def test_hint_before_grading_asks_first(env):
    """채점 전에 힌트를 부탁하면 먼저 채점할지 묻고, 맞다고 하면 채점한다."""
    client, _, prefix = env
    login(client, prefix + 'a')
    ask(client, '3번 힌트 주세요')
    assert wait(client, 'WAITING_USER')['prompt']['question'] == '먼저 채점할까요?'
    reply(client, 'cancel')
    assert wait(client, 'CANCELED', storage='SAVED')['grades'] == []
    ask(client, '3번 힌트 주세요')
    reply(client, 'confirm')
    view = wait(client, 'SUCCEEDED', storage='SAVED')
    assert view['intent'] == 'GRADE' and len(view['grades']) == 5


def test_unreadable_page_saves_nothing(env):
    """두 번 촬영해도 못 읽으면 책을 바로 놓아 달라고 하고, 틀린 것으로 남기지 않는다."""
    client, _, prefix = env
    login(client, prefix + 'a')
    client.post('/api/mock/scenario', json={'name': 'PAGE_UNREADABLE'})
    view = run(client)
    assert view['phase'] == 'FAILED' and '바로 놓고' in view['message']
    events = client.get(f"/api/tasks/{view['task_id']}").json()['events']
    assert [event['phase'] for event in events].count('OBSERVING') == 2
    assert client.get('/api/attempts').json() == []


def test_voice_request_is_recorded(env):
    """우리 서버를 거치지 않은 음성 요청도 접속한 학생의 화면과 기록에 남는다."""
    client, _, prefix = env
    login(client, prefix + 'a')
    task = client.post('/api/mock/voice', json={'text': DONE}).json()['task_id']
    view = wait(client, 'SUCCEEDED', storage='SAVED')
    assert view['task_id'] == task and view['request_text'] == DONE
    assert client.get(f'/api/tasks/{task}').json()['source'] == 'VOICE'
    assert len(client.get('/api/attempts').json()) == 5
    login(client, prefix + 'b')
    view = client.get('/api/current').json()
    assert view['task_id'] is None and 'grades' not in view
    assert client.get('/api/attempts').json() == []


def test_outage_keeps_grades_until_database_returns(env):
    """DB가 꺼진 동안의 채점과 힌트도 켜지면 순서대로 한 번씩 저장된다."""
    client, store, prefix = env
    login(client, prefix + 'a')
    store.down = True
    ask(client, DONE)
    wait(client, 'SUCCEEDED', storage='UNSAVED')
    ask(client, '3번 힌트 주세요')
    wait(client, 'SUCCEEDED', storage='UNSAVED')
    store.down = False
    wait(client, 'SUCCEEDED', storage='SAVED')
    tries = by_number(client)
    assert {len(rows) for rows in tries.values()} == {1} and tries['3'][0]['hint']


def grades(store, pre, name, *rows, page='', session='a', at=NOW):
    """(번호, 식, 결과) 문항들을 채점한 작업 하나를 저장하고 저장 함수에 넣은 상태를 반환한다."""
    task = begin(store, pre, name) if session == 'a' else None
    if not task:
        task = pre + name
        store.start_session(pre + 's-' + session, pre + 'a', 'math', NOW)
        store.save_request(task, pre + 'req-' + name, pre + 's-' + session, DONE, 'VOICE',
                           'MOCK', NOW)
    state = {'task_id': task, 'page': page, 'stamp': at, 'observation_id': str(uuid4()),
             'grades': [{'candidate_id': str(i), 'problem_number': number, 'problem_text': text,
                         'student_answer': '', 'student_work': [], 'grade_state': result,
                         'feedback': '', 'hint': '', 'concept_ids': ['no-such-concept'],
                         'cause_concept_ids': []}
                        for i, (number, text, result) in enumerate(rows)]}
    save_grades(store, state, 'test:', 3)
    return state


def problem_of(store, pre):
    """작업 이름과 문항 순서로 문제 번호를 찾는 dict를 반환한다."""
    return {row['attempt_id'].removeprefix(pre): row['problem_id']
            for row in store.get_attempts(pre + 'a', 'MOCK')}


def test_same_problem_rules(store, pre):
    """쪽수와 번호, 없으면 같은 세션의 번호와 내용으로 찾고, 그래도 다르면 새 문제다."""
    first = grades(store, pre, 't1', ('3', 'x + 1 = 2', 'INCORRECT'), page='12')
    save_grades(store, first, 'test:', 3)                                 # 다시 저장해도 하나다.
    grades(store, pre, 't2', ('3', 'x+l=2', 'CORRECT'), page='12', session='b')  # 조금 잘못 읽음
    grades(store, pre, 't3', ('3', 'x+1 = 2', 'CORRECT'))                # 같은 세션, 쪽수 모름
    grades(store, pre, 't4', ('3', 'x + 1 = 2', 'CORRECT'), session='c')  # 다른 세션, 쪽수 모름
    grades(store, pre, 't5', ('3', 'x + 1 = 2', 'CORRECT'), page='13')
    grades(store, pre, 't6', ('3', '5x = 10', 'CORRECT'))                # 내용이 다름
    found = problem_of(store, pre)
    assert len(found) == 6
    assert found['t1#0'] == found['t2#0'] == found['t3#0']
    assert len({found[key] for key in ('t1#0', 't4#0', 't5#0', 't6#0')}) == 4


def test_helped_problem_counts_again_after_three_days(store, pre):
    """힌트를 받고 3일이 지나 혼자 맞히면 맞은 문제가 되고, 그 전에 맞히면 틀린 기록이 남는다."""
    row = ('3', 'x + 1 = 2', 'INCORRECT')
    first = grades(store, pre, 't1', row, page='12')
    hint = first['grades'][0] | {'hint': '1을 옮겨 보세요'}
    save_hint(store, {**first, 'grades': [hint]})

    def result():
        """이 문제의 (맞음, 맞힌 날의 수)를 반환한다."""
        found, = store.get_problem_results(pre + 'a', 'MOCK')
        return found['correct'], len([day for day in found['days'] if day])
    right = row[:2] + ('CORRECT',)
    for days, expected in ((0, (False, 0)), (2, (False, 0)), (3, (True, 1)), (5, (True, 2))):
        grades(store, pre, f'd{days}', right, page='12', session='b', at=NOW + timedelta(days=days))
        assert result() == expected
    grades(store, pre, 'd6', row, page='12', session='b', at=NOW + timedelta(days=6))
    assert result() == (False, 2)          # 나중에 다시 틀리면 틀린 문제로 돌아간다.


def test_same_number_twice_on_a_page(store, pre):
    """한 페이지에 3번이 둘이면 합치지 않고, 다시 풀어도 내용으로 각각 찾는다."""
    rows = (('3', 'x = 1', 'INCORRECT'), ('3', 'x = 2', 'CORRECT'))
    grades(store, pre, 't1', *rows, page='12')
    grades(store, pre, 't2', *reversed(rows), page='12')
    found = problem_of(store, pre)
    assert found['t1#0'] == found['t2#1'] != found['t1#1'] == found['t2#0']


def test_two_pages_in_one_grading(store, pre):
    """펼친 두 쪽을 한 번에 채점해도 문항의 쪽수로 나누고, 쪽수가 없는 문항은 작업의 쪽수를 쓴다."""
    state = grades(store, pre, 't1', ('3', 'x = 1', 'CORRECT'), ('3', 'x = 2', 'CORRECT'),
                   ('4', 'x = 3', 'CORRECT'), page='12')
    for grade, page in zip(state['grades'], ('12', '13', '')):
        grade['page'] = page
    begin(store, pre, 't2')
    save_grades(store, {**state, 'task_id': pre + 't2'}, 'test:', 3)
    pages = {row['attempt_id'].removeprefix(pre): row['page']
             for row in store.get_attempts(pre + 'a', 'MOCK')}
    assert [pages[f't2#{index}'] for index in range(3)] == ['12', '13', '12']
    order = [(row['page'], row['number']) for row in store.get_attempts(pre + 'a', 'MOCK')
             if row['attempt_id'].startswith(pre + 't2')]
    assert order == [('12', '3'), ('12', '4'), ('13', '3')]


def test_new_login_without_cleanup_starts_own_session(env):
    """정리하지 않고 다른 학생이 로그인했는데 작업 관리자가 같은 세션을 보내도 기록이 섞이지 않는다."""
    client, _, prefix = env
    login(client, prefix + 'a')
    first = run(client)['session_id']
    service = client.app.state.service
    assert run(client, '2번 힌트 주세요')['session_id'] == first
    login(client, prefix + 'b')
    service.manager.student_id = prefix + 'b'    # 실제 작업 관리자는 학생을 모른다.
    service.session_id = service.task_session = None    # 백엔드를 다시 켜면 이전 세션을 잊는다.
    service.grades = []
    client.post('/api/mock/voice', json={'text': DONE})
    view = wait(client, 'SUCCEEDED', storage='SAVED')
    second = view['session_id']
    assert second != first and {grade['hint'] for grade in view['grades']} == {''}
    rows = client.get('/api/attempts').json()
    assert len(rows) == 5 and {row['session_id'] for row in rows} == {second}
    assert run(client, '수학책 주세요')['session_id'] == second
    assert run(client, '정리해 주세요')['session_id'] == second
    login(client, prefix + 'a')
    rows = client.get('/api/attempts').json()
    assert len(rows) == 5 and {row['session_id'] for row in rows} == {first}


def test_real_run_hides_mock_records(env):
    """실제 실행에서는 모의로 남긴 채점, 풀이, 작업이 학생 웹과 관리자 앱에 나오지 않는다."""
    client, _, prefix = env
    login(client, prefix + 'a')
    run(client)
    solve(client, '3번 풀이해 주세요')
    wait(client, 'SUCCEEDED', storage='SAVED')
    urls = '/api/attempts', '/api/history'
    seen = {row['mode'] for row in client.get('/api/operator/tasks', headers=OPERATOR).json()}
    assert all(client.get(url).json() for url in urls) and 'MOCK' in seen
    client.app.state.service.manager.mode = 'REAL'
    assert all(client.get(url).json() == [] for url in urls)
    assert {row['mode'] for row in client.get('/api/operator/tasks', headers=OPERATOR).json()} <= {'REAL'}


def test_login_again_starts_from_first_screen(env):
    """로그아웃했다가 다시 로그인하면 끝난 작업과 대화가 보이지 않고, 채점 기록과 다음 요청은 이어진다."""
    client, _, prefix = env
    login(client, prefix + 'a')
    task = run(client)['task_id']
    with client.websocket_connect(SOCKET) as socket:
        assert socket.receive_json()['task_id'] == task      # 새로고침만 하면 하던 화면이 남는다.
    client.post('/api/logout')
    login(client, prefix + 'a')
    with client.websocket_connect(SOCKET) as socket:
        view = socket.receive_json()
    assert view['task_id'] is None and not view['desk_busy'] and 'chat' not in view
    assert client.get('/api/attempts').json()
    view = run(client, '2번 힌트 주세요')
    assert view['task_id'] != task and any(grade['hint'] for grade in view['grades'])
    assert view['chat'][0]['text'] == '2번 힌트 주세요'         # 로그아웃하기 전의 대화는 없다.


def test_login_again_keeps_running_task(env):
    """작업이 진행 중일 때 다시 로그인하면 멈출 수 있게 그 작업을 보여 준다."""
    client, _, prefix = env
    login(client, prefix + 'a')
    manager = client.app.state.service.manager
    manager.config = {**manager.config, 'step_seconds': .4}   # 로그인하는 사이에 끝나지 않게 한다.
    task = ask(client, DONE).json()['task_id']
    client.post('/api/logout')
    login(client, prefix + 'a')
    with client.websocket_connect(SOCKET) as socket:
        assert socket.receive_json()['task_id'] == task
    wait(client, 'SUCCEEDED')


def test_guide_sentences_are_understood():
    """학생 웹이 알려 주는 말을 AI의 규칙이 모두 뜻대로 알아듣는다."""
    root = Path(__file__).parents[2] / 'assistant_ai'
    sys.path.insert(0, str(root))
    try:
        from assistant_ai.intent import KEYWORDS, interpret
    finally:
        sys.path.remove(str(root))
    config = yaml.safe_load((root / 'config/ai.yaml').read_text(encoding='utf-8'))['/**']['ros__parameters']
    page = (Path(__file__).parents[1] / 'web/index.html').read_text(encoding='utf-8')
    said = [re.sub('<[^>]+>', '', text) for text in re.findall(r'<dd>“(.+?)”</dd>', page)]
    keywords = {name: config[f'{name.lower()}_keywords'] for name in KEYWORDS}
    found = [interpret(text, keywords) for text in said]
    assert [row[0] for row in found] == ['FETCH', 'FETCH', 'GRADE', 'HINT', 'SOLVE', 'CLEANUP', 'RETURN']
    assert len(found[0][3]) == 3 and found[1][3] == found[6][3] == ['pen']
