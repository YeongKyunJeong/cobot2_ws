"""“다 풀었어요”를 받은 뒤 안내, 촬영, 채점의 순서를 정한다.

입력은 요청문과 단계 결과, 출력은 다음 단계 요청과 채점 결과다. ROS 통신과 장비를 직접 쓰지 않는다.
학생에게 들려줄 결과 문장은 AI가 만들며 여기서는 그대로 상태의 detail에 싣는다.
"""
from assistant_interfaces.msg import Choice

from .hint_flow import HintFlow
from .solve_flow import SolveFlow

PAGES = {'left': '왼쪽', 'right': '오른쪽'}
PAGE_QUESTION = '왼쪽 페이지인가요, 오른쪽 페이지인가요?'
STEP_ASIDE = '촬영할게요. 책에서 손을 떼고 물러나 주세요.'


class GradeFlow:
    """채점 작업의 순서. 안내를 끝까지 말한 뒤에만 로봇이 움직이는 촬영을 요청한다."""

    logic = None  # TaskLogic이 자기 자신을 넣는다

    def __init__(self, hazard, missing):
        """hazard는 로봇이 위험한 상태일 때, missing은 필요한 프로그램이 꺼져 있을 때 (코드, 설명)을 반환하는 함수다."""
        self.hazard, self.missing = hazard, missing
        self.hints, self.solves = HintFlow(self), SolveFlow(self, PAGES)

    def begin(self):
        """채점 진입점. 요청문에 어느 쪽인지 있으면 바로 시작하고 없으면 묻는다."""
        if not self.can_start():
            return
        found = [page for page, name in PAGES.items() if name in self.logic.state.request_text]
        if len(found) == 1:
            return self.warn(found[0])
        self.logic.ask('SELECT_PAGE', PAGE_QUESTION, [
            Choice(choice_id=page, label=name) for page, name in PAGES.items()], self.warn)

    def can_start(self):
        """촬영을 시작해도 되는지 반환한다. 안 되면 이유를 담아 작업을 끝낸다."""
        if hazard := self.hazard():
            self.logic.block(*hazard)
        elif missing := self.missing():
            self.logic.fail(*missing)
        else:
            return True
        return False

    def warn(self, page):
        """찍을 쪽이 정해지면 호출한다. 책에서 물러나 달라고 말한다. 말하지 못하면 여기서 실패로 끝난다."""
        self.logic.run('say', lambda _: self.photograph(page), STEP_ASIDE, ('EXECUTING', 'SPEAKING'))

    def photograph(self, page):
        """안내를 끝까지 말하면 호출한다. 로봇이 움직이는 동안 화면에 물러나라는 안내가 남도록 EXECUTING으로 둔다."""
        if self.can_start():
            self.logic.run('scan', self.grade, page, ('EXECUTING', 'VIEWING'))

    def grade(self, outcome):
        """촬영이 끝나면 호출한다. 사진 묶음의 채점을 요청한다."""
        self.logic.state.observation_id = outcome.data['observation_id']
        self.logic.run('grade', self.done, None, ('GRADING', 'GRADE'))

    def done(self, outcome):
        """채점이 끝나면 호출한다. 문항별 결과와 쪽 번호, 요약 문장을 상태에 싣고 마친다. 힌트는 요청받을 때까지 보관한다."""
        if outcome.code != 'OK':
            return self.logic.fail(outcome.code, outcome.detail)
        self.logic.state.page = outcome.data['results'][0].page if outcome.data['results'] else ''
        self.logic.state.grades = self.hints.keep(self.logic.state, outcome.data['results'])
        self.logic.change(phase='SUCCEEDED', code='OK', detail=outcome.detail)
