"""팀의 작업 관리자를 모의로 켜고 실제 ROS 2 통신으로 요청·확인·취소·재시작을 시험한다.

시험용 도메인을 쓰며, 로봇과 카메라는 쓰지 않는다. 팀 패키지를 빌드하지
않았거나 install/setup.bash를 적용하지 않았으면 건너뛴다.
"""
import os
import signal
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from assistant_hmi.mock_manager import STATE_FIELDS
from assistant_hmi.ros_manager import RosTaskManager, to_dict
from assistant_hmi.ros_node import read_config, ros_environment
from assistant_hmi.server import create_app, load_yaml
from helpers import KEY, OPERATOR, SOCKET, ask, login, reply, wait

messages = pytest.importorskip('assistant_interfaces.msg')
RUN = Path(__file__).parents[1] / 'run_manager.sh'


@contextmanager
def team_manager(*options):
    """팀의 작업 관리자를 모의로 켜고 블록이 끝나면 끈다."""
    process = subprocess.Popen([RUN, *options], start_new_session=True,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        yield process
    finally:
        process.send_signal(signal.SIGINT)
        try:
            process.wait(15)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()


@contextmanager
def backend(store, course, *options):
    """팀의 작업 관리자와 연결하는 백엔드를 켠다."""
    config = {**load_yaml('server.yaml'), 'save_retry_seconds': 0.02}
    app = create_app(store, config, load_yaml('mock.yaml'), KEY, *course,
                     ros_manager=RosTaskManager(read_config(options)))
    with TestClient(app, base_url='http://localhost') as client:
        yield client


def until(condition):
    """조건이 참이 될 때까지 기다린다."""
    end = time.monotonic() + 15
    while not condition():
        assert time.monotonic() < end, '기대한 상태가 되지 않음'
        time.sleep(0.02)


def connect_team(client):
    """작업 관리자와 연결될 때까지 기다린다."""
    until(lambda: client.app.state.service.manager.connected)


def test_same_fields_as_team_message():
    """가짜 작업 관리자가 만드는 상태와 팀 메시지의 항목 이름이 같다."""
    state = to_dict(messages.TaskState(choices=[messages.Choice(choice_id='1', label='1번')],
                                       grades=[messages.GradeResult(hint='힌트')]))
    assert set(state) == {*STATE_FIELDS, 'stamp'}
    assert state['choices'] == [{'choice_id': '1', 'label': '1번'}]
    assert state['grades'][0]['hint'] == '힌트' and state['stamp'].tzinfo


def test_solve_with_team_manager(env, course):
    """풀이 요청이 팀의 작업 관리자를 거쳐 화면과 DB까지 이어지고, 거절과 음성 요청도 맞게 처리된다."""
    _, store, prefix = env
    with team_manager(), backend(store, course) as client:
        login(client, prefix + 'a')
        connect_team(client)
        with client.websocket_connect(SOCKET) as socket:
            assert socket.receive_json()['phase'] == 'IDLE'
            first = ask(client, request_id=prefix + 'r').json()
            assert ask(client, request_id=prefix + 'r').json() == first        # 두 번 눌러도 작업은 하나다.
            assert ask(client).json()['detail']['code'] == 'BUSY'
            view = wait(client, 'WAITING_USER')
            assert view['prompt']['choices'][0]['choice_id'] == 'confirm' and view['answer'] == ''
            url, prompt = f"/api/tasks/{first['task_id']}/answer", view['prompt']['prompt_id']
            wrong = client.post(url, json={'prompt_id': prompt, 'choice_id': 'x'})
            assert wrong.json()['detail']['code'] == 'INVALID_CHOICE'
            reply(client, 'confirm')
            old = client.post(url, json={'prompt_id': prompt, 'choice_id': 'confirm'})
            assert old.json()['detail']['code'] == 'STALE_PROMPT'
            view = wait(client, 'PREVIEWED', storage='SAVED')
            assert '미리 확인했어요' in view['message']
            assert view['answer'] == 'x=4' and view['page'] == '12' and not view['can_cancel']
            pushed = []
            while not pushed or not pushed[-1]['finished']:
                pushed.append(socket.receive_json())
        row, = client.get('/api/history').json()
        assert (row['task_id'], row['phase'], row['mode']) == (first['task_id'], 'PREVIEWED', 'MOCK')
        task = store.get_task(first['task_id'])
        assert task['source'] == 'TEXT'
        count = len(task['events'])

        ask(client, '4번 문제 풀이를 써 줘')
        reply(client, 'confirm')
        view = wait(client, 'FAILED', storage='SAVED')
        assert '확인하지 못했어요' in view['message'] and view['answer'] == ''

        ask(client, '다 풀었어요')
        until(lambda: client.get('/api/current').json()['intent'] == 'GRADE')
        view = wait(client, 'FAILED', storage='SAVED')
        assert '아직 할 수 없는' in view['message'] and view['grades'] == []

        task = client.post('/api/mock/voice', json={'text': '이 문제 풀어 줘'}).json()['task_id']
        until(lambda: client.get('/api/current').json()['task_id'] == task)
        wait(client, 'WAITING_USER', storage='SAVED')
        assert store.get_task(task)['source'] == 'VOICE'
        assert client.post(f'/api/tasks/{task}/cancel').status_code == 202
        wait(client, 'CANCELED', storage='SAVED')
        # 1초마다 다시 오는 같은 상태는 이력을 늘리지 않는다.
        assert len(store.get_task(first['task_id'])['events']) == count
        assert client.post('/api/mock/scenario', json={'name': 'ASK'}).status_code == 409


def test_restarts_keep_the_owner(env, course):
    """백엔드를 다시 켜면 하던 작업을 이어받고, 작업 관리자가 꺼졌다 켜지면 결과를 모른다고 알린다."""
    _, store, prefix = env
    with team_manager() as process:
        with backend(store, course) as client:
            login(client, prefix + 'a')
            connect_team(client)
            task = ask(client).json()['task_id']
            session = wait(client, 'WAITING_USER', storage='SAVED')['session_id']
        with backend(store, course) as client:
            connect_team(client)
            until(lambda: client.app.state.service.state)
            login(client, prefix + 'b')
            view = client.get('/api/current').json()
            assert view['task_id'] is None and view['desk_busy']       # 다른 학생에게는 보이지 않는다.
            login(client, prefix + 'a')
            view = wait(client, 'WAITING_USER')
            assert (view['task_id'], view['session_id']) == (task, session)
            process.send_signal(signal.SIGINT)
            until(lambda: '연결하고 있어요' in client.get('/api/current').json()['notice'])
            view = client.get('/api/current').json()
            assert view['desk_busy'] and not view['can_cancel']
            assert ask(client).status_code == 503
            process.wait(15)
            with team_manager():
                connect_team(client)
                view = wait(client, 'FAILED', storage='SAVED')
                assert view['task_id'] == task and '알 수 없어요' in view['message']
                assert not view['desk_busy'] and view['notice'] == ''
                ask(client)
                reply(client, 'confirm')
                assert wait(client, 'PREVIEWED')['task_id'] != task


def test_operator_never_pretends(env, course):
    """로봇 상태를 받기 전에는 모름으로 보이고, 조작과 긴급 정지는 됐다고 하지 않는다."""
    _, store, prefix = env
    with team_manager(), backend(store, course) as client:
        connect_team(client)
        login(client, prefix + 'a')
        task = ask(client).json()['task_id']
        wait(client, 'WAITING_USER')
        with client.websocket_connect('ws://localhost/ws/operator', headers=OPERATOR) as socket:
            view = socket.receive_json()
        assert view['equipment']['robot']['driver_connected'] is False
        assert view['equipment']['ai']['camera_ready'] is None and not view['manual']['available']
        for path, body in (('manual', {'on': True}), ('unlock', None), ('gripper', {'on': True})):
            assert client.post('/api/operator/robot/' + path, json=body,
                               headers=OPERATOR).status_code == 409
        stop = client.post('/api/operator/robot/stop', headers=OPERATOR)
        assert stop.status_code == 409 and '비상정지' in stop.json()['detail']
        assert wait(client, 'CANCELED')['task_id'] == task       # 작업 취소는 함께 요청한다.


@pytest.mark.parametrize('options, domain, discovery', [
    ([], '52', 'LOCALHOST'),
    (['--team'], '50', 'LOCALHOST'),
    (['--network'], '52', 'SUBNET'),
    (['--team', '--network'], '50', 'SUBNET'),
])
def test_cyclone_environment(options, domain, discovery, monkeypatch):
    """도메인과 탐색 범위는 독립적이며 외부 피어 설정은 네트워크 모드에서만 유지한다."""
    monkeypatch.setenv('ROS_DISCOVERY_SERVER', '192.0.2.1:11811')
    monkeypatch.setenv('ROS_STATIC_PEERS', '192.0.2.2')
    monkeypatch.setenv('CYCLONEDDS_URI', 'file:///tmp/team.xml')
    values = ros_environment(read_config(options))
    assert values['RMW_IMPLEMENTATION'] == 'rmw_cyclonedds_cpp'
    assert values['ROS_DOMAIN_ID'] == domain
    assert values['ROS_AUTOMATIC_DISCOVERY_RANGE'] == discovery
    assert values['ROS_DISCOVERY_SERVER'] is None
    assert values['FASTRTPS_DEFAULT_PROFILES_FILE'] is None
    for key in ('ROS_STATIC_PEERS', 'CYCLONEDDS_URI'):
        assert values.get(key, os.environ[key]) == (os.environ[key] if '--network' in options else None)


def test_network_without_discovery_server(env, course, monkeypatch):
    """공유 서버 없이 --network로 연결한다. 시험용 트래픽은 루프백에만 보낸다."""
    _, store, prefix = env
    monkeypatch.delenv('ROS_DISCOVERY_SERVER', raising=False)
    monkeypatch.setenv('ROS_STATIC_PEERS', '127.0.0.1')
    monkeypatch.setenv('CYCLONEDDS_URI', '<CycloneDDS><Domain><General><Interfaces>'
                       '<NetworkInterface name="lo"/></Interfaces></General></Domain></CycloneDDS>')
    with team_manager('--network'), backend(store, course, '--network') as client:
        login(client, prefix + 'a')
        connect_team(client)
        ask(client)
        reply(client, 'confirm')
        assert wait(client, 'PREVIEWED')['answer'] == 'x=4'
