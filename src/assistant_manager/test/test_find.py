"""“142쪽 5번 풀어 주세요”가 예전에 채점한 문제를 찾아 확인받는지 검사한다. 백엔드는 시험용 서비스로 대신한다."""
import pytest
from assistant_interfaces.srv import CancelTask, FindProblem
from rclpy.callback_groups import ReentrantCallbackGroup
from support import reply
from test_grade_flow import ENDS, Desk
from test_grade_flow import room as grade_room  # noqa: F401
from test_hint_flow import LEFT, RIGHT
from test_solve_flow import SOLUTION, answer, grade

from assistant_manager.hint_flow import CONFIRM_GRADE, NOT_GRADED
from assistant_manager.solve_flow import SELECT_SOLVE

OLD = '3x+5 (일차방정식이면 ○, 아니면 ×)'


def interpret(desk, **data):
    """새 요청에 정해진 해석 결과를 넣는다."""
    desk.count = getattr(desk, 'count', 0) + 1
    assert desk.logic.submit(f'f{desk.count}', 'VOICE', '시험')[0]
    desk.finish(data={'intent': 'SOLVE', **data})


@pytest.fixture
def desk():
    """왼쪽 130쪽의 3번과 5번을 채점한 작업대를 만든다."""
    desk = Desk()
    grade(desk, LEFT, n3='2x+3=11', n5='x-4=3')
    return desk


def test_old_problem(desk):
    """채점하지 않은 쪽이면 저장된 문제를 찾아 쪽수까지 확인받고, 맞다고 할 때만 푸는지 확인한다."""
    interpret(desk, problem_number='5', page=' 142 ')
    assert desk.steps[-1] == 'find' and desk.worker.problems == [('142', '5')]
    assert (desk.state.phase, desk.state.stage) == ('OBSERVING', 'FIND_PROBLEM')
    desk.finish(data={'problem_text': OLD})
    assert desk.state.question == '142쪽 5번, 3x+5, 맞나요?' and 'solve' not in desk.steps
    assert (desk.state.page, desk.state.problem_number, desk.state.problem_text) == ('142', '5', OLD)
    assert not desk.state.observation_id
    answer(desk, 'confirm')
    problem = desk.worker.problems[-1]
    assert desk.steps[-1] == 'solve' and (problem.problem_number, problem.text) == ('5', OLD)
    desk.finish(data=SOLUTION)
    assert desk.steps[-1] == 'write'


def test_graded_page_first(desk):
    """이번에 채점한 쪽이면 묻지 않고 그 문제를 쓰는지, 두 쪽에 같은 번호가 있어도 쪽수로 고르는지 확인한다."""
    grade(desk, RIGHT, n5='5x=10')
    for item in desk.logic.grading.hints.pages[RIGHT.split('/')[0]][1].values():
        item.page = '131'
    for page, question in (('130', '130쪽 5번, x-4=3, 맞나요?'), ('131', '131쪽 5번, 5x=10, 맞나요?')):
        interpret(desk, problem_number='5', page=page)
        assert desk.state.question == question and 'find' not in desk.steps
        desk.logic.cancel(desk.state.task_id)


@pytest.mark.parametrize('graded', [True, False])
def test_not_found(desk, graded):
    """못 찾으면 다른 쪽의 같은 번호로 짐작하지 않고 먼저 채점할지 묻는지 확인한다."""
    desk = desk if graded else Desk()
    interpret(desk, problem_number='5', page='142')
    desk.finish(data={'problem_text': ''})
    assert desk.state.question == NOT_GRADED.format(page='142') and not desk.state.problem_text + desk.state.page
    answer(desk, 'confirm')
    assert desk.state.intent == 'GRADE'


def test_page_number_unread(desk):
    """채점할 때 쪽 번호를 읽지 못한 쪽이 있으면, 저장된 문제도 없을 때 그 쪽의 문제인지 식을 확인받는지 본다."""
    for item in desk.logic.grading.hints.pages[LEFT.split('/')[0]][1].values():
        item.page = ''
    interpret(desk, problem_number='5', page='142')
    desk.finish(data={'problem_text': ''})
    assert desk.state.question == '5번, x-4=3, 맞나요?'


@pytest.mark.parametrize('graded', [True, False])
def test_no(desk, graded):
    """예전 문제가 아니라고 하면 이번에 채점한 번호를 고르게 하고, 채점한 적이 없으면 채점할지 묻는지 확인한다."""
    if not graded:
        desk.logic.session_id = ''  # 다른 세션의 문제를 보이면 안 된다
    interpret(desk, problem_number='5', page='142')
    desk.finish(data={'problem_text': OLD})
    answer(desk, 'retry')
    assert desk.state.question == (SELECT_SOLVE if graded else CONFIRM_GRADE)
    assert not desk.state.problem_text and desk.logic.selected is None


@pytest.mark.parametrize('data', [{'problem_number': '5'}, {'problem_number': '5', 'page': ''}])
def test_without_page(desk, data):
    """쪽수가 없거나 AI가 아직 채우지 않으면 전과 똑같이 진행하고, 앞 요청의 쪽수를 이어 쓰지 않는지 확인한다."""
    interpret(desk, problem_number='5', page='142')
    desk.finish(data={'problem_text': OLD})
    desk.logic.cancel(desk.state.task_id)
    desk.worker.started.clear()
    interpret(desk, **data)
    assert desk.state.question == '5번, x-4=3, 맞나요?' and desk.steps == ['interpret']


# 실제 통신 ---------------------------------------------------------------------


class Backend:
    """시험용 HMI 백엔드. answers에 있는 문제만 찾아 준다. hold면 답을 미룬다."""

    def __init__(self, room):
        """서비스를 열고 작업 관리자가 찾을 때까지 기다린다."""
        self.answers, self.asked, self.hold = {('142', '5'): '2x+3=11'}, [], None
        self.node = room.ai.node
        self.service = self.node.create_service(
            FindProblem, 'problem/find', self.on_find, callback_group=ReentrantCallbackGroup())
        self.worker = room.manager.logic.worker.workers['find']
        room.client.until(self.worker.client.service_is_ready)

    async def on_find(self, request, response):
        """요청을 기록하고 저장된 문제를 돌려준다."""
        self.asked.append((request.page, request.problem_number))
        if self.hold:
            await self.hold
        text = self.answers.get(self.asked[-1], '')
        response.found, response.problem_text, response.code = bool(text), text, 'OK' if text else 'NOT_FOUND'
        return response


def send(room, page):
    """page쪽 5번 풀이를 요청하고 질문이 나온 상태를 반환한다."""
    room.ai.results['interpret'] = {'code': 'OK', 'intent': 'SOLVE', 'problem_number': '5', 'page': page}
    return room.client.reach(room.send(f'{page}쪽 5번 풀어 주세요'), 'WAITING_USER', *ENDS)


def test_service(grade_room):  # noqa: F811
    """채점한 적이 없어도 서비스로 찾아 확인받고, 저장되지 않은 문제면 채점할지 묻는지 확인한다."""
    room = grade_room(find_limit_seconds=5.0)
    backend = Backend(room)
    state = send(room, '142')
    assert state.question == '142쪽 5번, 2x+3=11, 맞나요?' and room.spoken[-1:] in ([], [state.question])
    assert room.client.call(CancelTask, task_id=state.task_id).accepted
    room.client.reach(state.task_id, 'CANCELED')
    state = send(room, '99')
    assert state.question == NOT_GRADED.format(page='99') and backend.asked == [('142', '5'), ('99', '5')]
    assert reply(room.client, state, 'cancel') == 'OK' and not room.scans


def test_backend_off(grade_room):  # noqa: F811
    """백엔드가 꺼져 있으면 실패하지 않고 바로 채점할지 묻는지 확인한다."""
    assert send(grade_room(), '142').question == NOT_GRADED.format(page='142')


def test_backend_late(grade_room):  # noqa: F811
    """답이 늦으면 채점할지 묻고 늦은 답은 버리며, 찾는 중에 취소하면 바로 끝나는지 확인한다."""
    from rclpy.task import Future
    room = grade_room(find_limit_seconds=0.3)
    backend = Backend(room)
    backend.hold = Future(executor=room.client.executor)
    state = send(room, '142')
    assert state.question == NOT_GRADED.format(page='142') and backend.asked == [('142', '5')] and not backend.worker.calls
    backend.hold.set_result(None)
    for _ in range(5):
        room.client.executor.spin_once(timeout_sec=0.05)
    assert room.client.states[-1].question == NOT_GRADED.format(page='142')
    room.client.call(CancelTask, task_id=state.task_id)
    backend.hold, backend.worker.limit_seconds = Future(executor=room.client.executor), 20.0
    task = room.send('142쪽 5번 풀어 주세요')
    room.client.until(lambda: room.client.states[-1].stage == 'FIND_PROBLEM')
    assert room.client.call(CancelTask, task_id=task).accepted
    assert room.client.reach(task, *ENDS).phase == 'CANCELED' and not backend.worker.calls
    backend.hold.set_result(None)
