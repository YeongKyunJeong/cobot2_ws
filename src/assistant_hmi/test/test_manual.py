"""관리자의 수동 조작이 누르는 동안만, 허용된 상황에서만 동작하는지 시험한다."""
import time
from uuid import uuid4

import pytest

from assistant_hmi.manual import ManualControl
from assistant_hmi.server import load_yaml
from test_server import (OPERATOR, SOCKET, ask, course, env, login, real_store,  # noqa: F401
                         wait)

URL = '/api/operator/robot/'


def send(client, path, **body):
    """관리자 앱처럼 요청하고 HTTP 응답을 반환한다."""
    return client.post(URL + path, json=body, headers=OPERATOR)


def hold(client, motion, axis='X', direction=1, speed='SLOW'):
    """누르고 있다는 신호를 한 번 보낸다."""
    return send(client, 'hold', motion_id=motion, axis=axis, direction=direction, speed=speed)


def manual(client):
    """관리자 화면이 받는 (수동 조작 상태, 로봇 상태)를 반환한다."""
    with client.websocket_connect(SOCKET + '/operator', headers=OPERATOR) as socket:
        view = socket.receive_json()
    return view['manual'], view['equipment']['robot']


def press(client, axis, seconds, **values):
    """버튼을 seconds 동안 눌렀다 떼고 조작 번호를 반환한다."""
    motion, end = str(uuid4()), time.monotonic() + seconds
    while time.monotonic() < end:
        assert hold(client, motion, axis, **values).json()['moving']
        time.sleep(0.05)
    assert send(client, 'release', motion_id=motion).status_code == 200
    return motion


def test_only_operator_and_allowed_values(env):  # noqa: F811
    """학생은 로봇을 조작할 수 없고, 정해진 축과 속도만 받는다."""
    client, _, prefix = env
    login(client, prefix + 'a')
    for path in ('stop', 'manual', 'hold', 'release', 'unlock', 'gripper', 'method'):
        assert client.post(URL + path, json={}).status_code == 401
    assert hold(client, 'm1').status_code == 409
    send(client, 'manual', on=True)
    for bad in ({'axis': 'J7'}, {'direction': 5}, {'speed': 'FAST'}, {'speed': 100}):
        assert hold(client, 'm1', **bad).status_code == 422
    assert manual(client)[0]['moving'] == ''


def test_moves_only_while_held(env):  # noqa: F811
    """누르는 동안 정한 속도로 움직이고, 손을 떼면 멈춘다. 늦게 온 신호로는 다시 움직이지 않는다."""
    client, _, _ = env
    send(client, 'manual', on=True)
    before = manual(client)[0]['position']
    motion = press(client, 'X', 0.6, direction=-1, speed='NORMAL')
    after, robot = manual(client)
    moved = before['X'] - after['position']['X']
    assert 5 < moved < 30 and after['position']['Z'] == pytest.approx(before['Z'], abs=0.01)
    assert robot['state'] == 'READY' and after['moving'] == ''
    assert hold(client, motion, direction=-1, speed='NORMAL').json() == {
        'moving': False, 'reason': 'RELEASED'}
    send(client, 'release', motion_id='early')
    assert not hold(client, 'early').json()['moving']
    time.sleep(0.2)
    assert manual(client)[0]['position'] == after['position']


def test_stops_when_signal_is_lost(env):  # noqa: F811
    """앱이나 연결이 끊겨 신호가 오지 않으면 손을 떼지 않았어도 멈춘다."""
    client, _, _ = env
    send(client, 'manual', on=True)
    assert hold(client, 'm1', 'J1').json()['moving']
    assert hold(client, 'm2', 'J2').status_code == 409
    time.sleep(0.8)
    stopped = manual(client)[0]
    assert stopped['moving'] == '' and 0 < stopped['position']['J1'] <= 2 * 0.6
    assert hold(client, 'm1', 'J1').json() == {'moving': False, 'reason': 'LOST'}
    time.sleep(0.2)
    assert manual(client)[0]['position'] == stopped['position']


def test_home_stops_at_home(env):  # noqa: F811
    """누르고 있으면 홈까지 가서 스스로 멈춘다."""
    client, _, _ = env
    home = manual(client)[0]['position']
    send(client, 'manual', on=True)
    press(client, 'J1', 0.4)
    assert manual(client)[0]['position'] != home
    press(client, 'Z', 0.4, direction=-1)
    low = manual(client)[0]['position']
    motion, end = str(uuid4()), time.monotonic() + 8
    hold(client, motion, 'HOME')
    time.sleep(0.25)
    rising = manual(client)[0]['position']
    assert rising['Z'] > low['Z'] and rising['X'] == pytest.approx(low['X'], abs=0.01)
    while hold(client, motion, 'HOME').json()['moving']:
        assert time.monotonic() < end
        time.sleep(0.05)
    assert hold(client, motion, 'HOME').json()['reason'] == 'DONE'
    assert manual(client)[0]['position'] == pytest.approx(home)


def test_manual_and_automatic_exclude_each_other(env):  # noqa: F811
    """작업 중에는 수동 모드를 켤 수 없고, 수동 모드에서는 화면과 음성의 새 작업을 거절한다."""
    client, _, prefix = env
    login(client, prefix + 'a')
    ask(client)
    wait(client, 'WAITING_USER')
    refused = send(client, 'manual', on=True)
    assert refused.status_code == 409 and '자동 작업' in refused.json()['detail']
    client.post(f"/api/tasks/{client.get('/api/current').json()['task_id']}/cancel")
    wait(client, 'CANCELED')
    assert send(client, 'manual', on=True).status_code == 200
    view = client.get('/api/current').json()
    assert view['desk_busy'] and '점검' in view['notice'] and not view['can_cancel']
    assert '점검' in str(ask(client).json())
    assert client.post('/api/mock/voice', json={'text': '다 풀었어요'}).status_code == 409
    send(client, 'manual', on=False)
    time.sleep(0.2)
    view = client.get('/api/current').json()
    assert view['phase'] == 'CANCELED' and not view['desk_busy']
    assert ask(client).status_code == 202


def test_stop_during_task_needs_unlock(env):  # noqa: F811
    """작업 중 긴급 정지하면 보류되고, 취소와 해제와 그리퍼 확인을 거쳐야 다시 쓸 수 있다."""
    client, _, prefix = env
    login(client, prefix + 'a')
    ask(client, '수학 공부 준비해 줘')
    wait(client, 'EXECUTING')
    assert send(client, 'stop').status_code == 200
    task = wait(client, 'BLOCKED')
    time.sleep(0.2)
    assert client.get('/api/current').json()['phase'] == 'BLOCKED'
    client.post(f"/api/tasks/{task['task_id']}/cancel")
    wait(client, 'CANCELED')
    assert '관리자' in str(ask(client).json())
    assert send(client, 'unlock').status_code == 409
    send(client, 'manual', on=True)
    assert hold(client, 'm1').status_code == 409
    place = manual(client)[0]['position']
    assert send(client, 'unlock').status_code == 200
    state, robot = manual(client)
    assert state['position'] == place and robot['state'] == 'READY'
    assert robot['gripper_state'] == 'UNKNOWN'
    send(client, 'manual', on=False)
    assert ask(client).status_code == 409
    send(client, 'manual', on=True)
    send(client, 'gripper', on=True)
    send(client, 'manual', on=False)
    assert ask(client).status_code == 202


def test_stop_while_jogging_and_physical_button(env):  # noqa: F811
    """조작 중 긴급 정지하면 누르고 있어도 멈추며, 현장 비상정지는 앱에서 풀 수 없다."""
    client, _, _ = env
    send(client, 'manual', on=True)
    hold(client, 'm1', 'Z')
    send(client, 'stop')
    assert not hold(client, 'm1', 'Z').json()['moving']
    state, robot = manual(client)
    assert state['locked'] and robot['state'] == 'STOPPED'
    client.app.state.service.manual.robot.safety_state = 'EMERGENCY_STOP'
    reply = send(client, 'unlock')
    assert reply.status_code == 409 and '현장' in reply.json()['detail']
    send(client, 'stop')
    assert manual(client)[1]['safety_state'] == 'EMERGENCY_STOP'


def test_teaching_locks_buttons_and_returns(env):  # noqa: F811
    """직접교시에서는 버튼과 그리퍼가 잠기고, 손으로 움직이는 동안에는 다른 모드로 넘어가지 않는다."""
    client, _, _ = env
    assert send(client, 'method', method='TEACH').status_code == 409   # 수동 모드가 꺼져 있다.
    send(client, 'manual', on=True)
    assert hold(client, 'g0', 'GUIDE').status_code == 409
    assert send(client, 'method', method='FREE').status_code == 422
    place = manual(client)[0]['position']
    assert send(client, 'method', method='TEACH').status_code == 200
    state, robot = manual(client)
    assert (state['method'], state['guided'], state['position']) == ('TEACH', False, place)
    for axis in ('X', 'J1', 'HOME'):
        assert '직접교시' in hold(client, f'b{axis}', axis).json()['detail']
    assert send(client, 'gripper', on=False).status_code == 409

    assert hold(client, 'g1', 'GUIDE').json()['moving']
    assert manual(client)[0]['guided']
    assert send(client, 'method', method='JOG').status_code == 409
    assert send(client, 'manual', on=False).status_code == 409
    for _ in range(8):
        time.sleep(0.05)
        hold(client, 'g1', 'GUIDE')
    send(client, 'release', motion_id='g1')
    state, arm = manual(client)[0], client.app.state.service.manual.robot
    assert arm.mode == 0
    assert not state['guided'] and state['position']['J1'] > place['J1'] + 0.5
    assert send(client, 'method', method='JOG').status_code == 200
    assert hold(client, 'm9', 'X').json()['moving']
    assert send(client, 'method', method='TEACH').status_code == 409   # 움직이는 동안에는 못 바꾼다.
    send(client, 'release', motion_id='m9')


def test_stop_and_mode_off_leave_teaching(env):  # noqa: F811
    """긴급 정지는 직접교시 중에도 듣고, 정지하거나 수동 모드를 끄면 버튼 조작으로 돌아온다."""
    client, _, _ = env
    send(client, 'manual', on=True)
    send(client, 'method', method='TEACH')
    hold(client, 'g1', 'GUIDE')
    assert send(client, 'stop').status_code == 200
    state, robot = manual(client)
    assert (state['method'], state['guided'], robot['state']) == ('JOG', False, 'STOPPED')
    assert send(client, 'method', method='TEACH').status_code == 409
    send(client, 'unlock')
    send(client, 'method', method='TEACH')
    client.app.state.service.manual.robot.can_pretend = False          # 실제 로봇에서는 흉내 낼 수 없다.
    assert hold(client, 'g2', 'GUIDE').status_code == 409
    send(client, 'manual', on=False)
    assert client.app.state.service.manual.robot.mode == 1
    send(client, 'manual', on=True)
    assert manual(client)[0]['method'] == 'JOG'


def test_too_fast_setting_is_refused():
    """설정 파일의 속도가 상한을 넘으면 시작하지 않는다."""
    config = load_yaml('manual.yaml')
    config['speeds']['NORMAL']['linear'] = 300
    with pytest.raises(ValueError, match='250'):
        ManualControl(config, None, None, None)
