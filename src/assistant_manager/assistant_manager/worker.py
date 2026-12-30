"""하위 단계(해석·관측·풀이·판서·물품)를 맡는 실행기와 결과 형식을 정의한다.

작업 규칙(task_logic)은 실행기의 describe·start·cancel만 호출하고 결과를 finish(step_id, Outcome)로
받는다. 이 파일은 모의 실행기를 담으며 장비나 API를 쓰지 않는다. 실제 액션은
action_worker와 robot_worker에 있다.
"""
import uuid
from dataclasses import dataclass, field

from assistant_interfaces.msg import ProblemCandidate

MOCK_LABEL = '모의 실행'
# 모의 설정 항목과 자료형. 요청의 number·subject·class_ids·detail은 생략할 수 있다.
PROBLEM_FIELDS = {'number': str, 'text': str, 'explanation': str, 'answer': str,
                  'board_lines': list, 'check_state': str}
REQUEST_FIELDS = {'text': str, 'intent': str, 'number': str, 'subject': str, 'class_ids': list,
                  'detail': str}
OPTIONAL_FIELDS = ('number', 'subject', 'class_ids', 'detail')
CHECK_STATES = ('PASSED', 'FAILED', 'UNKNOWN')


def is_seconds(value):
    """설정값이 0 이상의 숫자(초)인지 반환한다."""
    return type(value) in (int, float) and value >= 0


def check_mock(step_seconds, page, problems, requests):
    """모의 모드로 시작할 때 호출한다. 잘못된 설정을 모두 모아 ValueError로 알린다.

    problems와 requests는 manager.yaml에 적힌 이름별 항목 dict다. 정상이면 반환값이 없다.
    """
    errors = []
    if not is_seconds(step_seconds):
        errors.append('step_seconds: 0 이상의 숫자(초)가 필요합니다.')
    if not isinstance(page, str):
        errors.append('page: 따옴표로 감싼 문자열이 필요합니다.')
    for section, rows, fields, optional in (
            ('problems', problems, PROBLEM_FIELDS, ()),
            ('requests', requests, REQUEST_FIELDS, OPTIONAL_FIELDS)):
        if not rows:
            errors.append(f'{section}: 항목이 하나 이상 필요합니다.')
        for name, row in rows.items():
            where = f'{section}.{name}'
            errors += [f'{where}.{key}: 항목이 없습니다.'
                       for key in fields if key not in row and key not in optional]
            errors += [f'{where}.{key}: 알 수 없는 항목입니다.' for key in row if key not in fields]
            errors += [f'{where}.{key}: ' + ('문자열 목록이' if kind is list else '문자열이')
                       + ' 필요합니다.' for key, kind in fields.items()
                       if key in row and not isinstance(row[key], kind)
                       or kind is list and isinstance(row.get(key), list)
                       and not all(isinstance(line, str) for line in row[key])]
            state = row.get('check_state')
            if isinstance(state, str) and state not in CHECK_STATES:
                errors.append(f'{where}.check_state: {", ".join(CHECK_STATES)} 중 하나여야 합니다.')
    if errors:
        raise ValueError('manager.yaml의 mock 설정 오류\n' + '\n'.join('- ' + e for e in errors))


@dataclass
class Outcome:
    """하위 단계 하나의 결과. status는 ROS 액션 종료 상태(SUCCEEDED·CANCELED·ABORTED)와 같다.

    stopped는 하위 동작이 완전히 멈춘 것을 확인했는지다. 확인하지 못하면 작업을 BLOCKED로 둔다.
    data는 단계별 결과로 키는 해당 액션의 결과 필드 이름을 따른다.
    """

    status: str = 'SUCCEEDED'
    code: str = 'OK'
    detail: str = ''
    stopped: bool = True
    data: dict = field(default_factory=dict)


class UnavailableWorker:
    """외부 기능이 연결되지 않았을 때 쓰는 실행기. 모든 단계를 NOT_IMPLEMENTED로 끝낸다."""

    def __init__(self, detail='아직 연결되지 않은 기능입니다. '
                 '모의 시험은 mock:=true로, AI 연동은 hybrid:=true로 실행하세요.'):
        """detail은 작업 상태에 남길 사유다."""
        self.detail = detail

    def describe(self, kind):
        """상태에 표시할 설명이 없으므로 빈 문자열을 반환한다."""
        return ''

    def start(self, step_id, kind, state, finish, request=None):
        """작업 규칙이 단계를 시작할 때 호출한다. 바로 실패 결과를 돌려준다."""
        finish(step_id, Outcome('ABORTED', 'NOT_IMPLEMENTED', self.detail))

    def cancel(self, step_id):
        """진행 중인 단계가 남지 않으므로 할 일이 없다."""


class SplitWorker:
    """단계마다 정해진 실행기로 넘기는 실행기. 일부 단계만 실제 액션으로 바꿀 때 쓴다."""

    def __init__(self, workers):
        """workers는 {단계 이름: 실행기}다."""
        self.workers = workers

    def describe(self, kind):
        """단계를 맡은 실행기의 설명을 반환한다. 작업이 없을 때는 빈 문자열이다."""
        return self.workers[kind].describe(kind) if kind else ''

    def start(self, step_id, kind, state, finish, request=None):
        """작업 규칙이 단계를 시작할 때 호출한다. 맡은 실행기에 넘긴다."""
        self.workers[kind].start(step_id, kind, state, finish, request)

    def cancel(self, step_id):
        """취소 요청 때 호출한다. 해당 단계를 모르는 실행기는 무시하므로 모두에 알린다."""
        for worker in {id(worker): worker for worker in self.workers.values()}.values():
            worker.cancel(step_id)


class MockWorker:
    """설정에 적힌 결과를 일정 시간 뒤에 돌려주는 모의 실행기."""

    def __init__(self, page, problems, requests, delay):
        """problems와 requests는 manager.yaml의 mock 항목을 담은 dict 목록이다.

        delay(함수)는 설정된 시간 뒤 함수를 한 번 부르고, 예약을 취소하는 함수를 반환한다.
        """
        self.page, self.problems, self.requests, self.delay = page, problems, requests, delay
        self.running = {}  # step_id: (예약 취소 함수, finish)

    def describe(self, kind):
        """화면에서 모의 실행임을 구분할 표시를 반환한다."""
        return MOCK_LABEL

    def start(self, step_id, kind, state, finish, request=None):
        """작업 규칙이 단계를 시작할 때 호출한다. 결과를 만들어 두고 나중에 finish로 돌려준다."""
        self.schedule(step_id, getattr(self, kind)(state), finish)

    def cancel(self, step_id):
        """취소 요청 때 호출한다. 예약한 결과를 버리고 멈춤 확인을 나중에 돌려준다."""
        if step_id in self.running:
            stop, finish = self.running.pop(step_id)
            stop()
            self.schedule(step_id, Outcome('CANCELED', detail=MOCK_LABEL), finish)

    def schedule(self, step_id, outcome, finish):
        """결과 하나를 설정된 시간 뒤에 전달하도록 예약한다."""
        def deliver():
            """예약 시각에 호출한다. 목록에서 지우고 결과를 전달한다."""
            del self.running[step_id]
            finish(step_id, outcome)
        self.running[step_id] = self.delay(deliver), finish

    def interpret(self, state):
        """요청문이 설정과 같으면 실제 AI와 같은 형식의 해석 결과를 반환한다."""
        for item in self.requests:
            if item['text'] == state.request_text:
                return Outcome(detail=item.get('detail', ''), data={
                    'intent': item['intent'], 'subject': item.get('subject', ''),
                    'problem_number': item.get('number', ''),
                    'class_ids': item.get('class_ids', [])})
        return Outcome('ABORTED', 'NOT_IMPLEMENTED',
                       f'{MOCK_LABEL} · 모의 결과가 준비되지 않은 요청입니다.')

    def observe(self, state):
        """설정된 문항 전체를 새 관측 ID로 읽은 결과를 반환한다."""
        return Outcome(data={
            'observation_id': str(uuid.uuid4()), 'page': self.page,
            'problems': [ProblemCandidate(candidate_id=str(uuid.uuid4()), read_state='READABLE',
                                          problem_number=item['number'], text=item['text'])
                         for item in self.problems]})

    def solve(self, state):
        """확인받은 문항의 설정된 풀이를 반환한다. 검산 실패도 설정대로 재현한다."""
        item = next(item for item in self.problems if item['text'] == state.problem_text)
        failed = item['check_state'] != 'PASSED'
        return Outcome(
            code='CHECK_FAILED' if failed else 'OK',
            detail=f'{MOCK_LABEL} · 풀이 검산에 실패했습니다.' if failed else '',
            data={key: item[key] for key in (
                'explanation', 'answer', 'board_lines', 'check_state')})

    def write(self, state):
        """판서하지 않고 미리보기를 마친 것으로 보는 결과를 반환한다."""
        return Outcome(code='PREVIEW_ONLY',
                       detail=f'{MOCK_LABEL} · 모의 판서이며 SVG는 생성되지 않았습니다.')
