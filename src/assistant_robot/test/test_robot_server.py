"""로봇 액션 서버의 목표 검사, 중복 거절, 상태 발행을 모의 실행부로 검사한다. 장비를 쓰지 않는다."""
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
import rclpy
from action_msgs.msg import GoalStatus
from assistant_interfaces.action import ExecuteMotion
from assistant_interfaces.msg import RobotState
from assistant_robot.robot_modes import choose_modes, load_settings
from assistant_robot.robot_server import STATE_QOS, RobotServer
from rclpy.action import ActionClient
from rclpy.executors import MultiThreadedExecutor
from rclpy.parameter import Parameter

ROOT = Path(__file__).resolve().parents[1]
PEN = {'operation': 'FETCH_ITEM', 'class_id': 'pen', 'object_id': 'pen-1',
       'zone_id': 'pencil_cup', 'destination_id': 'desk_pen'}
BOOK_BACK = {'operation': 'RETURN_ITEM', 'class_id': 'math_book', 'object_id': 'book-1',
             'zone_id': 'desk_book', 'destination_id': 'bookshelf'}


def flatten(table, prefix=''):
    """중첩된 설정을 '이름.항목' 형태로 편다."""
    return {key: value for name, item in table.items() for key, value in (
        flatten(item, f'{prefix}{name}.') if isinstance(item, dict)
        else {prefix + name: item}).items()}


class Bench:
    """로봇 서버와 요청용 노드를 함께 돌리는 시험 객체."""

    def __init__(self, robot_mode='sim', control_mode='vision', **changes):
        """실제 로봇과 분리된 도메인에서 서버를 연다. changes는 바꿀 설정이다."""
        self.context = rclpy.Context()
        self.context.init(domain_id=101)
        values = {**flatten(load_settings(ROOT)), 'robot_mode': robot_mode,
                  'control_mode': control_mode, 'publish_seconds': 0.05,
                  'sim.step_seconds': 0.05, **changes}
        self.executor = MultiThreadedExecutor(5, context=self.context)
        try:
            self.server = RobotServer(namespace='assistant', context=self.context,
                                      parameter_overrides=[Parameter(key, value=value)
                                                           for key, value in values.items()])
            self.node = rclpy.create_node('bench', namespace='assistant', context=self.context)
        except Exception:
            self.context.shutdown()
            raise
        prefix = 'test/' if robot_mode == 'sim' else ''
        self.states, self.stages, self.count = [], [], 0
        self.node.create_subscription(
            RobotState, prefix + 'robot/state', self.states.append, STATE_QOS)
        self.client = ActionClient(self.node, ExecuteMotion, prefix + 'robot/execute')
        for node in (self.server, self.node):
            self.executor.add_node(node)
        self.thread = threading.Thread(target=self.executor.spin, daemon=True)
        self.thread.start()
        assert self.client.wait_for_server(10)
        self.until(lambda: self.states)

    def until(self, done):
        """done()이 참이 될 때까지 기다린다."""
        end = time.monotonic() + 10
        while not done():
            assert time.monotonic() < end, self.states[-1:]
            time.sleep(0.005)

    def wait(self, future):
        """응답을 기다려 반환한다."""
        self.until(future.done)
        return future.result()

    def send(self, step=None, **fields):
        """목표를 보내고 수락 응답을 반환한다."""
        self.count += 1
        return self.wait(self.client.send_goal_async(
            ExecuteMotion.Goal(task_id='t', step_id=step or f's{self.count}', **fields),
            feedback_callback=lambda message: self.stages.append(message.feedback.stage)))

    def run(self, **fields):
        """목표를 끝까지 실행해 (종료 상태, 결과)를 반환한다."""
        response = self.wait(self.send(**fields).get_result_async())
        return response.status, response.result

    def close(self):
        """노드와 통신을 정리한다."""
        self.executor.shutdown()
        self.thread.join()
        self.server.server.destroy()
        self.client.destroy()
        for node in (self.server, self.node):
            node.destroy_node()
        self.context.shutdown()


@pytest.fixture
def bench(monkeypatch):
    """Bench를 만드는 함수를 반환하고 끝나면 정리한다."""
    monkeypatch.setenv('ROS_AUTOMATIC_DISCOVERY_RANGE', 'LOCALHOST')
    opened = []

    def run(*args, **changes):
        """Bench 하나를 연다."""
        opened.append(Bench(*args, **changes))
        return opened[-1]
    yield run
    for item in opened:
        item.close()


@pytest.mark.parametrize('control', ['vision', 'grasp'])
def test_success_and_duplicate(bench, control):
    """성공한 목표의 결과와 상태를 확인하고, 재전송과 동시 목표가 다시 움직이지 않는지 본다."""
    desk = bench(control_mode=control)
    assert desk.states[-1].can_execute and desk.states[-1].state == 'READY'
    first = desk.send('one', **PEN)
    assert first.accepted and not desk.send('two', **PEN).accepted
    desk.until(lambda: desk.states[-1].state == 'HOLDING')
    assert not desk.states[-1].can_execute and desk.states[-1].held_object_id == 'pen-1'
    response = desk.wait(first.get_result_async())
    result = response.result
    assert (response.status, result.code) == (GoalStatus.STATUS_SUCCEEDED, 'OK')
    assert (result.motion_stopped, result.held_object_id, result.gripper_state) == (
        True, '', 'OPEN')
    desk.until(lambda: desk.states[-1].can_execute)
    assert (desk.states[-1].task_id, desk.states[-1].step_id) == ('t', 'one')
    assert not desk.send('one', **PEN).accepted
    assert len(desk.server.runner.jobs) == 1 and desk.server.runner.mode == control
    assert desk.stages == ['OBSERVING', 'GRASPING', 'MOVING', 'PLACING', 'VERIFYING', 'RETREATING']


@pytest.mark.parametrize('fields,code', [
    (BOOK_BACK, 'NOT_IMPLEMENTED'), ({**PEN, 'operation': 'TRANSFER'}, 'NOT_IMPLEMENTED'),
    ({**PEN, 'class_id': 'board_eraser'}, 'INVALID_GOAL'),
    ({**PEN, 'zone_id': 'desk_pen'}, 'INVALID_GOAL'),
    ({**PEN, 'destination_id': 'desk_book'}, 'INVALID_GOAL'),
    ({**PEN, 'object_id': ''}, 'INVALID_GOAL')])
def test_refused_without_motion(bench, fields, code):
    """책 반납, 모르는 동작·품목, 잘못된 구역은 실행부를 부르지 않고 사유를 돌려주는지 확인한다."""
    desk = bench()
    status, result = desk.run(**fields)
    assert (status, result.code) == (GoalStatus.STATUS_ABORTED, code)
    assert 'vision' in result.detail and fields['class_id'] in result.detail
    assert not desk.server.runner.jobs and desk.states[-1].safety_state == 'NORMAL'


def test_unsupported_in_one_mode(bench):
    """한 방식에서만 빠진 품목은 다른 방식으로 넘기지 않고 그 방식의 이름과 함께 거절하는지 본다."""
    desk = bench(control_mode='grasp', **{'sim.grasp.fetch': ['math_book']})
    _, result = desk.run(**PEN)
    assert result.code == 'NOT_IMPLEMENTED' and 'grasp' in result.detail
    assert not desk.server.runner.jobs


def test_real_never_pretends(bench):
    """실기 준비가 안 됐으면 빠진 것을 상태로 알리고, 직접 보낸 목표도 모의로 대신하지 않는지 확인한다."""
    desk = bench('real', **{'real.workspace': '/nonexistent'})
    state = desk.states[-1]
    assert (state.state, state.can_execute, state.driver_connected) == ('OFFLINE', False, False)
    assert '/nonexistent/scripts/robot_mode.py' in state.detail
    assert desk.run(**PEN)[1].code == 'ROBOT_NOT_READY' and not desk.stages


def test_runner_error_locks(bench):
    """실행부에서 예외가 나면 정지 미확인으로 알리고 다음 목표를 실행하지 않는지 확인한다."""
    desk = bench()
    calls = []

    def fail(*_):
        """장비 오류를 흉내 낸다."""
        calls.append(1)
        raise RuntimeError('장비 오류')
    desk.server.runner.run = fail
    _, result = desk.run(**PEN)
    assert not result.motion_stopped and '장비 오류' in result.detail
    desk.until(lambda: desk.states[-1].motion_inhibited)
    assert not desk.states[-1].can_execute
    assert desk.run(**PEN)[1].code == 'ROBOT_NOT_READY' and len(calls) == 1


def test_ok_needs_empty_hand(bench):
    """실행부가 성공이라고 해도 그리퍼가 열리지 않았으면 성공으로 보내지 않는지 확인한다."""
    desk = bench()
    run = desk.server.runner.run

    def keep_closed(*args):
        """성공한 뒤 그리퍼 상태만 닫힘으로 바꾼다."""
        result = run(*args)
        desk.server.runner.set(gripper_state='CLOSED')
        return result
    desk.server.runner.run = keep_closed
    status, result = desk.run(**PEN)
    assert (status, result.code) == (GoalStatus.STATUS_ABORTED, 'GRIP_UNCERTAIN')


@pytest.mark.parametrize('changes,code,stopped', [
    ({'driver_connected': False}, 'DRIVER_LOST', False),
    ({'gripper_connected': False}, 'DRIVER_LOST', False),
    ({'motion_inhibited': True, 'detail': '차단 시험'}, 'MOTION_INHIBITED', True),
    ({'safety_state': 'PROTECTIVE_STOP'}, 'SAFETY_STOP', True)])
def test_ok_needs_ready_robot(bench, changes, code, stopped):
    """이송이 끝난 순간 연결·안전·차단 상태가 나쁘면 성공을 보내지 않고 결과와 상태가 같은지 본다."""
    desk = bench()
    run = desk.server.runner.run

    def change_after(*args):
        """성공한 뒤 최종 상태를 읽기 직전에 장비 상태를 바꾼다."""
        result = run(*args)
        desk.server.runner.set(**changes)
        return result
    desk.server.runner.run = change_after
    status, result = desk.run(**PEN)
    assert (status, result.code, result.motion_stopped) == (
        GoalStatus.STATUS_ABORTED, code, stopped)
    assert changes.get('detail', '') in result.detail
    desk.until(lambda: desk.states[-1].state in ('OFFLINE', 'ERROR'))
    last = desk.states[-1]
    assert (last.task_id, last.step_id, last.can_execute) == ('t', 's1', False)
    assert desk.run(**PEN)[1].code == 'ROBOT_NOT_READY' and len(desk.server.runner.jobs) == 1


def test_state_error_is_not_ready(bench):
    """상태를 읽다 오류가 나면 이전 정상 상태를 다시 보내지 않고 동작도 시작하지 않는지 확인한다."""
    desk = bench()

    def fail():
        """장비 상태 읽기 실패를 흉내 낸다."""
        raise RuntimeError('읽기 실패')
    desk.server.runner.status = fail
    desk.until(lambda: desk.states[-1].state == 'OFFLINE')
    assert '읽기 실패' in desk.states[-1].detail and not desk.states[-1].can_execute
    assert desk.run(**PEN)[1].code == 'ROBOT_NOT_READY' and not desk.server.runner.jobs


@pytest.mark.parametrize('changes', [
    {'robot_mode': 'off'}, {'control_mode': ''}, {'control_mode': 'both'}, {'sim.fault': 'fire'}])
def test_bad_settings(bench, changes):
    """잘못된 모드와 설정이면 서버를 열지 않는지 확인한다."""
    with pytest.raises(ValueError):
        bench(**changes)


def test_choose_modes():
    """launch 인자가 설정보다 우선하고, sim은 팀 도메인과 외부 탐색을 거절하는지 확인한다."""
    safe = {'ROS_DOMAIN_ID': '77', 'ROS_AUTOMATIC_DISCOVERY_RANGE': 'LOCALHOST'}
    settings = {'control_mode': '', 'team_domain': 50}
    assert choose_modes('off', '', settings, {}) == ''
    assert choose_modes('sim', 'grasp', {**settings, 'control_mode': 'vision'}, safe) == 'grasp'
    assert choose_modes('sim', '', {**settings, 'control_mode': 'vision'}, safe) == 'vision'
    assert choose_modes('real', 'vision', settings, {'ROS_DOMAIN_ID': '50'}) == 'vision'
    for mode, control, environ in (('sim', '', safe), ('fast', 'vision', safe),
                                   ('sim', 'vision', {**safe, 'ROS_DOMAIN_ID': '50'}),
                                   ('sim', 'vision', {'ROS_DOMAIN_ID': '77'})):
        with pytest.raises(ValueError):
            choose_modes(mode, control, settings, environ)


def test_no_device_modules():
    """서버 모듈을 불러와도 로봇·그리퍼·카메라 모듈이 함께 올라오지 않는지 확인한다."""
    code = ('import sys, assistant_robot.robot_server\n'
            'devices = {"dsr_msgs2", "pymodbus", "cv2", "sensor_msgs", "assistant_grasp"}\n'
            'bad = [n for n in sys.modules if n.split(".")[0] in devices or "pen_" in n]\n'
            'sys.exit(str(bad) if bad else 0)')
    assert subprocess.run([sys.executable, '-c', code]).returncode == 0
