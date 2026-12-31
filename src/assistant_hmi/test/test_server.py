"""실제 Neo4j와 가짜 작업 관리자로 백엔드의 요청·알림·저장을 시험한다.

시험마다 고유한 학생을 만들고, 끝나면 그 학생의 데이터만 지운다.
"""
from uuid import uuid4

import pytest
from starlette.websockets import WebSocketDisconnect

from helpers import OPERATOR, SOCKET, ask, login, reply, solve, wait


def test_normal_flow_is_pushed_and_saved(env):
    """정상 풀이가 실시간으로 전달되고 기록과 진행 과정이 하나씩 저장된다."""
    client, _, prefix = env
    login(client, prefix + 'a')
    with client.websocket_connect(SOCKET) as socket:
        assert socket.receive_json()['phase'] == 'IDLE'
        task = ask(client).json()['task_id']
        phases = []
        while True:
            view = socket.receive_json()
            if view['phase'] not in phases:
                phases.append(view['phase'])
                if view['phase'] == 'WAITING_USER':
                    assert view['prompt']['question'] == '3번, 2x + 3 = 11, 맞나요?'
                    assert view['answer'] == ''
                    reply(client, 'confirm')
            if view['finished'] and view['storage'] == 'SAVED':
                break
    assert phases == ['INTERPRETING', 'EXECUTING', 'OBSERVING', 'WAITING_USER', 'SOLVING',
                      'VERIFYING', 'SUCCEEDED']
    history = client.get('/api/history').json()
    assert [(row['task_id'], row['answer'], row['mode']) for row in history] == [
        (task, 'x = 4', 'MOCK')]
    detail = client.get(f'/api/tasks/{task}').json()
    assert [event['phase'] for event in detail['events']] == [
        *phases[:3], 'EXECUTING', *phases[3:5], 'EXECUTING', *phases[5:]]
    said = [event['message'] for event in detail['events']]
    assert '물러나 주세요' in said[1] and '물러나고' in said[3] and '쓰고' in said[6]


def test_double_click_and_busy(env):
    """버튼을 두 번 눌러도 작업은 하나이고, 진행 중 새 요청은 거절한다."""
    client, _, prefix = env
    login(client, prefix + 'a')
    first, second = ask(client, request_id='r-1'), ask(client, request_id='r-1')
    assert first.json() == second.json()
    assert ask(client).json()['detail']['code'] == 'BUSY'
    assert ask(client, '2번 풀어 줘', 'r-1').json()['detail']['code'] == 'ID_CONFLICT'
    reply(client, 'confirm')
    wait(client, 'SUCCEEDED', storage='SAVED')
    assert len(client.get('/api/history').json()) == 1


def test_question_survives_refresh(env):
    """번호가 없으면 묻고, 새로 접속해도 질문이 남으며, 답은 한 번만 받는다."""
    client, _, prefix = env
    login(client, prefix + 'a')
    task = ask(client, '이 문제 풀어 줘').json()['task_id']
    prompt = wait(client, 'WAITING_USER')['prompt']
    with client.websocket_connect(SOCKET) as socket:
        assert socket.receive_json()['prompt'] == prompt
    url = f'/api/tasks/{task}/answer'
    wrong = {'prompt_id': prompt['prompt_id'], 'choice_id': '99'}
    right = {**wrong, 'choice_id': '3'}
    assert client.post(url, json=wrong).json()['detail']['code'] == 'INVALID_CHOICE'
    assert client.post(url, json=right).status_code == 200
    assert client.post(url, json=right).json()['detail']['code'] == 'STALE_PROMPT'
    while (found := wait(client, 'WAITING_USER')['prompt']) == prompt:
        pass
    assert found['question'].startswith('3번, 2x + 3 = 11')
    reply(client, 'retry')                                # 아니라고 하면 번호를 다시 묻는다.
    while '몇 번' not in (view := wait(client, 'WAITING_USER'))['prompt']['question']:
        pass
    assert view['problem_text'] == ''
    reply(client, '2')
    while '2번, ' not in wait(client, 'WAITING_USER')['prompt']['question']:
        pass
    reply(client, 'confirm')
    view = wait(client, 'SUCCEEDED')
    assert view['problem_number'] == '2' and view['prompt'] is None


def test_check_failure_hides_answer(env):
    """검산에 실패하면 판서하지 않고 답도 보여 주지 않는다."""
    client, _, prefix = env
    login(client, prefix + 'a')
    client.post('/api/mock/scenario', json={'name': 'CHECK_FAILED'})
    task = solve(client)
    view = wait(client, 'FAILED', storage='SAVED')
    assert view['answer'] == '' and '확인하지 못했어요' in view['message']
    detail = client.get(f'/api/tasks/{task}').json()
    assert detail['answer'] is None and detail['check_state'] == 'FAILED'
    assert not any('쓰고' in event['message'] for event in detail['events'])


def test_robot_stop_is_not_canceled(env):
    """로봇이 멈추면 새 작업을 막고, 취소로는 풀리지 않는다."""
    client, _, prefix = env
    login(client, prefix + 'a')
    client.post('/api/mock/scenario', json={'name': 'ROBOT_STOP'})
    task = solve(client)
    wait(client, 'BLOCKED')
    assert ask(client).json()['detail']['code'] == 'BUSY'
    assert client.post(f'/api/tasks/{task}/cancel').json()['detail']['code'] == 'NEEDS_CHECK'
    assert not wait(client, 'BLOCKED', storage='SAVED')['can_cancel']


def test_cancel(env):
    """진행 중인 작업은 취소 중을 거쳐 취소 완료가 된다."""
    client, _, prefix = env
    login(client, prefix + 'a')
    task = ask(client, '이 문제 풀어 줘').json()['task_id']
    wait(client, 'WAITING_USER')
    for _ in range(2):
        assert client.post(f'/api/tasks/{task}/cancel').status_code == 202
    wait(client, 'CANCELED', storage='SAVED')
    assert client.post(f'/api/tasks/{task}/cancel').json()['detail']['code'] == 'NOT_ACTIVE'
    events = client.get(f'/api/tasks/{task}').json()['events']
    assert [event['phase'] for event in events][-3:] == ['WAITING_USER', 'CANCELING', 'CANCELED']


def test_other_student_sees_nothing(env):
    """다른 학생에게는 작업 내용과 기록을 숨기고 답변·취소도 막는다."""
    client, _, prefix = env
    login(client, prefix + 'a')
    task = ask(client, '이 문제 풀어 줘').json()['task_id']
    prompt = wait(client, 'WAITING_USER', storage='SAVED')['prompt']
    with client.websocket_connect(SOCKET) as old_screen:
        old_screen.receive_json()
        login(client, prefix + 'b')
        with pytest.raises(WebSocketDisconnect):
            while True:
                old_screen.receive_json()
    view = client.get('/api/current').json()
    assert view['task_id'] is None and view['desk_busy'] and 'prompt' not in view
    assert client.get('/api/history').json() == []
    assert client.get(f'/api/tasks/{task}').status_code == 404
    assert client.post(f'/api/tasks/{task}/cancel').status_code == 404
    assert client.post(f'/api/tasks/{task}/answer', json={
        'prompt_id': prompt['prompt_id'], 'choice_id': '3'}).status_code == 404


def test_database_outage_does_not_stop_task(env):
    """DB가 꺼져도 작업은 끝나고, 다시 켜지면 중복 없이 저장된다."""
    client, store, prefix = env
    login(client, prefix + 'a')
    store.down = True
    task = solve(client)
    wait(client, 'SUCCEEDED', storage='UNSAVED')
    assert client.get('/api/history').status_code == 503
    store.down = False
    wait(client, 'SUCCEEDED', storage='SAVED')
    assert len(client.get('/api/history').json()) == 1
    assert len(client.get(f'/api/tasks/{task}').json()['events']) == 9


def test_prepare_and_cleanup_close_session(env):
    """준비와 정리는 같은 세션이고, 정리가 끝나면 다음 요청은 새 세션이다."""
    client, _, prefix = env
    login(client, prefix + 'a')
    sessions = []
    for text in ('수학 공부 준비해 줘', '공부 끝났어. 정리해 줘', '준비해 줘'):
        task = ask(client, text).json()['task_id']
        wait(client, 'SUCCEEDED', storage='SAVED')
        sessions.append(client.get(f'/api/tasks/{task}').json()['session_id'])
    assert sessions[0] == sessions[1] != sessions[2]


def test_outside_access_is_refused(env):
    """로그인하지 않은 접근과 잘못된 주소의 연결을 거절한다."""
    client, _, prefix = env
    assert client.get('/api/current').status_code == 401
    assert client.get('/api/me', headers={'host': 'evil.example'}).status_code == 400
    with pytest.raises(WebSocketDisconnect) as refused:
        with client.websocket_connect(SOCKET):
            pass
    assert refused.value.code == 1008
    login(client, prefix + 'a')
    with pytest.raises(WebSocketDisconnect) as refused:
        with client.websocket_connect(SOCKET, headers={'origin': 'http://evil.example'}):
            pass
    assert refused.value.code == 1008


def test_item_progress_and_page(env):
    """물건별 진행이 표시되고, 멈춘 물건을 완료로 보이지 않으며, 화면 파일이 열린다."""
    client, _, prefix = env
    page = client.get('/')
    assert '두레인 선생님' in page.text and "default-src 'self'" in page.headers[
        'content-security-policy']
    assert client.get('/static/app.js').headers['cache-control'] == 'no-store'
    login(client, prefix + 'a')
    assert client.get('/api/me').json()['name'] == 'A'
    ask(client, '수학 공부 준비해 줘')
    view = wait(client, 'SUCCEEDED')
    assert [item['status'] for item in view['items']] == ['DONE'] * 3
    assert view['request_text'] == '수학 공부 준비해 줘' and view['session_started_at']
    client.post('/api/mock/scenario', json={'name': 'ROBOT_STOP'})
    ask(client, '정리해 줘')
    view = wait(client, 'BLOCKED')
    assert [item['status'] for item in view['items']] == ['UNRESOLVED'] * 3
    assert '가까이 가지 말고' in view['message']


def test_operator_sees_equipment_without_student(env):
    """관리자는 장비·단계·이력을 보고 복구할 수 있지만 학생 정보와 해설은 받지 않는다."""
    client, _, prefix = env
    login(client, prefix + 'a')
    client.post('/api/mock/scenario', json={'name': 'ROBOT_STOP'})
    with client.websocket_connect(SOCKET + '/operator', headers=OPERATOR) as socket:
        assert socket.receive_json()['task'] is None
        task = ask(client).json()['task_id']
        while (view := socket.receive_json())['task']['phase'] != 'WAITING_USER':
            pass
        assert view['task']['steps'][1]['status'] == 'ACTIVE'
        reply(client, 'confirm')
        while (view := socket.receive_json())['task']['phase'] != 'BLOCKED':
            assert prefix not in str(view) and '양변' not in str(view)
        assert view['equipment']['robot']['safety_state'] == 'PROTECTIVE_STOP'
        assert [step['status'] for step in view['task']['steps']] == [
            'DONE', 'DONE', 'DONE', 'STOPPED', 'WAITING']
        assert view['task']['guide'] and view['task']['waiting']
        url = f'/api/operator/tasks/{task}'
        assert client.post(url + '/cancel', headers=OPERATOR).status_code == 409
        client.post('/api/operator/robot/unlock', headers=OPERATOR)
        assert client.post(url + '/recover', headers=OPERATOR).status_code == 202
        while (view := socket.receive_json())['task']['phase'] != 'FAILED':
            pass
    wait(client, 'FAILED', storage='SAVED')
    detail = client.get(url, headers=OPERATOR).json()
    assert [e['phase'] for e in detail['events']] == [
        line['phase'] for line in view['log'] if line['who'] == 'STEP']
    assert 'answer' not in detail and prefix not in str(detail)
    listed = client.get('/api/operator/tasks', headers=OPERATOR).json()
    assert task in [row['task_id'] for row in listed]


def test_student_cannot_use_operator_window(env):
    """관리자 창구는 관리자 앱의 접속 키가 있어야 쓸 수 있다."""
    client, _, prefix = env
    login(client, prefix + 'a')
    task = ask(client, '이 문제 풀어 줘').json()['task_id']
    for headers in ({}, {'Authorization': 'Bearer wrong'}, {'Authorization': 'Bearer '}):
        assert client.get('/api/operator/tasks', headers=headers).status_code == 401
        assert client.post(f'/api/operator/tasks/{task}/cancel', headers=headers).status_code == 401
        with pytest.raises(WebSocketDisconnect) as refused:
            with client.websocket_connect(SOCKET + '/operator', headers=headers):
                pass
        assert refused.value.code == 1008


def problem(problems, name):
    """파일에 적은 짧은 이름으로 등록된 문제 번호를 찾아 반환한다."""
    return next(key for key in problems if key.endswith(':' + name))


def give(client, problem_id, answer, attempt_id=None):
    """답을 제출하고 HTTP 응답을 반환한다."""
    return client.post('/api/attempts', json={
        'attempt_id': attempt_id or f'test-{uuid4()}', 'problem_id': problem_id, 'answer': answer})


def test_answer_is_graded_once(env, problems):
    """답을 채점해 한 번만 저장하고, 읽을 수 없는 답은 틀린 것으로 남기지 않는다."""
    client, _, prefix = env
    login(client, prefix + 'a')
    solve, attempt = problem(problems, 'solve'), f'test-{uuid4()}'
    for _ in range(2):
        assert give(client, solve, 'x = 7', attempt).json() == {
            'correct': False, 'help_used': False}
    assert give(client, solve, 'x = 4', attempt).status_code == 409
    assert give(client, solve, '모르겠어요').status_code == 422
    assert give(client, 'no-such-problem', '4').status_code == 404
    assert give(client, solve, '4').json() == {'correct': True, 'help_used': False}
    assert [(row['answer'], row['correct']) for row in client.get('/api/attempts').json()] == [
        ('4', True), ('x = 7', False)]
    listed = client.get('/api/problems').json()
    assert {row['last_correct'] for row in listed if row['problem_id'] == solve} == {True}
    assert not any('answer' in row or 'solution' in row or 'concepts' in row for row in listed)


def test_viewed_solution_counts_as_help(env, problems):
    """해설을 본 뒤에 낸 답만 도움 받음으로 남고, 다른 학생에게는 영향이 없다."""
    client, _, prefix = env
    login(client, prefix + 'a')
    lcm = problem(problems, 'lcm')
    assert give(client, lcm, '48').json()['help_used'] is False
    assert client.post(f'/api/problems/{lcm}/solution').json()['answer'] == '24'
    assert give(client, lcm, '24').json() == {'correct': True, 'help_used': True}
    assert [row['help_used'] for row in client.get('/api/attempts').json()] == [True, False]
    store = client.app.state.service.store
    store._write(lambda tx: tx.run(
        'MATCH (:Student {student_id: $id})-[v:VIEWED_SOLUTION]->() '
        'SET v.at = v.at - duration({days: 3})', id=prefix + 'a').consume())
    assert give(client, lcm, '24').json()['help_used'] is False   # 3일이 지나면 혼자 푼 답이다.
    login(client, prefix + 'b')
    assert client.get('/api/attempts').json() == []
    assert give(client, lcm, '24').json()['help_used'] is False


def test_answer_during_outage_can_be_sent_again(env, problems):
    """DB가 꺼져 있으면 저장된 척하지 않고, 같은 번호로 다시 보내면 하나만 남는다."""
    client, store, prefix = env
    login(client, prefix + 'a')
    gcd, attempt = problem(problems, 'gcd'), f'test-{uuid4()}'
    store.down = True
    assert give(client, gcd, '6', attempt).status_code == 503
    assert client.post(f'/api/problems/{gcd}/solution').status_code == 503
    store.down = False
    assert give(client, gcd, '6', attempt).json() == {'correct': True, 'help_used': False}
    assert len(client.get('/api/attempts').json()) == 1


def test_answers_need_a_student(env, problems):
    """학생을 고르지 않으면 문제, 제출, 해설, 기록을 모두 사용할 수 없다."""
    client, _, _ = env
    solve = problem(problems, 'solve')
    assert client.get('/api/problems').status_code == 401
    assert client.get('/api/attempts').status_code == 401
    assert give(client, solve, '4').status_code == 401
    assert client.post(f'/api/problems/{solve}/solution').status_code == 401


def test_weakness_follows_the_web(env, problems):
    """여러 단원에서 틀린 문제가 이어진 개념에 모이고, 도움·정답·다른 학생은 섞이지 않는다."""
    client, _, prefix = env
    login(client, prefix + 'a')

    def levels():
        """현재 분석을 {개념: (판정, 푼 수, 틀린 수)}로 반환한다."""
        body = client.get('/api/weakness').json()
        return {c['id']: (c['level'], c['tried'], c['wrong']) for c in body['concepts']}, body

    assert {value[0] for value in levels()[0].values()} == {'MORE'}
    for number, name in enumerate(('transpose', 'solve', 'solve-bracket', 'divide', 'direct'), 1):
        assert give(client, problem(problems, name), '99').json()['correct'] is False
        assert levels()[1]['tried_count'] == number
    found, body = levels()
    assert found['transpose'] == ('WEAK', 3, 1) and body['focus'] == 'divide'
    # 세 문제를 모두 틀렸지만 이항이 대표 개념인 것은 하나다. 나눗셈과 이항이 똑같으면 교재에서 앞선 것이 먼저다.
    assert found['equality_property'] == ('SUSPECT', 0, 0)         # 바로 이어진 이항에서 틀렸다.
    assert '이항하면' not in str(body)
    assert [(u['name'], u['tried'], u['wrong']) for u in body['units']] == [
        ('정수와 유리수', 1, 1), ('일차방정식', 3, 3), ('좌표평면과 그래프', 1, 1)]

    give(client, problem(problems, 'direct'), '99')               # 같은 문제는 다시 세지 않는다.
    assert levels()[1]['tried_count'] == 5
    give(client, problem(problems, 'equality'), '4')
    assert levels()[0]['equality_property'] == ('SUSPECT', 1, 0)
    days = [row['days'] for row in client.app.state.service.store.get_problem_results(
        prefix + 'a', 'MOCK') if row['correct']]
    assert len(days) == 1 and len(days[0][0]) == 10               # 맞힌 날은 한국 날짜다.
    lcm = problem(problems, 'lcm')
    client.post(f'/api/problems/{lcm}/solution')
    give(client, lcm, '1')                                        # 도움 받은 답은 세지 않는다.
    assert levels()[1]['tried_count'] == 6

    def understanding():
        """이항의 이해도를 반환한다."""
        return next(c['score'] for c in levels()[1]['concepts'] if c['id'] == 'transpose')
    before = understanding()
    give(client, problem(problems, 'transpose'), '-4')            # 스스로 다시 풀면 이해도가 오른다.
    assert understanding() > before and levels()[0]['transpose'][1:] == (3, 0)
    login(client, prefix + 'b')
    assert levels()[1]['tried_count'] == 0
