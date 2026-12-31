"""실제 로봇용 수동 조작을 시험한다. 두산 드라이버와 같은 이름의 가짜 서비스를 시험용 도메인에 켠다.

실제 드라이버, 로봇, 그리퍼에는 닿지 않는다. 두산 메시지나 팀 패키지가 없으면 건너뛴다.
"""
import fcntl
import threading
import time
from uuid import uuid4

import numpy as np
import pytest
from fastapi.testclient import TestClient

from assistant_hmi import server
from assistant_hmi.arm import frames, pose, reading, rotation_between, solve, turn
from assistant_hmi.real_robot import SERVICES, STEP_SECONDS, tip_pose, tip_values
from assistant_hmi.ros_manager import RosTaskManager
from assistant_hmi.ros_node import open_node, read_config
from helpers import KEY, SOCKET, OPERATOR

srv = pytest.importorskip('dsr_msgs2.srv')
pytest.importorskip('assistant_interfaces.msg')
URL, BASE = '/api/operator/robot/', '/dsr01/dsr_controller2/'


class FakeDriver:
    """요청한 속도로 목표까지 움직이고 move_stop에 멈추는(부드러운 정지는 brake초 뒤) 가짜 두산 드라이버다."""

    def __init__(self):
        """홈에서 100mm쯤 떨어진 대기 상태로 시작한다."""
        from rclpy.callback_groups import ReentrantCallbackGroup
        from rclpy.executors import MultiThreadedExecutor
        from sensor_msgs.msg import JointState
        self.joints = np.radians([5.0, 10, 95, 0, 75, 5])
        self.state, self.mode, self.tcp, self.tool = 1, 1, 'GripperDA_v1', 'rg2'
        self.goal, self.speed, self.seen, self.stops, self.deaf = None, 0, [], 0, False
        self.brake, self.until = 0.3, None      # 부드러운 정지가 끝날 시각
        self.trapped = False    # 안전모드가 풀리지 않는지
        self.stuck, self.line = False, None     # line은 (시작 자세, 끝 자세, 걸리는 초, 시작 시각)이다.
        self.node, group = open_node('fake_doosan', read_config([])), ReentrantCallbackGroup()
        for name, (folder, kind) in SERVICES.items():
            self.node.create_service(getattr(srv, kind), f'{BASE}{folder}/{name}',
                                     lambda ask, reply, name=name: self.answer(name, ask, reply), callback_group=group)
        self.joint_state, self.out = JointState, self.node.create_publisher(JointState, '/dsr01/joint_states', 10)
        self.node.create_timer(0.02, self.tick, callback_group=group)
        self.executor = MultiThreadedExecutor(4, context=self.node.context)
        self.executor.add_node(self.node)
        self.thread = threading.Thread(target=self.executor.spin, daemon=True)
        self.thread.start()

    @property
    def tip(self):
        """끝점의 mm와 도 값을 반환한다."""
        return tip_values(frames(self.joints)[-1])

    def tick(self):
        """목표 쪽으로 조금 움직이고 관절 값을 보낸다."""
        slow = 1        # 부드럽게 멈추는 동안 남은 속도의 비율
        if self.until:
            slow = max(0, (self.until - time.monotonic()) / self.brake)
            if self.line:       # 이미 간 만큼은 그대로 두고 앞으로 갈 빠르기만 줄인다.
                self.line = *self.line[:3], self.line[3] + 0.02 * (1 - slow)
            if not slow:
                self.goal = self.line = self.until = None
        if self.line and not self.stuck:
            begin, end, seconds, at = self.line
            part = min(1, (time.monotonic() - at) / seconds)
            spin = rotation_between(begin[:3, :3], end[:3, :3])
            angle = np.linalg.norm(spin)
            self.joints = solve(pose(begin[:3, 3] + (end[:3, 3] - begin[:3, 3]) * part,
                                     (turn(spin, angle * part) if angle > 1e-9 else np.eye(3)) @ begin[:3, :3]),
                                self.joints)
            if part == 1:
                self.goal = self.line = None
        elif self.goal is not None and not self.stuck:
            way = self.goal - self.joints
            far = np.abs(way).max()
            self.joints = self.joints + way * min(1, self.speed * slow * 0.02 / max(far, 1e-9))
            if far < 1e-6:
                self.goal = None
        names = ['joint_1', 'joint_2', 'joint_4', 'joint_5', 'joint_3', 'joint_6']
        self.out.publish(self.joint_state(
            name=names, position=[float(self.joints[int(name[-1]) - 1]) for name in names]))

    def answer(self, name, ask, reply):
        """서비스 하나에 답한다."""
        self.seen.append((name, time.monotonic(), ask))
        reply.success = not self.deaf
        if name == 'get_robot_state':
            reply.robot_state = 2 if self.goal is not None else self.state
        elif name == 'check_motion':
            reply.status = 2 if self.goal is not None else 0
        elif name == 'get_current_tcp':
            reply.info = self.tcp
        elif name == 'get_current_tool':
            reply.info = self.tool
        elif name == 'set_robot_control' and not self.trapped:     # 정해진 상태에서 맞는 명령만 통한다.
            self.state = {(5, 2): 1, (3, 3): 1, (9, 4): 8, (10, 5): 8, (8, 7): 1}.get((self.state, ask.robot_control), self.state)
        elif name == 'set_robot_mode':
            self.mode = ask.robot_mode
        elif name == 'get_current_posx':
            from std_msgs.msg import Float64MultiArray
            reply.task_pos_info = [Float64MultiArray(data=[*self.tip, 2.0])]
        elif name == 'move_stop' and not self.deaf:
            self.stops += 1
            if ask.stop_mode == 2 and self.goal is not None:
                self.until = time.monotonic() + self.brake
            else:
                self.goal = self.line = self.until = None
        elif name == 'move_joint':
            assert self.mode == 1 and ask.sync_type == 1
            self.speed, self.goal = np.radians(ask.vel), np.radians(np.array(ask.pos))
        elif name == 'move_line':
            assert self.mode == 1 and ask.sync_type == 1 and ask.ref == 0 and ask.mode == 0
            begin, end = frames(self.joints)[-1], tip_pose(ask.pos)
            far = np.linalg.norm(end[:3, 3] - begin[:3, 3]) * 1000 / ask.vel[0]
            spin = np.degrees(np.linalg.norm(rotation_between(begin[:3, :3], end[:3, :3]))) / ask.vel[1]
            self.line = begin, end, max(far, spin, 0.05), time.monotonic()
            self.goal = solve(end, self.joints)
        return reply

    def close(self):
        """가짜 드라이버를 끈다."""
        self.executor.shutdown()
        self.thread.join(5)
        self.node.destroy_node()
        self.node.context.try_shutdown()


@pytest.fixture
def driver():
    """가짜 드라이버를 켜고 끝나면 끈다."""
    fake = FakeDriver()
    yield fake
    fake.close()


@pytest.fixture
def desk(store, course, monkeypatch, tmp_path):
    """실제 로봇과 연결할 때와 같은 백엔드를 시험용 도메인에 켠다. 그리퍼 도구와 잠금은 가짜 파일을 쓴다."""
    tool, original = tmp_path / 'gripper.sh', server.load_yaml
    tool.write_text(f'#!/bin/bash\nflock -n {tmp_path}/robot.lock true || {{ echo "잠금 겹침"; exit 1; }}\n'
                    f'echo "$1" >> {tmp_path}/grips\n[ ! -f {tmp_path}/broken ] || {{ echo "RG2 연결 실패"; exit 1; }}\n')
    tool.chmod(0o755)
    changes = {'gripper_command': [str(tool)], 'gripper_host': '127.0.0.1', 'lock_file': str(tmp_path / 'robot.lock')}
    monkeypatch.setattr(server, 'load_yaml', lambda name: {
        **original(name), **(changes if name == 'manual.yaml' else {})})
    config = read_config([])
    config['manager']['record_mode'] = 'REAL'
    app = server.create_app(store, original('server.yaml'), original('mock.yaml'), KEY, *course,
                            ros_manager=RosTaskManager(config))
    with TestClient(app, base_url='http://localhost') as client:
        yield client, tmp_path


def send(client, path, **body):
    """관리자 앱처럼 요청하고 응답을 반환한다."""
    return client.post(URL + path, json=body, headers=OPERATOR)


def view(client):
    """관리자 화면이 받는 수동 조작 상태를 반환한다."""
    with client.websocket_connect(SOCKET + '/operator', headers=OPERATOR) as socket:
        return socket.receive_json()['manual']


def until(condition, seconds=10):
    """조건이 참이 될 때까지 기다린다."""
    end = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < end, '기대한 상태가 되지 않음'
        time.sleep(0.02)


def turn_on(client):
    """드라이버가 보이면 수동 모드를 켠다."""
    until(lambda: view(client)['available'])
    reply = send(client, 'manual', on=True)
    assert reply.status_code == 200, reply.text


def press(client, axis, seconds, direction=1, speed='NORMAL', release=True):
    """버튼을 seconds 동안 누르고 마지막 답을 반환한다."""
    motion, end = str(uuid4()), time.monotonic() + seconds
    while time.monotonic() < end:
        reply = send(client, 'hold', motion_id=motion, axis=axis, direction=direction, speed=speed)
        if reply.status_code != 200 or not reply.json()['moving']:
            return reply.json()
        time.sleep(0.1)
    if release:
        send(client, 'release', motion_id=motion)
    return reply.json()


def still(driver):
    """로봇이 멈춰 있는지 0.3초 동안 본다."""
    before = driver.joints
    time.sleep(0.3)
    return np.abs(driver.joints - before).max() < 1e-9


def test_pose_values_round_trip():
    """두산의 Z-Y-Z 각도로 바꿨다가 되돌려도 같은 자세다. 홈처럼 거의 똑바로 아래를 볼 때도 같다."""
    for joints in ([0, 0, 90, 0, 90, 0], [0, 0.002, 90, 0, 89.99, 0], [20, 15, 80, 10, 60, -30]):
        tip = frames(np.radians(joints))[-1]
        assert np.allclose(tip_pose(tip_values(tip)), tip, atol=1e-6)
    assert np.allclose(reading(np.radians([20, 15, 80, 10, 60, -30]))[6:],
                       tip_values(frames(np.radians([20, 15, 80, 10, 60, -30]))[-1]))


def test_connection_reason_and_lock(desk):
    """드라이버가 없으면 이유를 보이고, 켜지면 스스로 풀린다. 다른 로봇 프로그램과 동시에 쓰지 않는다."""
    client, folder = desk
    first = view(client)
    assert not first['available'] and '드라이버가 보이지 않습니다' in first['problem']
    assert send(client, 'manual', on=True).status_code == 409
    driver = FakeDriver()
    try:
        until(lambda: view(client)['available'])
        with (folder / 'robot.lock').open('a') as other:
            fcntl.flock(other, fcntl.LOCK_EX)
            assert '다른 로봇 프로그램' in send(client, 'manual', on=True).json()['detail']
        driver.tcp = 'other'
        assert 'GripperDA_v1' in send(client, 'manual', on=True).json()['detail']
        driver.tcp, driver.state = 'GripperDA_v1', 3
        assert '서보 꺼짐' in send(client, 'manual', on=True).json()['detail']
        driver.state = 1
        turn_on(client)
        with (folder / 'robot.lock').open('a') as other, pytest.raises(BlockingIOError):
            fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert send(client, 'manual', on=False).status_code == 200
        with (folder / 'robot.lock').open('a') as other:
            fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert not any(name.startswith('move_') for name, *_ in driver.seen)   # 켜고 끄는 것만으로는 움직이지 않는다.
    finally:
        driver.close()


@pytest.mark.parametrize('axis, index, least, most', [('X', 0, 45, 135), ('J1', None, 6, 24), ('RZ', None, 6, 24)])
def test_moves_only_while_held(driver, desk, axis, index, least, most):
    """누르는 동안 정한 방향으로만 움직이고, 떼면 곧 멈춘다."""
    client, _ = desk
    turn_on(client)
    before, joints = np.array(driver.tip), driver.joints
    assert press(client, axis, 1.2)['moving']
    until(lambda: driver.goal is None, 1)
    assert driver.stops and still(driver)
    after = np.array(driver.tip)
    if axis == 'X':
        assert least < after[0] - before[0] < most and np.abs(after[1:3] - before[1:3]).max() < 1.5
    elif axis == 'J1':
        moved = np.degrees(driver.joints - joints)
        assert least < moved[0] < most and np.abs(moved[1:]).max() < 0.01
    else:
        assert np.abs(after[:3] - before[:3]).max() < 1.5      # 끝점은 제자리에서 돈다.
        turned = tip_pose(before)[:3, :3].T @ tip_pose(after)[:3, :3]
        assert least < np.degrees(np.arccos((np.trace(turned) - 1) / 2)) < most
    assert press(client, axis, 0.4, direction=-1)['moving']    # 멈춘 뒤 다시 누르면 움직인다.


def test_long_hold_and_lost_signal(driver, desk):
    """짧은 이동을 이어 가며, 신호가 끊기면 멈춘다. 한 번의 이동은 정한 길이를 넘지 않는다."""
    client, _ = desk
    turn_on(client)
    start = driver.tip[2]
    assert press(client, 'Z', STEP_SECONDS + 2.5, speed='SLOW', release=False)['moving']
    lines = [ask for name, _, ask in driver.seen if name == 'move_line']
    assert len(lines) >= 2 and driver.tip[2] - start > 30 * STEP_SECONDS
    assert lines[0].pos[2] - start <= 30 * STEP_SECONDS + 0.01 and lines[0].vel[0] == 30
    until(lambda: driver.goal is None, 1.5)
    assert still(driver) and view(client)['moving'] == ''


def test_release_is_soft_and_the_rest_is_quick(driver, desk):
    """손을 떼면 부드러운 정지를 한 번만 보낸다. 신호가 끊기거나, 긴급 정지거나, 제때 서지 않으면 급히 세운다."""
    client, _ = desk
    turn_on(client)
    robot = client.app.state.service.manual.robot

    def modes(act, brake, release):
        """X로 움직이다 act를 하고 멈출 때까지 보낸 정지 방법들을 반환한다."""
        driver.brake, before = brake, len(driver.seen)
        assert press(client, 'X', 0.5, release=release)['moving']
        act()
        until(lambda: driver.goal is None and not robot.halting, 3)
        assert still(driver) and not robot.inhibited
        return [ask.stop_mode for name, _, ask in driver.seen[before:] if name == 'move_stop']
    assert modes(lambda: None, 0.5, True) == [2]
    assert set(modes(lambda: None, 0.5, False)) == {1}
    late = modes(lambda: None, 9, True)
    assert late[0] == 2 and set(late[1:]) == {1}
    driver.brake = 9
    press(client, 'X', 0.5)
    asked = time.monotonic()
    assert send(client, 'stop').status_code == 200 and time.monotonic() - asked < 0.7
    assert driver.goal is None and view(client)['locked']


def test_fast_moves_at_the_set_speed(driver, desk):
    """빠르게를 고르면 설정한 속도로 보내고, 손을 떼면 곧 선다."""
    client, _ = desk
    turn_on(client)
    before = len(driver.seen)
    assert press(client, 'X', 0.8, direction=-1, speed='FAST')['moving']
    until(lambda: driver.goal is None, 3)
    assert still(driver)
    sent = [ask for name, _, ask in driver.seen[before:] if name == 'move_line']
    assert sent and all(ask.vel[0] == pytest.approx(120) for ask in sent)


def test_backend_death_is_bounded(driver, desk):
    """백엔드가 정지를 보내지 못해도 로봇은 보낸 이동의 끝에서 선다."""
    client, _ = desk
    turn_on(client)
    start = driver.tip[0]
    robot = client.app.state.service.manual.robot
    robot.halt = lambda: None                       # 정지를 보낼 백엔드가 사라진 것과 같다.
    press(client, 'X', 0.4, speed='SLOW', release=False)
    until(lambda: driver.goal is None, STEP_SECONDS + 2)
    assert still(driver) and driver.tip[0] - start <= 30 * STEP_SECONDS + 0.5
    del robot.halt


def test_home_and_floor(driver, desk):
    """홈까지 가면 스스로 끝난다. 책상 가까이에서는 더 내려가지 않고 이유를 알린다."""
    client, _ = desk
    driver.joints = np.radians([2.0, 3, 94, 0, 84, 2])
    turn_on(client)
    assert press(client, 'HOME', 25) == {'moving': False, 'reason': 'DONE'}
    assert np.abs(np.degrees(driver.joints) - [0, 0, 90, 0, 90, 0]).max() < 0.1
    low = frames(driver.joints)[-1]
    low[2, 3] = 0.075
    driver.joints = solve(low, driver.joints)
    time.sleep(0.3)
    assert press(client, 'Z', 6, direction=-1) == {'moving': False, 'reason': 'LIMIT'}
    assert 50 <= driver.tip[2] < 66      # 15mm 간격으로 확인하므로 그만큼 일찍 멈출 수 있다.


def test_blocked_and_unconfirmed_stop(driver, desk):
    """가다가 막히면 이유를 알리고, 정지를 확인하지 못하면 잠그고 비상정지를 안내한다."""
    client, _ = desk
    turn_on(client)
    press(client, 'J1', 0.8, release=False)
    driver.stuck, driver.deaf = True, True
    until(lambda: view(client)['locked'], 12)
    assert '비상정지' in view(client)['problem']
    assert send(client, 'hold', motion_id='late', axis='X', direction=1, speed='SLOW').status_code == 409
    driver.stuck = driver.deaf = False
    driver.goal = driver.line = None
    assert send(client, 'unlock').status_code == 200 and not view(client)['locked']


def test_emergency_stop_and_unlock(driver, desk):
    """긴급 정지는 움직임을 멈추고, 해제하기 전에는 다시 움직이지 않는다."""
    client, _ = desk
    turn_on(client)
    press(client, 'X', 0.6, release=False)
    assert send(client, 'stop').status_code == 200
    assert driver.goal is None and view(client)['locked']
    assert send(client, 'hold', motion_id='n', axis='X', direction=1, speed='SLOW').status_code == 409
    driver.state = 6
    assert '비상정지' in send(client, 'unlock').json()['detail']
    driver.state = 1
    assert send(client, 'unlock').status_code == 200
    assert press(client, 'X', 0.4)['moving']
    until(lambda: not client.app.state.service.manual.robot.halting)
    send(client, 'manual', on=False)
    count = driver.stops
    assert '비상정지' in send(client, 'stop').json()['detail'] and driver.stops == count


def test_clear_safety(driver, desk, monkeypatch):
    """수동 모드가 꺼져 있어도 안전모드를 풀고, 풀 수 없으면 까닭을 알린다. 이동 명령은 보내지 않는다."""
    monkeypatch.setattr('assistant_hmi.real_robot.CLEAR_SECONDS', 1.5)
    client, folder = desk
    until(lambda: view(client)['available'])

    def clear():
        """해제를 누르고 거절된 까닭을 반환한다. 풀렸으면 빈 문자열이다."""
        return send(client, 'clear').json().get('detail', '')
    assert '이미 정상' in clear()
    for state in (3, 5, 8, 9, 10):
        driver.state = state
        assert '안전모드 해제' in send(client, 'manual', on=True).json()['detail'] and not view(client)['on']
        assert clear() == '' and driver.state == 1
    driver.state = 6
    assert '비상정지' in clear() and driver.state == 6
    driver.state, driver.trapped = 8, True
    before = len(driver.seen)
    assert '풀리지 않았습니다' in clear() and '복구 모드' in clear()
    assert [name for name, *_ in driver.seen[before:]].count('set_robot_control') == 2     # 누를 때마다 한 번만 보낸다.
    driver.trapped = False
    with (folder / 'robot.lock').open('a') as other:        # 다른 로봇 프로그램이 쓰는 중이다.
        fcntl.flock(other, fcntl.LOCK_EX)
        assert '다른 로봇 프로그램' in clear() and driver.state == 8
    assert clear() == ''
    turn_on(client)                                          # 잠금을 놓았으므로 켤 수 있다.
    driver.state = 5
    assert clear() == '' and view(client)['on'] and driver.mode == 1
    assert not {'move_line', 'move_joint'} & {name for name, *_ in driver.seen}


def test_teaching(driver, desk):
    """직접교시에서만 두산을 수동 모드로 바꾸고, 손으로 움직이는 동안에는 끌 수 없다. 끄면 자동 모드로 돌아온다."""
    client, _ = desk
    turn_on(client)
    driver.tool = ''
    assert '툴 무게' in send(client, 'method', method='TEACH').json()['detail']
    driver.tool = 'rg2'
    assert send(client, 'method', method='TEACH').status_code == 200 and driver.mode == 0
    assert send(client, 'hold', motion_id='t', axis='X', direction=1, speed='SLOW').status_code == 409
    driver.state = 4
    until(lambda: view(client)['guided'])
    assert send(client, 'manual', on=False).status_code == 409
    driver.state = 1
    assert send(client, 'manual', on=False).status_code == 200 and driver.mode == 1


def test_gripper(driver, desk):
    """로봇 담당의 도구를 부르고, 실패하면 그 이유를 보인다. 끝나면 잠금을 다시 잡는다."""
    client, folder = desk
    turn_on(client)
    assert send(client, 'gripper', on=True).status_code == 200 and view(client)['gripper_state'] == 'OPEN'
    assert send(client, 'gripper', on=False).status_code == 200 and view(client)['gripper_state'] == 'CLOSED'
    assert (folder / 'grips').read_text().split() == ['open', 'close']
    (folder / 'broken').touch()
    assert 'RG2 연결 실패' in send(client, 'gripper', on=True).json()['detail']
    assert view(client)['gripper_state'] == 'UNKNOWN' and view(client)['on']
    client.app.state.service.manual.robot.gripper_host = '192.0.2.1'     # 공유기를 거쳐야 닿는 주소
    assert '랜선' in send(client, 'gripper', on=True).json()['detail']
    with (folder / 'robot.lock').open('a') as other, pytest.raises(BlockingIOError):
        fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)


def test_automatic_task_takes_over(driver, desk, monkeypatch):
    """수동 모드 중에 자동 작업이 시작되면 멈추고 넘겨준다. 작업 중에는 켤 수 없다."""
    client, _ = desk
    turn_on(client)
    press(client, 'X', 0.5, release=False)
    monkeypatch.setattr(RosTaskManager, 'active', property(lambda self: True))
    until(lambda: not view(client)['on'], 3)
    until(lambda: driver.goal is None, 1)
    assert driver.stops and '자동 작업' in view(client)['problem']
    until(lambda: not client.app.state.service.manual.robot.halting)
    assert '작업이 진행 중' in send(client, 'manual', on=True).json()['detail']


def test_driver_disappears(desk):
    """켜 둔 채 드라이버가 꺼지면 이유를 보이고, 그래도 수동 모드는 끌 수 있다."""
    client, _ = desk
    driver = FakeDriver()
    turn_on(client)
    driver.close()
    until(lambda: '드라이버가 보이지 않습니다' in view(client)['problem'])
    send(client, 'manual', on=False)
    state = view(client)
    assert not state['on'] and not state['available']
