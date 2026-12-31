"""판서 요청이 마카 집기, 쓰기, 돌려놓기까지 이어지고 실패와 취소를 구분하는지 대체 장비로 검사한다.

실제 로봇, 그리퍼에 접근하지 않는다. 경로 계산, 이동 순서, 보드 범위 검사, 자식 프로세스는 실제 것을 쓴다.
"""
import os
import subprocess
import sys

import pytest
from action_msgs.msg import GoalStatus
from assistant_robot.board_check import check_lines
from assistant_robot.robot_runner import MARKER, Job
from test_real_runner import REPO, stage  # noqa: F401
from test_robot_server import bench  # noqa: F401

LINES = ('2x=11-3', '2x=8', 'x=4')
STAGES = ['GRASPING', 'MOVING', 'WRITING', 'WRITING_ANSWER', 'PLACING', 'VERIFYING', 'RETREATING']
WRITE = {'operation': 'WRITE', 'board_lines': list(LINES)}


def write(test, lines=LINES, **options):
    """Stage의 실행부로 판서 하나를 끝까지 돌려 Result를 반환한다."""
    job = Job('WRITE', MARKER, MARKER, '', '', 'task-1', 'step-1', lines)
    assert not test.runner.unsupported(job)
    import test_real_runner
    make, test_real_runner.make_job = test_real_runner.make_job, lambda *_: job
    try:
        return test.run('WRITE', MARKER, **options)
    finally:
        test_real_runner.make_job = make


@pytest.mark.parametrize('lines', [
    LINES, ('-\\frac{3}{4}×(-2)', '=\\frac{3}{2}'), ('x=4',)])
def test_whole_cycle(stage, lines):  # noqa: F811
    """마카를 한 번 집어 모든 획을 쓰고 돌려놓은 뒤에만 OK이고, 든 동안의 상태가 맞는지 확인한다."""
    test, seen = stage(), {}

    def on_stage(name):
        """단계와 그때의 상태를 모은다."""
        test.stages.append(name)
        seen[name] = test.runner.status()
    result = write(test, lines, on_stage=on_stage)
    assert (result.code, result.stopped) == ('OK', True), (result, test.log)
    assert test.stages == STAGES and '눈으로 확인' in result.detail
    assert test.programs == [' '.join(('board_cycle.py cycle --camera /camera/camera --auto --', *lines))]
    landed, total = test.calls[-1].split()[1::2]
    assert landed == total and [c for c in test.calls if c in ('open', 'close')] == [
        'open', 'close', 'open']
    for name, state in seen.items():
        held = name in ('MOVING', 'WRITING', 'WRITING_ANSWER', 'PLACING')
        assert state.held_object_id == (MARKER if held else ''), name
    assert test.runner.status().problem() is None and not test.runner.programs.last_modes()


@pytest.mark.parametrize('when,placed', [
    ('GRASPING', False), ('MOVING', True), ('WRITING', True)])
def test_cancel(stage, when, placed):  # noqa: F811
    """집기 전 취소는 바로 멈추고, 집은 뒤에는 남은 획을 버리고 마카를 돌려놓은 다음 끝나는지 확인한다."""
    test = stage(scene='slow')
    result = write(test, canceled=lambda: when in test.stages)
    assert (result.code, result.stopped) == ('CANCELED', True), (result, test.log)
    assert 'WRITING_ANSWER' not in test.stages and ('PLACING' in test.stages) == placed
    assert ('ink' in test.calls) == (when == 'WRITING')
    assert test.runner.status().problem() is None


@pytest.mark.parametrize('scene,code', [
    ('empty', 'GRIP_UNCERTAIN'), ('lost', 'GRIP_UNCERTAIN'), ('die', 'GRIP_UNCERTAIN'),
    ('does_nothing', 'ROBOT_NOT_READY')])
def test_failures(stage, scene, code):  # noqa: F811
    """헛잡음, 자세 어긋남, 쓰다가 죽음을 성공으로 보지 않고 든 마카를 놓지 않는지 확인한다.

    헛잡으면 집게가 닫힌 채 남으므로 비었다고 단정하지 않는다.
    """
    test = stage(scene=scene)
    result = write(test)
    assert result.code == code, (result, test.log)
    held = scene in ('lost', 'die')
    assert test.runner.status().held_object_id == (MARKER if held else '')
    assert test.calls.count('open') == (scene != 'does_nothing')
    if scene == 'lost':
        assert 'unexpected TCP pose' in result.detail


def test_operator_refuses(stage):  # noqa: F811
    """확인 입력을 거절하면 마카를 집지 않는지 확인한다."""
    test = stage(ask=True)
    assert write(test, key=b'\x04').code == 'OPERATOR_STOPPED' and 'close' not in test.calls


def test_only_mode_one_writes(stage):  # noqa: F811
    """모드 2에는 판서가 없으므로 모드 1의 것으로 넘기지 않고 거절하는지 확인한다."""
    assert stage('grasp').runner.unsupported(Job('WRITE', MARKER, MARKER, '', '', 't', 's', LINES))


@pytest.mark.parametrize('lines,code', [
    ([], 'EMPTY_BOARD_LINES'), (['x=4', ' '], 'EMPTY_BOARD_LINES'),
    (['답은 4'], 'UNSUPPORTED_GLYPH'), (['\\없음{1}'], 'UNSUPPORTED_GLYPH'),
    (['x+1' * 30], 'BOARD_BOUNDS_EXCEEDED')])
def test_bad_lines(bench, lines, code):  # noqa: F811
    """쓸 수 없는 수식은 실행부를 부르지 않고 사유를 돌려주는지 확인한다."""
    assert check_lines(lines)[0] == code and check_lines(LINES) is None
    desk = bench()
    status, result = desk.run(operation='WRITE', board_lines=lines)
    assert (status, result.code, result.motion_stopped) == (GoalStatus.STATUS_ABORTED, code, True)
    assert not desk.server.runner.jobs and not desk.stages


def test_sim_is_preview(bench):  # noqa: F811
    """모의 판서는 OK가 아니라 PREVIEW_ONLY로 끝나고, 쓰는 동안 WRITING으로 알리는지 확인한다."""
    desk = bench()
    status, result = desk.run(**WRITE)
    assert (status, result.code, result.gripper_state) == (
        GoalStatus.STATUS_SUCCEEDED, 'PREVIEW_ONLY', 'OPEN')
    assert desk.stages == STAGES and 'WRITING' in [state.state for state in desk.states]
    desk.until(lambda: desk.states[-1].can_execute)


def test_sim_mode_two_refuses(bench):  # noqa: F811
    """모의에서도 모드 2의 판서는 실기와 같이 거절하는지 확인한다."""
    assert bench(control_mode='grasp').run(**WRITE)[1].code == 'NOT_IMPLEMENTED'


def test_plan_moves_nothing(tmp_path):
    """plan은 ROS 환경 없이 경로만 계산하고, cycle은 팀 도메인이 아니면 시작하지 않는지 확인한다."""
    def run(*words):
        """프로그램을 실행해 (종료 코드, 화면 글)을 반환한다."""
        done = subprocess.run(
            [sys.executable, str(REPO / 'scripts/board_write.py'), *words], cwd=tmp_path,
            env={**os.environ, 'ROS_DOMAIN_ID': '101'}, capture_output=True, text=True)
        return done.returncode, done.stdout + done.stderr
    code, text = run('plan', '--', *LINES)
    assert code == 0 and '3줄' in text and '16번째' in text, text
    assert run('plan', '--', '가')[0] == 1 and run('cycle', '--', *LINES)[0] == 2
