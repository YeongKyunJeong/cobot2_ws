"""대화 기록이 학생과 관리자에게 알맞은 내용만, 순서대로 보이는지 시험한다."""
from helpers import OPERATOR, SOCKET, ask, login, reply, solve, wait


def said(view):
    """화면에 보일 대화를 (말한 쪽, 문장) 목록으로 바꾼다."""
    return [(line['who'], line['text']) for line in view['chat']]


def log(client):
    """관리자 화면이 받는 기록을 반환한다."""
    with client.websocket_connect(SOCKET + '/operator', headers=OPERATOR) as socket:
        return socket.receive_json()['log']


def test_conversation(env):
    """내 말, 질문, 고른 답, 결과가 순서대로 남고 학생에게 단계와 코드는 보내지 않는다."""
    client, _, prefix = env
    login(client, prefix + 'a')
    task = solve(client)
    view = wait(client, 'SUCCEEDED')
    lines = said(view)
    assert lines[0] == ('STUDENT', '3번 문제 풀이를 써 줘') and '맞나요' in lines[1][1]
    assert lines[2:] == [('STUDENT', '맞아요'), ('DOORAIN', '풀이를 모두 마쳤어요')]
    assert set(view['chat'][0]) == {'id', 'who', 'at', 'text'}
    steps = [line for line in log(client) if line['who'] == 'STEP']
    assert steps[-1]['phase'] == 'SUCCEEDED' and {line['task_id'] for line in steps} == {task}

    client.post('/api/mock/voice', json={'text': '펜 주세요'})     # 음성으로 한 말도 남는다.
    view = wait(client, 'INTERPRETING', 'OBSERVING', 'EXECUTING')
    assert said(wait(client, 'SUCCEEDED'))[-2:] == [('STUDENT', '펜 주세요'), ('DOORAIN', '펜을 가져왔어요')]
    assert len(view['chat']) == len(lines) + 1


def test_refused_answer_and_hint(env):
    """받지 않은 답은 남기지 않고, 힌트 내용은 학생에게만 보인다."""
    client, _, prefix = env
    login(client, prefix + 'a')
    ask(client, '힌트 주세요')
    view = wait(client, 'WAITING_USER')
    bad = {'prompt_id': view['prompt']['prompt_id'], 'choice_id': '없는 답'}
    assert client.post(f"/api/tasks/{view['task_id']}/answer", json=bad).status_code == 409
    assert said(client.get('/api/current').json()) == said(view)
    reply(client, 'confirm')
    view = wait(client, 'SUCCEEDED')
    assert '문제를 맞혔어요' in said(view)[-1][1]
    ask(client, '2번 힌트 주세요')
    view = wait(client, 'SUCCEEDED')
    hint = next(grade['hint'] for grade in view['grades'] if grade['hint'])
    assert ('DOORAIN', hint) in said(view)
    assert hint not in str(log(client)) and '힌트를 알려' in str(log(client))


def test_next_student_and_session_start_empty(env):
    """정리를 마친 다음 세션과 다른 학생에게는 이전 대화가 보이지 않는다."""
    client, _, prefix = env
    login(client, prefix + 'a')
    for text in ('펜 주세요', '정리해 주세요'):
        ask(client, text)
        wait(client, 'SUCCEEDED')
    assert len(wait(client, 'SUCCEEDED')['chat']) == 4
    login(client, prefix + 'b')
    assert 'chat' not in client.get('/api/current').json()
    ask(client, '지우개 주세요')
    assert said(wait(client, 'SUCCEEDED')) == [('STUDENT', '지우개 주세요'), ('DOORAIN', '지우개를 가져왔어요')]


def test_voice_state_is_only_for_the_desk(env):
    """듣기, 받아쓰기, 전달이 차례로 보이고 끝나면 사라지며, 다른 학생에게는 알리지 않는다."""
    client, _, prefix = env
    login(client, prefix + 'a')
    service, seen = client.app.state.service, []
    with client.websocket_connect(SOCKET) as socket:
        assert socket.receive_json()['voice'] is None
        client.post('/api/mock/voice', json={'text': '펜 주세요'})
        while (view := socket.receive_json())['phase'] != 'SUCCEEDED':
            seen.append(view['voice'] and view['voice']['state'])
    assert list(dict.fromkeys(seen)) == ['LISTENING', 'TRANSCRIBING', 'SUBMITTING', None]
    service.manager.voice = {'state': 'LISTENING', 'code': 'OK'}
    assert service.view(prefix + 'a')['voice'] and service.view(prefix + 'b')['voice'] is None
