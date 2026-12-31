"""“N번 힌트 주세요”에 채점할 때 AI가 만들어 둔 힌트로 답하는 순서를 정한다.

입력은 채점 결과와 요청한 번호, 출력은 말하기 단계 요청과 그 문항의 결과다. ROS 통신과 장비를 직접 쓰지 않는다.
힌트는 요청받기 전에는 발행하지 않는다. 힌트를 위해 다시 촬영하거나 채점하지 않는다.
"""
from copy import deepcopy

from assistant_interfaces.msg import Choice

from .question import find_said_page

CONFIRM_GRADE = '먼저 채점할까요?'
NOT_GRADED = '{page}쪽은 아직 채점하지 않았어요. 먼저 채점할까요?'
SELECT_HINT = '몇 번 힌트를 드릴까요?'


class HintFlow:
    """채점한 쪽의 힌트를 보관하고 하나씩 알려 주는 객체. 학습 세션이 바뀌면 보관한 힌트를 쓰지 않는다."""

    def __init__(self, grading):
        """grading은 채점 순서를 맡은 GradeFlow다."""
        self.grading = grading
        self.pages = {}  # 쪽(left, right): (관측 ID, {번호: GradeResult}). 마지막이 가장 최근에 채점한 쪽이다
        self.session_id, self.told = '', set()  # 힌트를 받은 학습 세션과, 이미 알려 준 문항의 candidate_id

    def keep(self, state, results):
        """채점이 끝나면 호출한다. 결과를 보관하고, 발행할 수 있게 힌트를 비운 사본을 반환한다."""
        if self.session_id != state.session_id:
            self.pages, self.session_id, self.told = {}, state.session_id, set()
        page = state.observation_id.split('/')[0]
        self.pages.pop(page, None)
        self.pages[page] = state.observation_id, {item.problem_number: item for item in results}
        shown = deepcopy(list(results))
        for item in shown:
            item.hint = ''
        return shown

    def begin(self):
        """힌트 진입점. 채점한 적이 없으면 먼저 채점할지 묻고, 번호를 모르면 힌트가 있는 번호 가운데 고르게 한다."""
        logic = self.grading.logic
        if not self.ready():
            return self.ask_grade()
        if not (pages := self.said_pages()):
            return self.ask_grade(NOT_GRADED.format(page=find_said_page(logic.state.request_text)))
        recent = list(pages.values())[::-1]
        for observation_id, results in recent:  # 두 쪽에 같은 번호가 있으면 가장 최근에 채점한 쪽이다
            if logic.state.problem_number in results:
                return self.tell(observation_id, results[logic.state.problem_number])
        observation_id, results = recent[0]
        ready = [number for number, item in results.items() if item.hint]
        if not ready:
            return logic.fail('NO_HINT', '지금은 드릴 힌트가 없어요.')
        logic.ask('SELECT_PROBLEM', SELECT_HINT, [Choice(choice_id=number, label=f'{number}번') for number in ready],
                  lambda number: self.tell(observation_id, results[number]))

    def ready(self):
        """이번 학습 세션에서 채점한 결과가 있는지 반환한다."""
        return bool(self.pages) and self.session_id == self.grading.logic.state.session_id

    def said_pages(self):
        """보관한 쪽 가운데 요청문에 말한 쪽 번호("142쪽 5번")의 것만 반환한다. 풀이(SolveFlow)도 함께 쓴다.

        쪽 번호를 말하지 않았으면 모두다. 쪽 번호를 읽지 못한 쪽은 그 쪽일 수도 있으므로, 맞는 쪽이 없을 때 반환한다.
        """
        said = find_said_page(self.grading.logic.state.request_text)
        if not said:
            return self.pages
        numbers = {page: next((item.page for item in results.values()), '') for page, (_, results) in self.pages.items()}
        wanted = said if said in numbers.values() else ''
        return {page: kept for page, kept in self.pages.items() if numbers[page] == wanted}

    def ask_grade(self, question=CONFIRM_GRADE):
        """채점한 결과가 없을 때 호출한다. 먼저 채점할지 묻는다. 풀이(SolveFlow)도 함께 쓴다."""
        self.grading.logic.ask('CONFIRM_GRADE', question, [
            Choice(choice_id='confirm', label='네, 채점할게요'), Choice(choice_id='cancel', label='아니요')], self.on_confirm)

    def on_confirm(self, choice):
        """먼저 채점할지 답하면 호출한다. 채점하기로 하면 같은 작업에서 채점을 시작한다."""
        logic = self.grading.logic
        if choice == 'confirm':
            logic.state.problem_number = ''
            logic.start_intent('GRADE')
        else:
            logic.change(phase='CANCELED', detail='채점하지 않았습니다.')

    def tell(self, observation_id, result):
        """문항이 정해지면 호출한다. 힌트를 화면에 싣고 말한다. 전에 알려 준 힌트는 HINT_REPEATED로 구분한다."""
        logic, number = self.grading.logic, result.problem_number
        logic.state.observation_id, logic.state.problem_number = observation_id, number
        if not result.hint:
            return logic.fail('NO_HINT', f'{number}번은 이미 맞은 문제예요.' if result.grade_state == 'CORRECT'
                              else f'{number}번은 힌트를 준비하지 못했어요.')
        again = result.candidate_id in self.told
        logic.state.problem_text, logic.state.grades = result.problem_text, [result]
        logic.state.code = 'HINT_REPEATED' if again else 'OK'
        logic.run('say', lambda _: self.done(result), f'{number}번 힌트예요. {result.hint}', ('GRADING', 'SPEAKING'))

    def done(self, result):
        """힌트를 끝까지 말하면 호출한다. 작업을 마치고 알려 준 것으로 기억한다."""
        self.told.add(result.candidate_id)
        self.grading.logic.change(phase='SUCCEEDED', detail=f'{result.problem_number}번 힌트를 알려 주었습니다.')
