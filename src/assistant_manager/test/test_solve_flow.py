"""“N번 풀어 주세요”가 채점한 문제의 확인, 풀이, 판서, 해설로 이어지는지 검사한다. 장비, GPU, 마이크를 쓰지 않는다."""
import sys
import threading
from pathlib import Path

import pytest
import test_grade_flow
from assistant_ai.solver import solve
from assistant_interfaces.msg import GradeResult
from assistant_interfaces.srv import CancelTask
from assistant_robot import robot_runner, robot_server
from rclpy.executors import MultiThreadedExecutor
from rclpy.parameter import Parameter
from support import read_parameters, reply, settle
from test_grade_flow import ENDS, SUMMARY, Desk
from test_grade_flow import room as grade_room  # noqa: F401
from test_hint_flow import LEFT, RIGHT

from assistant_manager.action_worker import Speaker
from assistant_manager.grade_flow import PAGE_QUESTION
from assistant_manager.hint_flow import CONFIRM_GRADE, NOT_GRADED
from assistant_manager.question import NOT_READY, ROBOT_STOPPED, WIPE_NOTICE, announcement
from assistant_manager.solve_flow import SELECT_SOLVE

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'assistant_robot/test'))
from test_real_runner import stage  # noqa: E402,F401

INTRO = '3번 문제를 풀어 볼게요. 먼저 식을 잘 봐 주세요.'
SOLUTION = solve('2x+3=11', INTRO)
MARK = '3x+5 (일차방정식이면 ○, 아니면 ×)'


def results(page, problems, printed='130'):
    """{번호: 문제 글}을 채점 결과 목록으로 바꾼다. printed는 책에 인쇄된 쪽 번호다."""
    return [GradeResult(candidate_id=f'{page}/{number}', page=printed, problem_number=number,
                        problem_text=text, grade_state='INCORRECT')
            for number, text in problems.items()]


def start(desk, intent, number=''):
    """새 요청을 내고 해석 결과를 넣는다."""
    desk.count = getattr(desk, 'count', 0) + 1
    assert desk.logic.submit(f's{desk.count}', 'VOICE', desk.text)[0]
    desk.finish(data={'intent': intent, 'problem_number': number})


def grade(desk, page, printed='130', **problems):
    """{'n3': 식}으로 적은 문제가 있는 쪽의 채점을 끝낸다."""
    desk.text = ('왼쪽' if page == LEFT else '오른쪽') + ' 페이지 다 풀었어요'
    start(desk, 'GRADE')
    desk.finish()
    desk.finish(data={'observation_id': page})
    desk.finish(detail=SUMMARY, data={'results': results(
        page, {name[1:]: text for name, text in problems.items()}, printed)})
    desk.worker.problems.clear()
    desk.worker.started.clear()


def ask(desk, number='3', text=''):
    """풀이를 요청하고 해석까지 진행한다."""
    desk.text = text or f'{number}번 풀어 주세요'
    start(desk, 'SOLVE', number)


def answer(desk, choice):
    """현재 질문에 답한다."""
    assert desk.logic.answer(desk.state.task_id, desk.state.prompt_id, choice)[0]


@pytest.fixture
def desk():
    """왼쪽 페이지의 두 문제를 채점한 작업대를 만든다."""
    desk = Desk()
    grade(desk, LEFT, n3='2x+3=11', n5='x-4=3')
    return desk


def solved(desk, **changes):
    """3번을 확인받고 풀이 결과를 넣는다."""
    ask(desk)
    answer(desk, 'confirm')
    desk.finish(code=changes.pop('code', 'OK'), data={**SOLUTION, **changes})


# 순서 규칙. ROS 통신을 쓰지 않는다 ------------------------------------------------


@pytest.mark.parametrize('writes,code,phase', [
    (True, 'OK', 'SUCCEEDED'), (False, 'PREVIEW_ONLY', 'PREVIEWED'),
    (True, 'PREVIEW_ONLY', 'BLOCKED'), (False, 'OK', 'BLOCKED')])
def test_order(desk, writes, code, phase):
    """확인받기 전에는 풀지 않고, 채점한 원본으로 풀어 판서하며, 실제와 모의 결과를 섞지 않는지 확인한다."""
    desk.logic.writes = writes
    ask(desk)
    assert desk.steps == ['interpret'] and desk.state.question == '3번, 2x+3=11, 맞나요?'
    assert (desk.state.observation_id, desk.state.page) == (LEFT, '130')
    answer(desk, 'confirm')
    problem = desk.worker.problems[-1]
    assert (problem.candidate_id, problem.problem_number, problem.text, problem.read_state) == (
        f'{LEFT}/3', '3', '2x+3=11', 'READABLE')
    desk.finish(data=SOLUTION)
    assert desk.steps == ['interpret', 'solve', 'write'] and desk.state.stage == 'WRITE'
    assert desk.worker.problems[-1] == {
        'operation': 'WRITE', 'board_lines': SOLUTION['board_lines']}
    desk.finish(code=code)
    assert desk.state.phase == phase
    assert (desk.state.code == 'MODE_MISMATCH') == (phase == 'BLOCKED')


def test_instruction_is_kept(desk):
    """채점 때 붙인 안내문은 묻는 말에서만 빼고 풀이에는 그대로 넘기는지 확인한다."""
    grade(desk, LEFT, n3=MARK)
    ask(desk)
    assert desk.state.question == '3번, 3x+5, 맞나요?' and desk.state.problem_text == MARK
    answer(desk, 'confirm')
    assert desk.worker.problems[-1].text == MARK


@pytest.mark.parametrize('text,place,said', [
    ('142쪽 3번 풀어 주세요', LEFT, '142쪽 3번'), ('143 페이지의 3번 풀어 줘', RIGHT, '143쪽 3번'), ('오른쪽 페이지 3번 풀어 주세요', RIGHT, '3번')])
def test_said_page(text, place, said):
    """두 쪽에 같은 번호가 있어도 요청에 말한 쪽 번호로 그 쪽의 문제를 고르는지 확인한다."""
    desk = Desk()
    grade(desk, LEFT, '142', n3='2x=4')
    grade(desk, RIGHT, '143', n3='x+1=5')
    ask(desk, text=text)
    formula = '2x=4' if place == LEFT else 'x+1=5'
    assert desk.state.question == f'{said}, {formula}, 맞나요?'
    assert (desk.state.observation_id, desk.state.page) == (place, '142' if place == LEFT else '143')


@pytest.mark.parametrize('intent', ['SOLVE', 'HINT'])
def test_page_not_graded(desk, intent):
    """채점하지 않은 쪽을 말하면 다른 쪽의 같은 번호를 고르지 않고, 그 쪽을 채점할지 묻는지 확인한다."""
    desk.text = '142쪽 3번 풀어 주세요'
    start(desk, intent, '3')
    assert desk.state.question == NOT_GRADED.format(page='142')
    answer(desk, 'confirm')
    assert desk.state.question == PAGE_QUESTION and desk.state.intent == 'GRADE'


def test_page_number_unread():
    """쪽 번호를 읽지 못한 쪽은 말한 쪽일 수도 있으므로 그 쪽에서 찾아 식을 확인받는지 본다."""
    desk = Desk()
    grade(desk, LEFT, '', n3='2x=4')
    ask(desk, text='142쪽 3번 풀어 주세요')
    assert desk.state.question == '3번, 2x=4, 맞나요?'


@pytest.mark.parametrize('text', ['해가 x=3일 때, 상수 a의 값은?\n①1\n②3\n③5\n④7\n⑤9', '소와 닭이 모두 13마리 있는데 다리의 수를 세어 보니 모두 42개였다. 각각 몇 마리인지 구하시오.'])
def test_long_problem_is_not_read_out(text):
    """객관식과 문장 문제는 확인할 때 번호만 말하고, 문제 글은 화면과 풀이에 그대로 넘기는지 확인한다."""
    desk = Desk()
    grade(desk, LEFT, '141', n13=text)
    ask(desk, '13', '141쪽 13번 풀어 주세요')
    assert desk.state.question == '141쪽 13번 문제, 맞나요?' and desk.state.problem_text == text
    answer(desk, 'confirm')
    assert desk.worker.problems[-1].text == text


def test_words_only(desk):
    """쓸 수식이 없는 문제는 로봇을 움직이지 않고 해설을 끝까지 말해야 성공인지 확인한다."""
    for status, phase in (('ABORTED', 'FAILED'), ('SUCCEEDED', 'SUCCEEDED')):
        solved(desk, board_lines=[])
        assert desk.steps[-1] == 'say' and desk.worker.problems[-1] == SOLUTION['explanation']
        desk.finish(status=status, code='OK' if status == 'SUCCEEDED' else 'SPEAK_FAILED')
        assert desk.state.phase == phase and 'write' not in desk.steps


@pytest.mark.parametrize('changes,code', [
    ({'check_state': 'FAILED'}, 'CHECK_FAILED'),
    ({'code': 'NOT_IMPLEMENTED', 'check_state': 'UNKNOWN'}, 'NOT_IMPLEMENTED')])
def test_unchecked_is_not_written(desk, changes, code):
    """검산하지 못한 풀이는 판서하지 않고 해설과 답도 보이지 않는지 확인한다."""
    solved(desk, **changes)
    assert (desk.state.phase, desk.state.code) == ('FAILED', code)
    assert 'write' not in desk.steps and not desk.state.answer + desk.state.explanation


@pytest.mark.parametrize('text,asked', [('3번 풀어 주세요', True), ('왼쪽 3번 풀어 주세요', False)])
def test_same_number_on_both_pages(desk, text, asked):
    """두 쪽에 같은 번호가 있으면 최근 것으로 짐작하지 않고 어느 쪽인지 묻는지 확인한다."""
    grade(desk, RIGHT, n3='5x=10')
    ask(desk, text=text)
    if asked:
        assert desk.state.stage == 'SELECT_PAGE'
        assert [c.label for c in desk.state.choices] == ['왼쪽', '오른쪽']
        answer(desk, 'left')
    assert (desk.state.observation_id, desk.state.problem_text) == (LEFT, '2x+3=11')


@pytest.mark.parametrize('number', ['', '9'])
def test_asks_number(desk, number):
    """번호가 없거나 채점한 쪽에 없으면 읽은 번호 가운데 고르게 하는지 확인한다."""
    grade(desk, RIGHT, n5='', n7='x=1')
    ask(desk, number)
    assert desk.state.question == SELECT_SOLVE
    assert [c.label for c in desk.state.choices] == ['3번', '5번', '7번', '다시 채점']
    answer(desk, '7')
    assert desk.state.problem_text == 'x=1' and desk.steps == ['interpret']


def test_no(desk):
    """식이 틀렸다고 하면 풀지 않고 번호를 다시 묻고, 다시 채점을 고르면 채점부터 하는지 확인한다."""
    ask(desk)
    answer(desk, 'retry')
    assert desk.state.question == SELECT_SOLVE and not desk.state.problem_text
    answer(desk, '5')
    assert desk.state.question == '5번, x-4=3, 맞나요?'
    answer(desk, 'retry')
    answer(desk, 'grade')
    assert (desk.state.intent, desk.state.stage) == ('GRADE', 'SELECT_PAGE')
    assert desk.logic.selected is None
    assert desk.steps == ['interpret']


def test_unread_problem(desk):
    """읽지 못한 문제는 빈 식을 확인하지 않고 다시 채점하라고 알리는지 확인한다."""
    grade(desk, LEFT, n3='', n5='')
    for number in ('3', ''):
        ask(desk, number)
        assert (desk.state.phase, desk.state.code) == ('FAILED', 'PAGE_UNREADABLE')


@pytest.mark.parametrize('new', ['session', 'never'])
def test_other_student(desk, new):
    """채점한 적이 없거나 학습 세션이 바뀌면 이전 식을 쓰지 않고 먼저 채점할지 묻는지 확인한다."""
    if new == 'session':
        desk.logic.session_id = ''
    else:
        desk = Desk()
    ask(desk)
    assert desk.state.question == CONFIRM_GRADE and not desk.state.problem_text
    answer(desk, 'cancel')
    assert desk.state.phase == 'CANCELED' and desk.steps == ['interpret']


@pytest.mark.parametrize('fields,phase', [
    ({'status': 'CANCELED'}, 'CANCELED'), ({'status': 'ABORTED', 'code': 'PLAN_FAILED'}, 'FAILED'),
    ({'status': 'ABORTED', 'code': 'GRIP_UNCERTAIN', 'stopped': False}, 'BLOCKED')])
def test_cancel_writing(desk, fields, phase):
    """판서 중 취소는 로봇이 끝난 결과를 받은 뒤 끝나고, 실패나 마카를 든 상태를 취소로 덮지 않는지 확인한다."""
    solved(desk)
    assert desk.logic.cancel(desk.state.task_id)[0] and desk.state.phase == 'CANCELING'
    desk.finish(**fields)
    assert desk.state.phase == phase


def test_failure_words(desk):
    """실패와 보류를 학생이 들을 문장으로 바꾸는지 확인한다."""
    solved(desk)
    assert announcement(desk.state) == INTRO
    desk.state.phase = 'BLOCKED'
    assert announcement(desk.state) == ROBOT_STOPPED
    desk.state.phase, desk.state.code = 'FAILED', 'ROBOT_NOT_READY'
    assert announcement(desk.state) == NOT_READY


# 실제 통신 ---------------------------------------------------------------------


class Study:
    """채점 시험의 Room에 풀이 서버와 판서하는 로봇 서버를 더한 객체."""

    def __init__(self, room, mode, monkeypatch, bench=None):
        """mode는 sim이나 real이다. real이면 bench(Stage)의 대체 장비를 움직인다."""
        self.room, self.bench, self.threads = room, bench, []
        if bench:
            monkeypatch.setattr(robot_server, 'make_runner', lambda *_: bench.runner)
        self.server = robot_server.RobotServer(
            namespace='assistant', context=room.context, parameter_overrides=read_parameters(
                '../../assistant_robot/config/robot_server.yaml', control_mode='vision',
                publish_seconds=0.05, **{'sim.step_seconds': 0.05})
            + [Parameter('robot_mode', value=mode)])
        self.executor = MultiThreadedExecutor(4, context=room.context)
        self.executor.add_node(self.server)
        self.run(self.executor.spin)
        if bench:
            self.run(lambda: bench.answer(b'\n'))
        room.ai.open('solve')
        room.ai.results['solve'] = dict(SOLUTION)
        room.ai.results['grade'] = {'code': 'OK', 'detail': SUMMARY,
                                    'results': results(LEFT, {'3': '2x+3=11'})}
        worker = room.manager.logic.worker.workers['write']
        room.client.until(lambda: worker.robot.latest and worker.execute.client.server_is_ready()
                          and room.manager.logic.worker.workers['solve'].solve.servers())
        self.worker = worker
        room.end(room.send())
        room.ai.results['interpret'] = {'code': 'OK', 'intent': 'SOLVE', 'problem_number': '3'}

    def run(self, work):
        """work를 따로 도는 스레드로 시작한다."""
        self.threads.append(threading.Thread(target=work, daemon=True))
        self.threads[-1].start()

    def confirm(self):
        """3번 풀이를 요청하고 식이 맞다고 답한 뒤 작업 ID를 반환한다."""
        asked = self.room.client.reach(self.room.send('3번 풀어 주세요'), 'WAITING_USER')
        assert reply(self.room.client, asked, 'confirm') == 'OK'
        return asked.task_id

    def close(self):
        """로봇 서버를 정리하고 사라진 것까지 확인한다."""
        if self.bench:
            self.bench.runner.close()
            self.bench.stop.set()
        self.executor.shutdown()
        for thread in self.threads:
            thread.join()
        self.server.server.destroy()
        self.server.destroy_node()
        self.room.client.until(lambda: not self.worker.execute.servers())
        client, topic = self.room.client, self.worker.robot.topic  # Room이 같은 이름으로 내는 것은 Room이 정리한다
        client.until(lambda: 'robot_server' not in [
            info.node_name for info in client.node.get_publishers_info_by_topic(topic)])


@pytest.fixture
def study(grade_room, stage, monkeypatch):  # noqa: F811
    """Study를 여는 함수를 반환하고 끝나면 정리한다."""
    opened = []

    def run(mode='sim', scene=''):
        """작업 관리자부터 로봇 서버까지 연다."""
        if mode == 'real':
            monkeypatch.setattr(test_grade_flow, 'SCAN', '/assistant/robot/page_scan')
        room = grade_room(robot_mode=mode)
        bench = stage(scene=scene) if mode == 'real' else None
        opened.append(Study(room, mode, monkeypatch, bench))
        return opened[-1]
    yield run
    for item in opened:
        item.close()


@pytest.mark.parametrize('mode,phase', [('sim', 'PREVIEWED'), ('real', 'SUCCEEDED')])
def test_from_grading_to_board(study, mode, phase):
    """채점, 3번 확인, 풀이, 판서, 해설이 한 번씩 이어지고 다시 촬영하지 않는지 본다. real은 대체 장비다."""
    test = study(mode)
    room, before = test.room, len(test.room.spoken)
    state = room.client.reach(test.confirm(), 'PREVIEWED', *ENDS)
    settle(room.client)
    assert state.phase == phase, (state, test.bench and test.bench.log)
    goal = room.ai.goals['solve'][0]
    assert (goal.observation_id, goal.problem.text) == (LEFT, '2x+3=11')
    assert room.scans == ['left'] and len(room.ai.goals['grade']) == 1
    assert list(state.board_lines) == SOLUTION['board_lines'] and state.answer == 'x=4'
    intro, rest = SOLUTION['explanation'].split('\n', 1)
    assert room.spoken[before:] == ['3번, 2x+3=11, 맞나요?', intro, rest]
    assert 'speak' not in room.ai.canceled
    stages = [s.stage for s in room.client.states if s.phase == 'EXECUTING' and s.intent == 'SOLVE']
    assert set(stages) == {'WRITE', 'WRITING', 'RETREATING'}
    if test.bench:
        assert test.bench.programs == ['board_cycle.py cycle --camera /camera/camera --auto -- 2x=11-3 2x=8 x=4']


def test_says_before_wiping(study, monkeypatch):
    """보드에 남은 글씨를 지우기 시작하면 안내에 이어 한 번 알리고, 화면의 단계는 그대로인지 확인한다."""
    monkeypatch.setattr(robot_runner, 'WRITING', ('WIPING', *robot_runner.WRITING))
    test = study()
    room, before = test.room, len(test.room.spoken)
    assert room.client.reach(test.confirm(), 'PREVIEWED', *ENDS).phase == 'PREVIEWED'
    settle(room.client)
    intro, rest = SOLUTION['explanation'].split('\n', 1)
    assert room.spoken[before:] == ['3번, 2x+3=11, 맞나요?', intro, WIPE_NOTICE, rest]
    assert {s.stage for s in room.client.states if s.phase == 'EXECUTING' and s.intent == 'SOLVE'} == {'WRITE', 'WRITING', 'RETREATING'}


def test_failed_return_blocks(study):
    """쓰다가 마카를 든 채 멈추면 BLOCKED로 두고 해설 대신 관리자를 부르라고 말하는지 확인한다."""
    test = study('real', 'lost')
    state = test.room.end(test.confirm())
    assert (state.phase, state.code) == ('BLOCKED', 'GRIP_UNCERTAIN')
    assert test.room.spoken[-1] == ROBOT_STOPPED and test.bench.calls.count('open') == 1


def test_cancel_reaches_pen(study):
    """작업 취소가 쓰는 중인 프로그램까지 가고, 마카를 돌려놓은 뒤 CANCELED가 되는지 확인한다."""
    test = study('real', 'slow')
    task, client = test.confirm(), test.room.client
    client.until(lambda: client.states[-1].stage == 'WRITING')
    assert client.call(CancelTask, task_id=task).accepted
    assert client.reach(task, *ENDS).phase == 'CANCELED'
    assert test.bench.calls.count('open') == 2 and 'WRITING_ANSWER' not in ' '.join(test.bench.log)


@pytest.mark.parametrize('gone', ['solve', 'robot'])
def test_server_gone(study, gone):
    """풀이 서버나 로봇 서버가 없으면 이유를 남기고 끝나며 판서를 시작하지 않는지 확인한다."""
    test = study()
    if gone == 'solve':
        test.room.ai.close('solve')
        test.room.client.until(
            lambda: not test.room.manager.logic.worker.workers['solve'].solve.servers())
    else:
        test.server.runner.set(gripper_connected=False)
        test.room.client.until(lambda: not test.worker.robot.latest.gripper_connected)
    state = test.room.end(test.confirm())
    assert (state.phase, state.code) == (
        'FAILED', 'SERVER_UNAVAILABLE' if gone == 'solve' else 'ROBOT_NOT_READY')
    assert not test.server.runner.jobs and test.room.spoken[-1] == NOT_READY


def test_next_task_stops_explaining(study):
    """해설을 읽는 중에 판서가 끝나도 끊지 않고, 다음 요청이 오면 끊는지 확인한다."""
    from rclpy.task import Future
    test = study()
    room = test.room
    task = test.confirm()
    room.ai.gates['speak'] = Future(executor=room.client.executor)
    room.client.reach(task, 'PREVIEWED')
    settle(room.client)
    assert 'speak' not in room.ai.canceled and isinstance(room.manager.speaker, Speaker)
    room.send('3번 풀어 주세요')
    room.client.until(lambda: 'speak' in room.ai.canceled)
