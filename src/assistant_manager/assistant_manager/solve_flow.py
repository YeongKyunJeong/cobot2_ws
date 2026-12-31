"""“N번 풀어 주세요”에서 채점할 때 읽은 문제를 골라 확인받고 풀이로 넘기는 순서를 정한다.

입력은 보관한 채점 결과와 요청한 번호, 출력은 질문과 풀이 단계 요청이다. ROS 통신과 장비를 직접 쓰지 않는다.
풀이를 위해 다시 촬영하지 않는다. 식을 잘못 읽었다고 하면 다시 채점한다.
"""
import re

from assistant_interfaces.msg import Choice, ProblemCandidate

from .hint_flow import NOT_GRADED
from .question import find_said_page, is_long

SELECT_SOLVE = '몇 번 문제를 풀어 드릴까요? 식을 다시 읽으려면 다시 채점이라고 말해 주세요.'
REGRADE = 'grade'  # 번호 대신 다시 채점하기를 고른 선택지 ID


def to_candidate(result):
    """채점 결과 한 문항을 풀이에 넘길 문제로 바꿔 반환한다. 문제 글에는 채점 때 붙인 안내문이 그대로 있다."""
    return ProblemCandidate(candidate_id=result.candidate_id, problem_number=result.problem_number,
                            text=result.problem_text, read_state='READABLE')


class SolveFlow:
    """채점한 쪽에서 풀이할 문제 하나를 정하는 객체. 보관한 결과는 HintFlow의 것을 함께 쓴다."""

    def __init__(self, grading, names):
        """grading은 채점 순서를 맡은 GradeFlow, names는 {쪽: 학생에게 보일 이름}이다."""
        self.grading, self.names = grading, names

    def begin(self):
        """풀이 진입점. 채점한 적이 없으면 먼저 채점할지 묻고, 번호를 모르면 고르게 한다."""
        hints, state = self.grading.hints, self.grading.logic.state
        if not hints.ready():
            hints.ask_grade()
        elif not hints.said_pages():
            hints.ask_grade(NOT_GRADED.format(page=find_said_page(state.request_text)))
        elif self.find(state.problem_number):
            self.choose(state.problem_number)
        else:
            self.select()

    def find(self, number):
        """그 번호가 있는 쪽을 {쪽: (관측 ID, GradeResult)}로 반환한다. 최근에 채점한 쪽이 먼저다."""
        return {page: (observation_id, results[number]) for page, (observation_id, results) in
                reversed(self.grading.hints.said_pages().items()) if number in results}

    def select(self):
        """번호를 정할 수 없거나 확인에서 아니라고 하면 호출한다. 읽은 문제의 번호나 다시 채점을 고르게 한다."""
        logic = self.grading.logic
        numbers = {number: '' for _, results in self.grading.hints.said_pages().values()
                   for number, item in results.items() if item.problem_text.strip()}
        if not numbers:
            return logic.fail('PAGE_UNREADABLE', '읽은 문제가 없어요. 책을 바로 놓고 다시 채점해 주세요.')
        logic.ask('SELECT_PROBLEM', SELECT_SOLVE, [
            *(Choice(choice_id=number, label=f'{number}번') for number in numbers),
            Choice(choice_id=REGRADE, label='다시 채점')],
            lambda choice: self.regrade() if choice == REGRADE else self.choose(choice))

    def choose(self, number):
        """번호가 정해지면 호출한다. 두 쪽에 같은 번호가 있으면 요청문에서 쪽을 찾고, 없으면 묻는다."""
        found = self.find(number)
        said = [page for page in found if self.names[page] in self.grading.logic.state.request_text]
        if len(found) == 1 or len(said) == 1:
            return self.confirm(*found[said[0] if said else next(iter(found))])
        self.grading.logic.ask(
            'SELECT_PAGE', f'{number}번이 두 페이지에 있어요. 왼쪽 페이지인가요, 오른쪽 페이지인가요?',
            [Choice(choice_id=page, label=self.names[page]) for page in self.names if page in found],
            lambda page: self.confirm(*found[page]))

    def confirm(self, observation_id, result):
        """문제가 정해지면 호출한다. 번호와 식이 맞는지 묻고, 맞다고 할 때만 풀이를 요청한다.

        객관식과 문장 문제는 길어서 번호만 묻는다. 문제 글은 화면에 보인다.
        """
        logic, number = self.grading.logic, result.problem_number
        logic.state.observation_id, logic.state.page = observation_id, result.page
        logic.state.problem_number, logic.state.problem_text = number, result.problem_text
        if not result.problem_text.strip():
            return logic.fail('PAGE_UNREADABLE', f'{number}번은 문제를 읽지 못했어요. 책을 바로 놓고 다시 채점해 주세요.')
        logic.selected = observation_id, to_candidate(result)
        formula = re.sub(r' \([^()]*[가-힣][^()]*\)$', '', result.problem_text)  # 뒤에 붙은 안내문은 화면에만 보인다
        said = f'{result.page}쪽 {number}번' if result.page and result.page == find_said_page(logic.state.request_text) else f'{number}번'
        logic.ask('CONFIRM_PROBLEM', f'{said} 문제, 맞나요?' if is_long(formula) else f'{said}, {formula}, 맞나요?', [
            Choice(choice_id='confirm', label='맞아요'), Choice(choice_id='retry', label='아니에요')],
            lambda choice: logic.solve() if choice == 'confirm' else self.reject())

    def reject(self):
        """확인에서 아니라고 하면 호출한다. 고른 문제를 버리고 번호를 다시 묻는다."""
        self.clear()
        self.select()

    def regrade(self):
        """식을 다시 읽어야 하면 호출한다. 같은 작업에서 채점을 시작하고 풀이는 새로 요청받는다."""
        self.clear()
        self.grading.logic.start_intent('GRADE')

    def clear(self):
        """고른 문제를 작업 상태에서 지운다."""
        logic = self.grading.logic
        logic.selected = None
        for name in ('observation_id', 'page', 'problem_number', 'problem_text'):
            setattr(logic.state, name, '')
