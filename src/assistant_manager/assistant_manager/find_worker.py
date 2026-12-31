"""예전에 채점한 문제를 HMI 백엔드에 묻는 실행기. DB에는 직접 접근하지 않는다.

입력은 (쪽수, 번호), 출력은 problem/find 서비스 호출과 찾은 문제 글이다. 콜백 안에서 기다리지 않는다.
백엔드가 꺼져 있거나 답이 늦어도 작업을 실패로 끝내지 않고 찾지 못한 것으로 알린다.
"""
from assistant_interfaces.srv import FindProblem

from .worker import Outcome


class FindWorker:
    """problem/find 서비스를 한 번 부르고 결과를 {'problem_text': 글}로 돌려주는 실행기. 못 찾으면 빈 글이다."""

    def __init__(self, node, name, limit_seconds, delay):
        """limit_seconds는 답을 기다리는 시간(초), delay는 그 시간 뒤 함수를 부르고 예약 취소 함수를 반환하는 함수다."""
        self.node, self.client = node, node.create_client(FindProblem, name)
        self.limit_seconds, self.delay = limit_seconds, delay
        self.calls = {}  # step_id: (응답 Future, 시간 제한 취소 함수, finish)

    def describe(self, kind):
        """상태에 표시할 설명을 반환한다."""
        return '전에 채점한 문제를 찾고 있습니다.'

    def start(self, step_id, kind, state, finish, request=None):
        """작업 규칙이 단계를 시작할 때 호출한다. request는 (쪽수, 번호)다."""
        if not self.client.service_is_ready():
            self.warn('서비스가 실행 중이 아닙니다.')
            return finish(step_id, Outcome(data={'problem_text': ''}))
        page, number = request
        future = self.client.call_async(FindProblem.Request(page=page, problem_number=number))
        self.calls[step_id] = future, self.delay(self.limit_seconds, lambda: self.late(step_id)), finish
        future.add_done_callback(lambda done: self.answer(step_id, done))

    def answer(self, step_id, future):
        """응답 콜백. 이미 끝낸 단계의 늦은 응답은 무시한다."""
        if step_id not in self.calls:
            return
        text = ''
        try:
            response = future.result()
        except Exception as error:  # 통신 계층의 모든 예외를 찾지 못한 것으로 본다
            self.warn(f'통신 오류: {error}')
        else:
            text = response.problem_text.strip() if response.found else ''
            if not text:
                self.warn(f'저장된 문제가 없습니다. code={response.code}')
        self.end(step_id, Outcome(data={'problem_text': text}))

    def late(self, step_id):
        """제한 시간이 지나면 호출한다. 응답을 더 기다리지 않는다."""
        if step_id in self.calls:
            self.warn(f'{self.limit_seconds}초 안에 답이 없습니다.')
            self.end(step_id, Outcome(data={'problem_text': ''}))

    def cancel(self, step_id):
        """취소 요청 때 호출한다. 찾기만 하는 요청이라 답을 기다리지 않고 바로 끝낸다."""
        if step_id in self.calls:
            self.end(step_id, Outcome('CANCELED'))

    def end(self, step_id, outcome):
        """단계를 끝낼 때 호출한다. 기다리던 응답과 시간 제한을 버리고 결과를 알린다."""
        future, stop, finish = self.calls.pop(step_id)
        stop()
        self.client.remove_pending_request(future)
        finish(step_id, outcome)

    def warn(self, reason):
        """찾지 못한 이유를 로그에 남긴다."""
        self.node.get_logger().warning(f'{self.client.srv_name}: {reason}')
