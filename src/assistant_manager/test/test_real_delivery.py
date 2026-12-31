"""작업 관리자부터 실기 실행부의 자식 프로세스까지 이어서 검사한다. 장비, 카메라, 마이크를 쓰지 않는다.

로봇 프로그램은 assistant_robot/test의 대체 장비로 돌린다. Enter는 시험이 가상 터미널에서 대신 누른다.
"""
import sys
import threading
from pathlib import Path

import pytest
import support
from assistant_robot import robot_server
from rclpy.executors import MultiThreadedExecutor
from rclpy.parameter import Parameter
from support import Client, launched, read_parameters, submit
from test_delivery import ENDS, finish

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'assistant_robot/test'))
from test_real_runner import COMMANDS, stage  # noqa: E402,F401


class Line:
    """launch로 띄운 작업 관리자·AI와, 대체 장비를 움직이는 실기 로봇 서버를 묶은 객체."""

    def __init__(self, context, bench, monkeypatch):
        """bench는 Stage다. 서버가 그 실행부를 쓰게 하고 Enter를 누르기 시작한다."""
        self.bench, self.count = bench, 0
        monkeypatch.setattr(robot_server, 'make_runner', lambda *_: bench.runner)
        self.server = robot_server.RobotServer(
            namespace='assistant', context=context,
            parameter_overrides=read_parameters(
                '../../assistant_robot/config/robot_server.yaml',
                control_mode=bench.runner.mode, publish_seconds=0.05)
            + [Parameter('robot_mode', value='real')])
        self.executor = MultiThreadedExecutor(4, context=context)
        self.executor.add_node(self.server)
        self.threads = [threading.Thread(target=self.executor.spin, daemon=True),
                        threading.Thread(target=bench.answer, args=(b'\n',), daemon=True)]
        for thread in self.threads:
            thread.start()
        self.client = Client(context)

    def ask(self, text, wait=True):
        """음성으로 들어온 문장처럼 요청하고 종료 상태를 반환한다. wait가 False면 작업 ID를 반환한다."""
        self.count += 1
        task = submit(self.client, f'r{self.count}', text, 'VOICE').task_id
        return self.client.reach(task, *ENDS) if wait else task

    def ran(self):
        """지금까지 실행된 로봇 프로그램의 목록을 반환한다."""
        return [line.removesuffix(' --camera /camera/camera') for line in self.bench.programs]

    def close(self):
        """도는 로봇 프로그램을 멈춘 뒤 서버와 통신을 정리한다."""
        self.bench.runner.close()
        self.bench.stop.set()
        self.executor.shutdown()
        for thread in self.threads:
            thread.join()
        self.server.server.destroy()
        self.server.destroy_node()


@pytest.fixture
def line(context, stage, monkeypatch):  # noqa: F811
    """제어 방식과 상황을 골라 Line을 여는 함수를 반환한다. 끝나면 launch까지 정리한다."""
    opened = []
    monkeypatch.setattr(support, 'WAIT', 60.)  # 모드 2는 실제 길 계산에 품목마다 몇 초씩 걸린다

    def run(mode, scene=''):
        """작업 관리자와 실제 AI 해석을 launch로 띄우고 실기 서버를 연결한다."""
        process = launched('assistant_manager', 'voice_robot.launch.py', 'robot_mode:=real',
                           f'control_mode:={mode}', 'robot_server:=false')
        process.__enter__()
        opened.append(process)
        opened.append(Line(context, stage(mode, scene), monkeypatch))
        return opened[-1]
    yield run
    if len(opened) > 1:
        opened[1].close()
    if opened:
        opened[0].__exit__(None, None, None)
    if len(opened) > 1:
        finish(opened[1].client)


@pytest.mark.parametrize('mode', ['vision', 'grasp'])
def test_study_from_speech_to_robot(line, mode):
    """'공부 준비해 주세요'부터 정리까지 실제 해석과 실기 실행부로 순서대로 한 번씩 움직이는지 본다."""
    test = line(mode)
    for text, phase, done, left in (
            ('공부 준비해 주세요', 'SUCCEEDED', ['math_book', 'pen', 'eraser'], []),
            ('펜 정리해 주세요', 'SUCCEEDED', ['pen'], []),
            ('정리해 주세요', 'FAILED', ['eraser'], ['math_book'])):
        state = test.ask(text)
        assert (state.phase, list(state.completed_ids), list(state.unresolved_ids)) == (
            phase, done, left), (state, test.bench.log)
    assert state.code == 'NOT_IMPLEMENTED'
    assert test.ran() == [COMMANDS[mode, operation, item] for operation, item in (
        ('FETCH_ITEM', 'math_book'), ('FETCH_ITEM', 'pen'), ('FETCH_ITEM', 'eraser'),
        ('RETURN_ITEM', 'pen'), ('RETURN_ITEM', 'eraser'))]


@pytest.mark.parametrize('scene,phase,code', [
    ('not_found', 'FAILED', 'NOT_FOUND'), ('die', 'BLOCKED', 'GRIP_UNCERTAIN'),
    ('does_nothing', 'FAILED', 'ROBOT_NOT_READY')])
def test_trouble_holds_next_item(line, scene, phase, code):
    """로봇 프로그램이 실패하면 사유를 남기고 다음 품목의 프로그램을 실행하지 않는지 확인한다."""
    test = line('vision', scene)
    state = test.ask('펜과 지우개 주세요')
    assert (state.phase, state.code) == (phase, code), (state, test.bench.log)
    assert not state.completed_ids and test.ran() == ['route_run.py pen --go-home --auto']


def test_cancel_reaches_program(line):
    """작업 취소가 실행 중인 로봇 프로그램까지 가고, 든 물건은 놓은 뒤 다음 품목 없이 끝나는지 본다."""
    from assistant_interfaces.srv import CancelTask
    test = line('vision', 'slow')
    task = test.ask('펜과 지우개 주세요', wait=False)
    test.client.until(lambda: test.client.states and test.client.states[-1].stage == 'MOVING')
    assert test.client.call(CancelTask, task_id=task).accepted
    state = test.client.reach(task, *ENDS)
    assert state.phase == 'CANCELED' and test.ran() == ['route_run.py pen --go-home --auto']
    assert test.bench.calls.count('open') == 2 and not state.completed_ids
    assert test.ask('정리해 주세요').phase == 'SUCCEEDED'  # 놓은 물건은 찾아서 반납한다
    assert test.ran()[1:] == [f'route_run.py {name}_return --go-home --auto' for name in ('pen', 'eraser')]


def test_recover_after_crash(line, monkeypatch):
    """펜을 든 채 로봇 프로그램이 죽어 보류돼도, 복구로 집게를 열고 홈에 간 뒤 다시 가져올 수 있는지 본다."""
    from assistant_interfaces.srv import RecoverTask
    test = line('vision', 'die')
    blocked = test.ask('펜 주세요')
    assert blocked.phase == 'BLOCKED', blocked
    test.client.until(lambda: not test.server.busy)
    monkeypatch.setenv('SCENE', '')
    answer = test.client.call(RecoverTask, task_id=blocked.task_id)
    assert answer.accepted, answer
    state = test.client.reach(blocked.task_id, 'FAILED')
    assert (state.stage, state.code) == ('RECOVERED', 'GRIP_UNCERTAIN'), test.bench.log
    assert test.ran()[1:] == ['recover_home.py run']
    assert test.ask('펜 주세요').phase == 'SUCCEEDED'
