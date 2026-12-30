"""Gazebo에 그릴 로봇 동작이 닿는 범위 안에서 흐름대로 이어지는지 시험한다. Gazebo와 DB는 쓰지 않는다."""
import asyncio
import time
from types import SimpleNamespace

import numpy as np
import pytest
import yaml

from assistant_hmi import mock_robot, sim_robot
from assistant_hmi.arm import frames, reading
from assistant_hmi.gazebo import Gazebo
from assistant_hmi.mock_manager import MockTaskManager
from assistant_hmi.sim_scene import ROOT, robot_poses, world


def load(name):
    """config 폴더의 설정을 읽는다."""
    return yaml.safe_load((ROOT / 'config' / name).read_text(encoding='utf-8'))


@pytest.fixture
def clock(monkeypatch):
    """기다리는 시간을 건너뛰는 가짜 시계다. 계산 횟수는 실제와 같다."""
    now, pause = [0.0], asyncio.sleep

    async def sleep(seconds):
        """시계만 앞으로 돌리고 다른 일에 차례를 넘긴다."""
        now[0] += max(0, seconds)
        await pause(0)

    fake = SimpleNamespace(sleep=sleep, create_task=asyncio.create_task)
    for module in (mock_robot, sim_robot):
        monkeypatch.setattr(module, 'time', SimpleNamespace(monotonic=lambda: now[0]))
        monkeypatch.setattr(module, 'asyncio', fake)
    return now


def make(watch=None):
    """로봇을 만든다. watch면 팔이 움직일 때마다 (이전, 다음 관절)을 넣는다."""
    robot = sim_robot.SimRobot(load('manual.yaml'), load('sim.yaml'))
    place = robot._place

    def record(joints, guard=True):
        """한 번에 움직인 거리를 기록하고 원래대로 옮긴다."""
        if watch is not None:
            watch.append((robot.joints, joints))
        place(joints, guard)

    robot._place = record
    return robot


def test_home_matches_measured_value():
    """홈 관절값을 넣으면 로봇 담당이 잰 홈 끝점이 나온다."""
    assert reading(np.radians([0, 0, 90, 0, 90, 0]))[6:9] == pytest.approx([367.4, 6.3, 215.3], abs=1)


@pytest.mark.parametrize('scenario, text, answers', [
    ('NORMAL', '수학 공부 준비해 줘', ()), ('NORMAL', '정리해 주세요', ()), ('NORMAL', '펜과 지우개 주세요', ()),
    ('NORMAL', '다 풀었어요', ()), ('PAGE_UNREADABLE', '다 풀었어요', ()),
    ('NORMAL', '2번 문제 풀이해 줘', ('confirm',)), ('ROBOT_STOP', '수학 공부 준비해 줘', ()),
    ('ROBOT_STOP', '2번 문제 풀이해 줘', ('confirm',))])
def test_every_flow_moves_smoothly(clock, scenario, text, answers):
    """모든 흐름에서 팔이 닿고, 갑자기 튀지 않으며, 책상을 뚫지 않는다."""
    moves, states, phases = [], [], []
    robot = make(moves)

    async def run():
        """작업 하나를 끝까지 진행한다."""
        manager = MockTaskManager(load('mock.yaml'), lambda state: phases.append(state), robot)
        if '정리' in text:    # 정리는 이 세션에서 가져온 물건만 한다.
            await manager.submit('ready', 'TEXT', '수학 공부 준비해 줘', 'student')
            await manager.runner
        manager.scenario = scenario
        robot.on_change = lambda: states.append(robot.snapshot())
        await manager.submit('r', 'TEXT', text, 'student')
        waiting = iter(answers)
        while not manager.runner.done():
            await asyncio.sleep(0)
            if manager.state['phase'] == 'WAITING_USER' and not manager.choice.done():
                await manager.answer(manager.state['task_id'], manager.state['prompt_id'], next(waiting))
        return manager

    asyncio.run(run())
    last = phases[-1]
    assert last['phase'] == {'PAGE_UNREADABLE': 'FAILED', 'ROBOT_STOP': 'BLOCKED'}.get(
        scenario, 'SUCCEEDED'), last['detail']
    assert last['code'] != 'INTERNAL_ERROR'
    steps = np.array([after - before for before, after in moves])
    assert np.degrees(np.abs(steps).max()) < 5
    assert min(frames(joints)[-1][2, 3] for _, joints in moves) > 0.049
    if scenario == 'ROBOT_STOP':
        assert robot.held and robot.gripper_state == 'UNKNOWN' and robot.inhibited
        return
    assert robot.held is None and robot.gripper_state == 'OPEN'
    assert np.allclose(robot.joints, robot.home)
    if last['completed_ids']:
        moved = set(last['completed_ids'])
        assert moved == ({'pen', 'eraser'} if '주세요' in text and '정리' not in text
                         else {'math_book', 'pen', 'eraser'})
        assert {state['held_object_id'] for state in states} >= moved
        for item in ('math_book', 'pen', 'eraser'):
            place = 'DESK' if item in moved and '정리' not in text else 'STORAGE'
            assert np.allclose(robot.items[item], robot._spot(item, place))
    if '풀이' in text:
        assert len(robot.ink) == 64 and any(state['state'] == 'WRITING' for state in states)


def test_open_after_stop_drops_and_next_task_recovers(clock):
    """들고 멈춘 물건은 해제해도 그대로 있고, 그리퍼를 열면 떨어지며, 다음 작업은 정상으로 이어진다."""
    robot = make()

    async def run():
        """물건을 든 채 정지시킨 뒤 해제하고 연다."""
        await robot.perform({'name': 'MOVE', 'item': 'math_book', 'to': 'DESK', 'half': True}, 0)
        robot.lock(unsure_grip=True)
        robot.release()
        assert robot.held
        robot.grip(True)
        await robot.fingers
        assert robot.held is None and robot.items['math_book'][2, 3] == pytest.approx(0.01)
        await robot.perform({'name': 'MOVE', 'item': 'eraser', 'to': 'DESK', 'half': True}, 0)
        await robot.perform({'name': 'MOVE', 'item': 'pen', 'to': 'DESK'}, 0)
        assert np.allclose(robot.items['eraser'], robot._spot('eraser', 'STORAGE'))

    asyncio.run(run())


def test_manual_stops_before_desk_and_home_rises_only_to_home_height(clock):
    """아래로 계속 눌러도 책상 앞에서 멈추고, 홈으로 갈 때는 홈 높이까지만 수직으로 올라간다."""
    moves = []
    robot = make(moves)

    async def run():
        """바닥까지 내려간 뒤 옆으로 옮기고 홈으로 돌아온다."""
        robot.jog('Z', -30)
        await robot.mover
        assert robot.limited and 50 <= robot.position[8] < 52
        moves.clear()
        robot.go_home({'joint': 5, 'rotation': 5, 'linear': 30})
        await robot.mover

    asyncio.run(run())
    heights = [frames(joints)[-1][2, 3] * 1000 for _, joints in moves]
    assert max(heights) < 216 and not robot.limited
    assert np.allclose(robot.joints, robot.home)


def test_backend_never_waits_for_gazebo():
    """Gazebo가 꺼져 있어도 백엔드의 다른 일이 늦어지지 않는다. 긴급 정지가 밀리면 안 되기 때문이다."""
    viewer = Gazebo(make().drawing)
    longest, last, end = 0, time.monotonic(), time.monotonic() + 3
    while time.monotonic() < end:
        time.sleep(0.01)
        longest, last = max(longest, time.monotonic() - last), time.monotonic()
    viewer.close()
    assert longest < 0.2 and not viewer.process.is_alive()


def test_scene_has_every_drawn_part():
    """그리려는 부품과 물건이 모두 장면 파일에 있다."""
    robot, scene = make(), world(load('sim.yaml'))
    drawing, _ = robot.drawing()
    for name in {**robot_poses(drawing['links'], drawing['width']), **drawing['items']}:
        assert f'<model name="{name}">' in scene
