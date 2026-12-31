"""실기 실행부가 두 제어 방식의 로봇 프로그램을 실행하고 결과를 판정하는지 대체 장비로 검사한다.

실제 로봇, 그리퍼, 카메라에 접근하지 않는다. 자식 프로세스, 파이프, Enter 입력, 옮기는 순서는 실제 것을 쓴다.
"""
import fcntl
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import fake_programs
import pytest
import rclpy
from assistant_robot import device_watch, real_runner
from assistant_robot.device_watch import DeviceWatch, Reading
from assistant_robot.real_runner import RealRunner, lock_owner
from assistant_robot.robot_modes import load_settings
from assistant_robot.robot_runner import Job
from dsr_msgs2.srv import GetRobotState
from sensor_msgs.msg import JointState

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
ZONES = {'math_book': ('bookshelf', 'desk_book'), 'pen': ('pencil_cup', 'desk_pen'),
         'eraser': ('eraser_tray', 'desk_eraser')}
STAGES = ['OBSERVING', 'GRASPING', 'MOVING', 'PLACING', 'VERIFYING', 'RETREATING']
COMMANDS = {
    ('vision', 'FETCH_ITEM', 'math_book'): 'route_run.py book --go-home --auto',
    ('vision', 'FETCH_ITEM', 'pen'): 'route_run.py pen --go-home --auto',
    ('vision', 'RETURN_ITEM', 'pen'): 'route_run.py pen_return --go-home --auto',
    ('vision', 'FETCH_ITEM', 'eraser'): 'route_run.py eraser --go-home --auto',
    ('vision', 'RETURN_ITEM', 'eraser'): 'route_run.py eraser_return --go-home --auto',
    ('grasp', 'FETCH_ITEM', 'math_book'): 'mode2.py book fetch',
    ('grasp', 'FETCH_ITEM', 'pen'): 'mode2.py pen fetch',
    ('grasp', 'RETURN_ITEM', 'pen'): 'mode2.py pen return',
    ('grasp', 'FETCH_ITEM', 'eraser'): 'mode2.py eraser fetch',
    ('grasp', 'RETURN_ITEM', 'eraser'): 'mode2.py eraser return'}


def make_job(operation, item):
    """시험용 Job을 만든다."""
    if operation == 'RECOVER':
        return Job(operation, '', '', '', '', 'task-1', 'step-1')
    zones = ZONES[item] if operation == 'FETCH_ITEM' else ZONES[item][::-1]
    return Job(operation, item, f'{item}-1', *zones, 'task-1', 'step-1')


class Devices:
    """DeviceWatch 대신 대체 장비가 남긴 집게 상태를 읽는 객체. 로봇 번호는 시험에서 정한다."""

    def __init__(self, root):
        """대기 중인 로봇으로 시작한다."""
        self.root, self.state, self.busy = root, 1, []
        self.closed = threading.Event()

    def current(self):
        """지금 상태를 반환한다."""
        path = self.root / 'hand.json'
        width, grip = json.loads(path.read_text()) if path.exists() else (96., False)
        return Reading(self.state is not None, self.state, (False, grip, width), '',
                       time.monotonic())
    settled = current

    def hold(self, busy):
        """실행부가 그리퍼 읽기를 멈추고 다시 시작한 것을 남긴다."""
        self.busy.append(busy)

    def close(self):
        """정리할 것이 없다."""


class Stage:
    """임시 작업공간과 가상 터미널에서 RealRunner를 돌리는 시험 객체."""

    def __init__(self, root, mode, ask):
        """대체 프로그램을 설치하고 실행부를 만든다."""
        self.root, self.stages, self.log = root, [], []
        self.master, self.slave = os.openpty()
        settings = {**load_settings(HERE.parent)['real'], 'workspace': str(root),
                    'python': sys.executable, 'ask': ask}
        logger = SimpleNamespace(info=self.log.append, warning=self.log.append)
        self.devices = Devices(root)
        self.runner = RealRunner(mode, settings, SimpleNamespace(get_logger=lambda: logger),
                                 self.devices, self.slave)
        self.stop = threading.Event()

    def answer(self, key):
        """묻는 말이 나올 때마다 작업자 대신 key를 누른다. key는 글자나, 질문을 받아 글자를 주는 함수다.

        묻기 직전에 입력을 비우므로 조금 뒤에 누르고, 그래도 기다리면 다시 누른다.
        """
        seen, due = None, 0.
        while not self.stop.is_set():
            trip, now = self.runner.trip, time.monotonic()
            text = trip.waiting if trip else ''
            if text != seen:
                seen, due = text, now + 0.03
            elif text and now >= due:
                os.write(self.master, key(text) if callable(key) else key)
                due = now + 1
            time.sleep(0.002)

    def run(self, operation, item, key=b'\n', canceled=lambda: False, on_stage=None):
        """Job 하나를 끝까지 돌려 Result를 반환한다. key가 비면 아무것도 누르지 않는다."""
        self.stages.clear()
        self.stop.clear()
        hand = threading.Thread(target=self.answer, args=(key,), daemon=True)
        if key:
            hand.start()
        try:
            return self.runner.run(
                make_job(operation, item), on_stage or self.stages.append, canceled)
        finally:
            self.stop.set()
            if key:
                hand.join()

    @property
    def calls(self):
        """대체 장비가 실제로 한 일의 목록을 반환한다."""
        path = self.root / 'calls.txt'
        return path.read_text().splitlines() if path.exists() else []

    @property
    def programs(self):
        """실행된 로봇 프로그램과 인자의 목록을 반환한다."""
        return [line[5:] for line in self.calls if line.startswith('argv')]


@pytest.fixture
def stage(tmp_path, monkeypatch):
    """Stage를 만드는 함수를 반환한다. 자식이 저장소의 패키지와 이 폴더를 찾게 한다."""
    paths = [HERE, REPO / 'src/assistant_grasp', REPO / 'src/assistant_grasp/test',
             REPO / 'src/assistant_hmi', os.environ.get('PYTHONPATH', '')]
    monkeypatch.setenv('PYTHONPATH', os.pathsep.join(map(str, paths)))
    monkeypatch.chdir('/')  # 다른 폴더에서 실행해도 작업공간 설정대로 찾아야 한다
    fake_programs.install(REPO, tmp_path)
    opened = []

    def run(mode='vision', scene='', ask=False):
        """실행부 하나를 연다. scene은 대체 장비가 재현할 상황이고, ask는 모드 1도 Enter를 기다리게 한다."""
        monkeypatch.setenv('SCENE', scene)
        opened.append(Stage(tmp_path, mode, ask))
        return opened[-1]
    yield run
    for item in opened:
        item.runner.close()
        os.close(item.master)
        os.close(item.slave)


@pytest.mark.parametrize('mode,operation,item', COMMANDS)
def test_each_task_runs_once(stage, mode, operation, item):
    """방식마다 다섯 작업이 맞는 프로그램을 한 번만 실행하고 단계, 결과, 가져온 방식을 남기는지 본다."""
    test = stage(mode)
    if operation == 'RETURN_ITEM':
        test.runner.programs.remember(f'{item}_fetch', real_runner.MODES[mode])
    assert not test.runner.unsupported(make_job(operation, item))
    seen = []

    def on_stage(name):
        """단계와 그때의 상태를 모은다."""
        test.stages.append(name)
        seen.append((name, test.runner.status()))
    result = test.run(operation, item, on_stage=on_stage)
    assert (result.code, result.stopped) == ('OK', True), (result, test.log)
    assert test.programs == [f'{COMMANDS[mode, operation, item]} --camera /camera/camera']
    assert test.stages == STAGES and test.devices.busy == [True, False]
    assert test.calls.count('close') == 1
    checked = (mode, item) != ('vision', 'eraser')  # 이 조합만 잡음 신호가 없다
    for name, state in seen:
        held = name in ('MOVING', 'PLACING') and checked
        assert state.held_object_id == (f'{item}-1' if held else ''), name
        assert state.driver_connected and state.safety_state == 'NORMAL'
    assert ('눈으로 확인' in result.detail) != checked
    after = test.runner.status()
    assert after.problem() is None and after.gripper_state == 'OPEN'
    thing = {'math_book': 'book'}.get(item, item)
    assert test.runner.programs.last_modes() == (
        {thing: real_runner.MODES[mode]} if operation == 'FETCH_ITEM' else {})
    assert not list(test.root.glob('scripts/log'))


@pytest.mark.parametrize('mode', ['vision', 'grasp'])
def test_never_runs(stage, mode):
    """책 반납과 다른 방식으로 가져온 물건은 프로그램을 실행하지 않는지 본다."""
    test = stage(mode)
    assert test.runner.unsupported(make_job('RETURN_ITEM', 'math_book'))
    other = {'vision': 'grasp', 'grasp': 'vision'}[mode]
    test.runner.programs.remember('pen_fetch', real_runner.MODES[other])
    result = test.run('RETURN_ITEM', 'pen')
    assert (result.code, result.stopped) == ('RETURN_MODE_MISMATCH', True)
    assert all(word in result.detail for word in ('pen', mode, other))
    assert not test.calls and not test.stages


@pytest.mark.parametrize('mode', ['vision', 'grasp'])
def test_return_without_record(stage, mode):
    """가져온 기록이 없는 물건도 지금 방식으로 찾아 돌려놓는지 확인한다."""
    test = stage(mode)
    assert not test.runner.programs.last_modes()
    assert test.run('RETURN_ITEM', 'pen').code == 'OK', test.log
    assert test.programs == [f"{COMMANDS[mode, 'RETURN_ITEM', 'pen']} --camera /camera/camera"]


@pytest.mark.parametrize('operation', ['RETURN_ITEM', 'FETCH_ITEM'])
def test_already_in_place(stage, operation):
    """지우개가 이미 목적지에 있으면 집지 않고, 실패와 다른 코드로 알리는지 확인한다."""
    test = stage('vision', 'in_place')
    result = test.run(operation, 'eraser')
    assert (result.code, result.stopped) == ('ALREADY_IN_PLACE', True), (result, test.log)
    assert '이미' in result.detail and 'close' not in test.calls
    assert test.runner.status().problem() is None and not test.runner.programs.last_modes()


@pytest.mark.parametrize('mode', ['vision', 'grasp'])
@pytest.mark.parametrize('scene,code', [
    ('not_found', 'NOT_FOUND'), ('does_nothing', 'ROBOT_NOT_READY'),
    ('die', 'GRIP_UNCERTAIN'), ('empty', 'PLAN_FAILED')])
def test_failures(stage, mode, scene, code):
    """못 찾음, 일하지 않은 종료 코드 0, 든 채 죽음, 헛잡음을 성공으로 보지 않는지 확인한다."""
    test = stage(mode, scene)
    result = test.run('FETCH_ITEM', 'pen', key=skip_retry)
    assert result.code == code, (result, test.log)
    state = test.runner.status()
    # 모드 1의 펜은 들어 올린 뒤 카메라로 확인하므로 그 전에 죽으면 든 물건을 단정하지 않는다
    assert bool(state.held_object_id) == (scene == 'die' and mode == 'grasp')
    assert (state.gripper_state == 'OPEN') == (scene != 'die')
    assert not test.runner.programs.last_modes()
    assert ('MOVING' in test.stages) == bool(state.held_object_id)


def skip_retry(text):
    """모드 2가 다시 할지 물으면 s를, 다른 물음에는 Enter를 누른다."""
    return b's\n' if '다시 하기' in text else b'\n'


@pytest.mark.parametrize('mode', ['vision', 'grasp'])
def test_cancel_while_asking(stage, mode):
    """Enter를 기다리는 동안 취소하면 움직이지 않고 끝나고, 무엇을 기다리는지 상태에 나오는지 본다."""
    test = stage(mode, ask=True)
    shown = []

    def canceled():
        """첫 질문이 나온 뒤 취소한다."""
        trip = test.runner.trip
        if trip and trip.waiting:
            shown.append(test.runner.status().detail)
        return bool(shown)
    result = test.run('FETCH_ITEM', 'pen', key=b'', canceled=canceled)
    assert (result.code, result.stopped) == ('CANCELED', True), (result, test.log)
    assert 'Enter 확인을 기다립니다' in shown[0]
    assert 'move' not in test.calls and 'close' not in test.calls


@pytest.mark.parametrize('mode', ['vision', 'grasp'])
@pytest.mark.parametrize('when', ['OBSERVING', 'MOVING'])
def test_cancel_while_moving(stage, mode, when):
    """들기 전 취소는 그 자리에서 멈추고, 든 뒤 취소는 정해진 자리에 놓은 다음 끝나는지 확인한다."""
    test = stage(mode)
    result = test.run('FETCH_ITEM', 'pen', canceled=lambda: when in test.stages)
    assert (result.code, result.stopped) == ('CANCELED', True), (result, test.log)
    placed = when == 'MOVING'
    assert (test.stages == STAGES) == placed and test.calls.count('close') == placed
    assert test.runner.status().problem() is None
    assert test.runner.programs.last_modes() == ({'pen': real_runner.MODES[mode]} if placed else {})


@pytest.mark.parametrize('mode', ['vision', 'grasp'])
def test_input_ends(stage, mode):
    """확인 입력이 끝나면(EOF) 취소와 구분해 알리고 움직이지 않는지 확인한다."""
    test = stage(mode, ask=True)
    result = test.run('FETCH_ITEM', 'pen', key=b'\x04')
    assert (result.code, result.stopped) == ('OPERATOR_STOPPED', True)
    assert '확인 입력이 끝나' in result.detail and 'close' not in test.calls


def test_moves_without_enter(stage):
    """모드 1은 아무것도 누르지 않아도 끝까지 가고, 설정을 켜면 전처럼 Enter를 기다리는지 본다."""
    assert load_settings(HERE.parent)['real']['ask'] is False
    test = stage()
    result = test.run('FETCH_ITEM', 'pen', key=b'')
    assert result.code == 'OK' and not [line for line in test.log if 'Enter' in line], test.log
    test = stage(ask=True)
    assert test.run('FETCH_ITEM', 'pen').code == 'OK' and [line for line in test.log if 'Enter' in line]
    assert test.programs[-1].startswith('route_run.py pen --go-home --ask')


def test_early_enter_is_ignored(stage):
    """실행 전에 눌러 둔 Enter로 로봇이 움직이지 않는지 확인한다."""
    test = stage(ask=True)
    os.write(test.master, b'\n\n\n')
    end = time.monotonic() + 1.5
    result = test.run('FETCH_ITEM', 'pen', key=b'',
                      canceled=lambda: bool(test.runner.trip) and time.monotonic() > end)
    assert result.code == 'CANCELED' and 'move' not in test.calls


@pytest.mark.parametrize('mode', ['vision', 'grasp'])
def test_lock(stage, mode):
    """다른 로봇 프로그램이 잠금을 잡고 있으면 준비되지 않은 것으로 알리고 움직이지 않는지 확인한다."""
    test = stage(mode)
    assert not lock_owner(test.runner.lock) and test.runner.status().problem() is None
    with test.runner.lock.open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert '다른 로봇 프로그램' in test.runner.status().problem()[1]
        result = test.run('FETCH_ITEM', 'pen')
    assert (result.code, result.stopped) == ('ROBOT_NOT_READY', True)
    assert '다른 로봇 프로그램' in result.detail and 'move' not in test.calls


@pytest.mark.parametrize('state,code,stopped', [
    (None, 'DRIVER_LOST', False), (2, 'OK', False), (5, 'SAFETY_STOP', True),
    (3, 'SAFETY_STOP', True)])
def test_robot_state_after_run(stage, state, code, stopped):
    """끝난 뒤 읽은 로봇이 끊겼거나 움직이거나 정지 상태이면 정상 종료로 두지 않는지 확인한다."""
    test = stage()

    def on_stage(name):
        """놓은 뒤 로봇 상태가 바뀐다."""
        if name == 'RETREATING':
            test.devices.state = state
    result = test.run('FETCH_ITEM', 'pen', on_stage=on_stage)
    assert (result.code, result.stopped) == (code, stopped)  # 정지 미확인 OK는 서버가 거절한다
    assert test.runner.status().problem()


def test_feedback_error_stops_child(stage):
    """진행 상황을 알리다 오류가 나도 자식을 멈추고 끝난 것을 확인한 뒤에 돌아오는지 본다."""
    test = stage()

    def on_stage(name):
        """통신이 끝난 것을 흉내 낸다."""
        raise RuntimeError('통신 종료')
    with pytest.raises(RuntimeError, match='통신 종료'):
        test.run('FETCH_ITEM', 'pen', on_stage=on_stage)
    assert test.runner.child.poll() is not None and not lock_owner(test.runner.lock)


def test_server_killed_leaves_nothing(stage):
    """서버가 갑자기 죽으면 자식이 물건을 든 채라도 멈추고 잠금을 놓는지 확인한다."""
    test = stage(scene='slow')
    child = []

    def on_stage(name):
        """물건을 든 순간 서버 쪽 통로가 닫힌다."""
        if name == 'MOVING':
            child.append(test.runner.child)
            test.runner.release()
    result = test.run('FETCH_ITEM', 'pen', on_stage=on_stage)
    assert child[0].poll() is not None and test.calls[-1] == 'stopped'
    assert result.code == 'GRIP_UNCERTAIN' and test.runner.status().held_object_id == 'pen-1'
    assert not lock_owner(test.runner.lock) and test.calls.count('open') == 1


def test_missing_setup(tmp_path):
    """작업공간, Python, 터미널이 없으면 장비에 접근하지 않고 빠진 것을 알리는지 확인한다."""
    node = SimpleNamespace(get_logger=lambda: None)
    settings = {**load_settings(HERE.parent)['real'], 'workspace': str(tmp_path)}
    runner = RealRunner('vision', settings, node)
    detail = runner.status().detail
    assert 'action_bridge.py' in detail and '.venv/bin/python' in detail
    settings = {**settings, 'workspace': str(REPO), 'python': sys.executable}
    with open(os.devnull) as nothing:
        runner = RealRunner('grasp', settings, node, terminal=nothing.fileno())
    assert 'robot_server.bash grasp' in runner.status().detail and runner.devices is None
    assert runner.status().problem()[0] == 'DRIVER_LOST'


@pytest.fixture
def watched(monkeypatch):
    """가짜 드라이버와 그 상태를 읽는 DeviceWatch를 같은 PC 전용 도메인에서 연다."""
    monkeypatch.setenv('ROS_AUTOMATIC_DISCOVERY_RANGE', 'LOCALHOST')
    context = rclpy.Context()
    context.init(domain_id=101)
    node = rclpy.create_node('watched', context=context)
    driver = rclpy.create_node('fake_driver', context=context)
    state = SimpleNamespace(number=1, grip=(False, False, 96.), reads=0)

    def answer(_, reply):
        """정한 상태 번호를 답한다."""
        reply.success, reply.robot_state = True, state.number
        return reply

    def read(host, port):
        """정한 집게 값을 준다."""
        assert host == '127.0.0.1'
        state.reads += 1
        if state.grip is None:
            raise RuntimeError('그리퍼 단절')
        return state.grip
    monkeypatch.setattr(device_watch, 'read_rg2', read)
    service = driver.create_service(GetRobotState, '/watch_test/system/get_robot_state', answer)
    joints = driver.create_publisher(JointState, '/watch_test/joints', 10)
    executor = rclpy.executors.MultiThreadedExecutor(3, context=context)
    executor.add_node(node)
    executor.add_node(driver)
    thread = threading.Thread(target=executor.spin, daemon=True)
    thread.start()
    monkeypatch.setattr(device_watch, 'CALL_SECONDS', 0.5)
    watch = DeviceWatch(node, {'driver': '/watch_test/', 'joint_topic': '/watch_test/joints',
                               'gripper_host': '127.0.0.1', 'gripper_port': 1,
                               'read_seconds': 0.05})
    yield SimpleNamespace(watch=watch, state=state, joints=joints,
                          stop=lambda: driver.destroy_service(service))
    watch.close()
    executor.shutdown()
    thread.join()
    context.shutdown()


def wait(done):
    """done()이 참이 될 때까지 기다린다."""
    end = time.monotonic() + 8
    while not done():
        assert time.monotonic() < end
        time.sleep(0.01)


def test_device_watch(watched):
    """목표를 받기 전에도 로봇과 그리퍼를 읽고, 끊기거나 동작 중이면 옛 값을 쓰지 않는지 확인한다."""
    watch, state = watched.watch, watched.state
    wait(lambda: not watch.current().problem)
    assert watch.current().safety == 'NORMAL' and watch.current().grip == (False, False, 96.)
    for number, name in ((5, 'PROTECTIVE_STOP'), (6, 'EMERGENCY_STOP'), (3, 'UNKNOWN'),
                         (1, 'NORMAL')):
        state.number = number
        wait(lambda: watch.current().safety == name)
    state.grip = None
    wait(lambda: '그리퍼 단절' in watch.current().problem)
    state.grip = (False, True, 9.)
    watch.hold(True)
    reads = state.reads
    time.sleep(0.2)
    assert state.reads == reads and watch.current().grip is None  # 동작 중에는 RG2에 접속하지 않는다
    watch.hold(False)
    assert watch.settled().grip == (False, True, 9.)
    watched.stop()
    wait(lambda: watch.current().robot_state is None)
    assert not watch.current().alive and '응답하지 않습니다' in watch.current().problem


def test_rg2_is_unreachable():
    """RG2에 연결하지 못하면 값을 지어내지 않고 이유를 알리는지 확인한다."""
    with socket.socket() as free:
        free.bind(('127.0.0.1', 0))
        port = free.getsockname()[1]
    with pytest.raises(RuntimeError, match='연결하지 못했습니다'):
        device_watch.read_rg2('127.0.0.1', port)


@pytest.mark.parametrize('number', [signal.SIGINT, signal.SIGHUP])
def test_signal_from_terminal(stage, number):
    """터미널에서 Ctrl+C를 누르거나 창을 닫으면 정상 절차로 멈추고 취소와 구분해 알리는지 확인한다."""
    test = stage(scene='slow')
    result = test.run('FETCH_ITEM', 'pen', on_stage=lambda name: name == 'GRASPING' and os.kill(
        test.runner.child.pid, number))
    assert (result.code, result.stopped) == ('OPERATOR_STOPPED', True)
    assert test.calls[-1] == 'stopped'


def test_script_checks_mode():
    """실행 스크립트가 제어 방식을 빠뜨리면 기본값으로 시작하지 않는지 확인한다."""
    done = subprocess.run(['bash', str(REPO / 'scripts/robot_server.bash')], capture_output=True)
    assert done.returncode == 2


@pytest.mark.parametrize('mode', ['vision', 'grasp'])
def test_recover(stage, mode):
    """물건을 든 채 멈춘 뒤에도 Enter 없이 집게를 열고 홈으로 가며, 가져온 방식 기록은 그대로인지 확인한다."""
    test = stage(mode)
    (test.root / 'hand.json').write_text('[25.0, true]')
    test.runner.held_id = 'pen-1'
    before = test.runner.status()
    assert before.problem()[0] == 'GRIP_UNCERTAIN' and before.problem(True) is None
    result = test.run('RECOVER', '', key=b'')
    assert (result.code, result.stopped) == ('OK', True), (result, test.log)
    assert test.programs == ['recover_home.py run'] and test.stages == ['RECOVER_OPEN', 'RECOVER_HOME']
    assert test.calls[1:] == ['open', 'move', 'home']
    after = test.runner.status()
    assert after.problem() is None and (after.gripper_state, after.held_object_id) == ('OPEN', '')
    assert test.runner.programs.last_modes() == {}


def test_recover_does_not_move_unless_opened(stage):
    """집게가 열린 것을 확인하지 못하면 홈으로 가지 않고, 들고 있던 물건을 잊지 않는지 확인한다."""
    test = stage(scene='stuck')
    (test.root / 'hand.json').write_text('[25.0, true]')
    test.runner.held_id = 'pen-1'
    result = test.run('RECOVER', '', key=b'')
    assert result.code == 'GRIP_UNCERTAIN' and 'not confirmed' in result.detail
    assert 'move' not in test.calls and test.stages == ['RECOVER_OPEN']
    assert test.runner.status().held_object_id == 'pen-1'
