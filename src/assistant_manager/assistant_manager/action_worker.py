"""액션 목표 하나를 비동기로 보내고 추적한다. AI 노드의 해석·풀이·채점·음성 실행기를 담는다.

출력: ai/interpret·ai/solve·ai/grade·ai/speak 목표와 취소 요청. 콜백 안에서 기다리지 않고 tick으로 시간을 확인한다.
AI 계산은 움직이는 장비가 없으므로 서버가 사라져도 정지 미확인(BLOCKED)으로 다루지 않는다.
로봇 동작의 정지·파지 판정은 robot_worker가 맡는다.
"""
import uuid

from action_msgs.msg import GoalStatus
from assistant_interfaces.action import GradePage, InterpretRequest, SolveProblem, Speak
from rclpy.action import ActionClient

from .question import GRADE_NOTICE, WIPE_NOTICE, announcement
from .worker import Outcome

STATUS = {GoalStatus.STATUS_SUCCEEDED: 'SUCCEEDED', GoalStatus.STATUS_CANCELED: 'CANCELED'}


class ActionPort:
    """액션 하나의 클라이언트와 서버 대기 시간을 묶은 객체. 목표마다 ActionCall을 만든다."""

    def __init__(self, node, kind, name, wait_seconds, lost_seconds):
        """name은 네임스페이스 기준 상대 이름, 두 시간은 manager.yaml의 값(초)이다."""
        self.node, self.name = node, node.resolve_topic_name(name)
        self.client = ActionClient(node, kind, name)
        self.wait_seconds, self.lost_seconds = wait_seconds, lost_seconds

    def now(self):
        """대기 시간을 재는 현재 시각(초)을 반환한다."""
        return self.node.get_clock().now().nanoseconds / 1e9

    def servers(self):
        """지금 보이는 서버의 고유 ID 집합을 반환한다. 서버가 재시작하면 ID가 바뀐다."""
        return {tuple(info.endpoint_gid) for info in
                self.node.get_publishers_info_by_topic(self.name + '/_action/status')}


class ActionCall:
    """목표 하나를 보내기 전부터 끝날 때까지 추적하고 결과를 done(Outcome)으로 한 번만 알리는 객체."""

    def __init__(self, port, goal, done, on_feedback=None):
        """서버가 있으면 바로 목표를 보내고, 없으면 tick에서 다시 확인한다.

        on_feedback은 진행 피드백을 받을 함수이며 생략할 수 있다.
        """
        self.port, self.goal, self.done, self.on_feedback = port, goal, done, on_feedback
        self.deadline = port.now() + port.wait_seconds  # 서버를 기다리는 마감 시각
        self.servers = None  # 목표를 보낸 서버의 ID. None이면 아직 보내지 않았다
        self.lost_since = None  # 그 서버가 안 보이기 시작한 시각
        self.handle = None
        self.canceling = self.ended = False
        self.tick()

    def tick(self):
        """시작할 때와 주기적으로 호출한다. 서버가 나타나면 목표를 보내고, 사라졌으면 실패로 끝낸다."""
        now = self.port.now()
        if self.ended:
            return
        if self.servers is None:
            if self.port.client.server_is_ready():
                self.send()
            elif now >= self.deadline:
                self.end('SERVER_UNAVAILABLE', f'{self.port.name} 서버가 실행 중이 아닙니다.')
        elif self.servers & self.port.servers():
            self.lost_since = None
        elif self.lost_since is None:
            self.lost_since = now
        elif now - self.lost_since >= self.port.lost_seconds:
            self.end('SERVER_LOST', f'{self.port.name} 서버가 처리 도중 종료됐습니다.')

    def send(self):
        """서버를 찾았을 때 호출한다. 목표를 한 번 보내고 수락 응답을 기다린다."""
        self.servers = self.port.servers()
        self.follow(lambda: self.port.client.send_goal_async(
            self.goal, feedback_callback=self.on_progress), self.on_response)

    def on_progress(self, message):
        """피드백 콜백. 끝나지 않은 목표의 진행 상황만 전달한다."""
        if self.on_feedback and not self.ended:
            self.on_feedback(message.feedback)

    def on_error(self, error):
        """통신 예외가 났을 때 호출한다. 목표를 실패로 끝낸다."""
        self.end('ACTION_FAILED', f'{self.port.name} 통신 오류: {error}')

    def follow(self, request, on_result, on_error=None):
        """요청을 보내고 응답이 오면 on_result를, 통신 예외가 나면 on_error를 부른다."""
        on_error = on_error or self.on_error

        def finish(future):
            """응답 콜백. 이미 끝난 목표의 늦은 응답은 무시한다."""
            if self.ended:
                return
            try:
                result = future.result()
            except Exception as error:  # 통신 계층의 모든 예외를 실패 사유로 남긴다
                on_error(error)
            else:
                on_result(result)
        try:
            request().add_done_callback(finish)
        except Exception as error:
            on_error(error)

    def on_response(self, handle):
        """목표 수락 응답을 받는다. 수락 전에 취소됐다면 이때 취소를 요청한다."""
        if not handle.accepted:
            return self.end('GOAL_REJECTED', f'{self.port.name} 서버가 요청을 거절했습니다.')
        self.handle = handle
        self.follow(handle.get_result_async, self.on_result)
        if self.canceling:
            self.request_cancel()

    def on_result(self, response):
        """최종 결과를 받는다. 서버가 보낸 코드와 설명을 보존한다. 관측 결과는 scene 안에 있다."""
        status, result = STATUS.get(response.status, 'ABORTED'), response.result
        body = getattr(result, 'scene', result)
        code, detail = body.code, body.detail
        if not code or (status != 'SUCCEEDED' and code == 'OK'):
            code = 'ACTION_FAILED'
        if code != 'OK':
            detail = detail or f'{self.port.name} 처리가 정상적으로 끝나지 않았습니다.'
        self.end(code, detail, status, {
            name: getattr(result, name) for name in result.get_fields_and_field_types()})

    def cancel(self):
        """취소를 요청한다. 보내기 전이면 바로 끝내고, 보낸 뒤에는 최종 결과를 기다린다."""
        if self.canceling or self.ended:
            return
        self.canceling = True
        if self.servers is None:
            self.end('OK', '', 'CANCELED')
        elif self.handle:
            self.request_cancel()

    def request_cancel(self):
        """수락된 목표의 취소를 서버에 요청한다. 실패해도 최종 결과를 계속 기다린다."""
        def warn(reason):
            """취소가 접수되지 않은 사유를 로그에 남긴다."""
            self.port.node.get_logger().warning(
                f'{self.port.name} 취소가 접수되지 않아 처리가 끝나기를 기다립니다. {reason}')
        self.follow(self.handle.cancel_goal_async,
                    lambda reply: None if reply.goals_canceling else warn('서버가 거절했습니다.'),
                    warn)

    def end(self, code, detail, status='ABORTED', data=None):
        """목표가 끝났을 때 한 번 호출한다. 실패 사유를 로그에 남기고 결과를 알린다."""
        self.ended = True
        if code != 'OK' and status != 'CANCELED':
            self.port.node.get_logger().warning(f'{self.port.name} {code} {detail}')
        self.done(Outcome(status, code, detail, data=data or {}))


class ActionWorker:
    """해석, 풀이, 안내 말하기, 채점 단계를 AI 노드의 액션으로 처리하는 실행기."""

    def __init__(self, interpret, solve, say=None, grade=None):
        """각 액션의 ActionPort를 받는다. 쓰지 않는 단계는 None으로 둔다."""
        self.interpret, self.solve, self.say, self.grade = interpret, solve, say, grade
        self.calls = {}  # step_id: 진행 중인 ActionCall

    def describe(self, kind):
        """단계를 시작할 때 상태에 표시할 설명을 반환한다."""
        return 'AI 노드에 요청했습니다.'

    def start(self, step_id, kind, state, finish, request=None):
        """작업 규칙이 단계를 시작할 때 호출한다. request는 풀이할 문항 원본이나 말할 문장이다."""
        ids = {'task_id': state.task_id, 'step_id': step_id}
        if kind == 'interpret':
            port, goal = self.interpret, InterpretRequest.Goal(**ids, text=state.request_text)
        elif kind == 'solve':
            port, goal = self.solve, SolveProblem.Goal(
                **ids, observation_id=state.observation_id, problem=request)
        elif kind == 'say':
            port, goal = self.say, Speak.Goal(**ids, text=request)
        elif kind == 'grade':
            port, goal = self.grade, GradePage.Goal(
                **ids, session_id=state.session_id, observation_id=state.observation_id)
        else:
            raise ValueError(f'AI 실행기가 모르는 단계입니다: {kind}')

        def done(outcome):
            """목표가 끝나면 목록에서 지우고 작업 규칙에 알린다."""
            self.calls.pop(step_id, None)
            if kind == 'say' and outcome.status == 'SUCCEEDED' and not outcome.data['completed']:
                outcome = Outcome('ABORTED', 'SPEAK_FAILED', '안내를 끝까지 말하지 못했습니다.')
            finish(step_id, outcome)
        call = ActionCall(port, goal, done)
        if not call.ended:
            self.calls[step_id] = call

    def cancel(self, step_id):
        """취소 요청 때 호출한다. 해당 단계의 목표를 취소한다."""
        if step_id in self.calls:
            self.calls[step_id].cancel()

    def tick(self):
        """주기적으로 호출한다. 진행 중인 목표의 서버 상태를 확인한다."""
        for call in list(self.calls.values()):
            call.tick()


class Speaker:
    """새 질문, 실패 사유, 채점 결과를 한 번씩 음성으로 읽게 하는 객체. 재생 결과는 작업 상태를 바꾸지 않는다."""

    def __init__(self, port, announce=False, notice_seconds=30.0):
        """port는 ai/speak의 ActionPort다. announce면 물품 작업의 실패와 보류, 채점의 진행과 결과도 읽는다.

        채점이 끝나지 않으면 notice_seconds마다 채점 중이라고 다시 말한다.
        """
        self.port, self.announce, self.notice_seconds = port, announce, notice_seconds
        self.spoken = ''  # 마지막으로 처리한 질문 ID나 (작업 ID, phase)
        self.spoken_at = port.now()  # 마지막으로 말하게 한 시각
        self.calls = []  # 재생 중이거나 중단을 기다리는 목표. 마지막이 최신이다

    def follow(self, state):
        """상태를 발행할 때마다 호출한다. 읽을 말이 바뀌면 이전 재생을 중단하고 새로 읽게 한다.

        판서가 정상으로 끝나면 읽던 해설은 끊지 않는다. 다음 작업이 시작되면 끊는다.
        """
        if state.intent == 'SOLVE' and state.phase in ('SUCCEEDED', 'PREVIEWED'):
            return
        sentence = announcement(state) if self.announce else ''
        current = state.prompt_id or sentence and (state.task_id, state.phase)
        now = self.port.now()
        if current == self.spoken:
            if not sentence or state.phase != 'GRADING' or now - self.spoken_at < self.notice_seconds:
                return
            sentence = GRADE_NOTICE
        self.spoken, self.spoken_at = current, now
        for call in self.calls:
            call.cancel()
        if current:
            self.say(state, state.question or sentence)

    def explain(self, state):
        """로봇이 답을 쓰기 시작하면 호출한다. 시작 안내를 뺀 해설을, 말하던 안내가 끝난 뒤에 읽게 한다."""
        if self.announce and (rest := state.explanation.partition('\n')[2]):
            self.say(state, rest)

    def warn_wipe(self, state):
        """로봇이 보드에 남은 글씨를 지우기 시작하면 호출한다. 말하던 안내가 끝난 뒤에 알린다."""
        if self.announce:
            self.say(state, WIPE_NOTICE)

    def say(self, state, text):
        """문장 하나를 읽도록 요청한다. 앞서 요청한 문장이 있으면 그 뒤에 읽는다."""
        self.calls.append(ActionCall(self.port, Speak.Goal(
            task_id=state.task_id, step_id=str(uuid.uuid4()), text=text), self.done))

    def done(self, outcome):
        """재생이 끝나면 호출한다. 끝까지 재생하지 못한 성공 응답은 로그에 남긴다."""
        if (outcome.status, outcome.code) == ('SUCCEEDED', 'OK') and not outcome.data['completed']:
            self.port.node.get_logger().warning(f'{self.port.name} 재생을 마치지 못했습니다.')

    def tick(self):
        """주기적으로 호출한다. 끝난 목표를 지우고 나머지의 서버 상태를 확인한다."""
        for call in self.calls:
            call.tick()
        self.calls = [call for call in self.calls if not call.ended]
