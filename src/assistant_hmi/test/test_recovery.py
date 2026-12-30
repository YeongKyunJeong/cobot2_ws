"""멈춘 작업의 복구가 정한 순서와 조건으로만 진행되는지 시험한다."""
import asyncio

import numpy as np
import pytest

from assistant_hmi.messages import student_message
from assistant_hmi.mock_manager import MockTaskManager
from assistant_hmi.mock_robot import MockRobot
from assistant_hmi.recovery import recovery_view
from assistant_hmi.server import load_yaml
from assistant_hmi.sim_robot import SimRobot
from helpers import OPERATOR, ask, login, wait


def stopped(check, scenario='ROBOT_STOP', robot=None):
    """책을 옮기다 멈춘 관리자를 만들어 check를 실행하고, 그 뒤 발행된 상태를 반환한다."""
    states = []

    async def run():
        """멈춘 뒤 안전 정지가 풀린 상황까지 만든다."""
        arm = robot or MockRobot(load_yaml('manual.yaml'))
        manager = MockTaskManager({**load_yaml('mock.yaml'), 'step_seconds': 0.01}, states.append, arm)
        manager.scenario = scenario
        await manager.submit('r', 'TEXT', '수학책 주세요', 'student')
        await manager.runner
        states.clear()
        await check(manager, manager.state['task_id'])
        await manager.close()
    asyncio.run(run())
    return states


def test_order_and_result():
    """열림을 확인한 뒤 홈으로 가고, 원인을 남긴 실패로 끝나며, 같은 세션에서 새 요청을 받는다."""
    async def check(manager, task):
        """한 번 요청하고 진행 중에 다시 누른다."""
        session = manager.session_id
        manager.robot.release()
        assert (await manager.recover('other'))['code'] == 'NOT_BLOCKED'
        assert (await manager.recover(task))['accepted']
        assert (await manager.recover(task))['code'] == 'RECOVERING'
        assert (await manager.submit('r2', 'TEXT', '펜 주세요', 'student'))['code'] == 'BUSY'
        await manager.runner
        assert recovery_view(manager.state, manager)['done']
        assert manager.robot.gripper_state == 'OPEN'
        assert np.allclose(manager.robot.joints, manager.robot.home)
        assert (await manager.recover(task))['code'] == 'NOT_BLOCKED'
        assert (await manager.submit('r3', 'TEXT', '펜 주세요', 'student'))['session_id'] == session
    states = stopped(check)[:3]
    assert [(state['phase'], state['stage']) for state in states] == [
        ('BLOCKED', 'RECOVER_OPEN'), ('BLOCKED', 'RECOVER_HOME'), ('FAILED', 'RECOVERED')]
    assert {state['code'] for state in states} == {'SAFETY_STOP'}
    assert states[-1]['unresolved_ids'] == ['math_book']
    assert '다시 준비' in student_message(states[-1])
    assert '관리자에게' in student_message({**states[-1], 'stage': ''})   # 실패만으로 복구됐다고 하지 않는다.


@pytest.mark.parametrize('field, value, name', [
    ('safety_state', 'PROTECTIVE_STOP', '안전 정지'), ('safety_state', 'UNKNOWN', '안전 정지'),
    ('motion_inhibited', True, '제어부 동작'), ('state', 'MOVING', '이전 동작'),
    ('driver_connected', False, '로봇 연결'), ('gripper_connected', False, '그리퍼 연결')])
def test_every_refusal_is_shown_first(field, value, name):
    """거절하는 조건은 모두 화면에 먼저 보이고, 거절 이유로도 같은 조건을 알린다."""
    async def check(manager, task):
        """로봇 상태 하나만 바꿔 요청한다."""
        manager.robot.release()
        assert recovery_view(manager.state, manager)['ready']
        normal = manager.robot.snapshot()
        manager.robot.snapshot = lambda: {**normal, field: value}
        view = recovery_view(manager.state, manager)
        assert not view['ready'] and name in [row['name'] for row in view['conditions'] if not row['ok']]
        reply = await manager.recover(task)
        assert reply['code'] == 'NOT_READY' and reply['detail'].split(':')[0] in [
            row['name'] for row in view['conditions'] if not row['ok']]
    assert stopped(check) == []


def test_failure_and_stop_keep_blocked():
    """열림을 확인하지 못하거나 도중에 정지하면 홈으로 가지 않고 이유와 함께 보류를 유지한다."""
    async def check(manager, task):
        """실패, 정지, 성공 순서로 복구한다."""
        manager.robot.release()
        await manager.recover(task)
        await manager.runner
        assert manager.state['phase'] == 'BLOCKED' and '홈으로 가지 않음' in manager.state['detail']
        manager.scenario = 'NORMAL'
        await manager.recover(task)
        await asyncio.sleep(0)
        assert manager.halt() and manager.robot.inhibited
        assert manager.state['code'] == 'RECOVERY_FAILED' and '긴급 정지' in manager.state['detail']
        await asyncio.sleep(0.05)
        assert manager.state['phase'] == 'BLOCKED' and not manager.recovering
        manager.robot.release()
        await manager.recover(task)
        await manager.runner
        assert manager.state['stage'] == 'RECOVERED' and manager.state['code'] == 'SAFETY_STOP'
    states = stopped(check, 'RECOVER_FAIL')
    assert [state['stage'] for state in states] == [
        'RECOVER_OPEN', '', 'RECOVER_OPEN', '', 'RECOVER_OPEN', 'RECOVER_HOME', 'RECOVERED']


def test_gazebo_robot_drops_then_goes_home():
    """Gazebo 로봇도 들고 있던 책을 놓은 뒤 홈으로 간다."""
    config = {**load_yaml('sim.yaml'), 'joint_deg_per_second': 900, 'linear_mm_per_second': 6000}
    robot = SimRobot(load_yaml('manual.yaml'), config)

    async def check(manager, task):
        """책을 든 채 멈춘 상황에서 복구한다."""
        assert robot.held
        robot.release()
        assert (await manager.recover(task))['accepted']
        await manager.runner
        assert robot.held is None and np.allclose(robot.joints, robot.home)
    assert stopped(check, robot=robot)[-1]['stage'] == 'RECOVERED'


def test_only_operator_and_saved(env):
    """학생은 복구할 수 없고, 복구 과정과 원인은 실패한 작업의 이력에 남는다."""
    client, store, prefix = env
    login(client, prefix + 'a')
    client.post('/api/mock/scenario', json={'name': 'ROBOT_STOP'})
    task = ask(client, '펜 주세요').json()['task_id']
    wait(client, 'BLOCKED')
    url = f'/api/operator/tasks/{task}/recover'
    assert client.post(url).status_code == 401
    refused = client.post(url, headers=OPERATOR)
    assert refused.status_code == 409 and '안전 정지' in str(refused.json())
    client.post('/api/operator/robot/unlock', headers=OPERATOR)
    assert client.post(url, headers=OPERATOR).status_code == 202
    wait(client, 'FAILED', storage='SAVED')
    events = store.get_task(task)['events'][-4:]
    assert [event['stage'] for event in events] == ['', 'RECOVER_OPEN', 'RECOVER_HOME', 'RECOVERED']
    assert {event['code'] for event in events} == {'SAFETY_STOP'}
