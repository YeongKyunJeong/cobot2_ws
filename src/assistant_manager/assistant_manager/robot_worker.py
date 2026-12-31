"""물품 관측(Observe)과 로봇 동작(ExecuteMotion)을 요청하고 로봇이 안전하게 끝났는지 판정한다.

입력: 두 액션의 결과, 로봇 상태 토픽. 출력: 액션 목표와 취소 요청. 드라이버에 직접 명령하지 않는다.
로봇의 정지나 파지 상태를 확인하지 못하면 stopped=False로 알려 작업을 BLOCKED로 두게 한다.
"""
from dataclasses import replace

from assistant_interfaces.action import ExecuteMotion, Observe
from assistant_interfaces.msg import RobotState
from builtin_interfaces.msg import Time
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy

from .action_worker import ActionCall
from .items import to_nanoseconds
from .worker import Outcome

STATE_QOS = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                       durability=DurabilityPolicy.TRANSIENT_LOCAL)
SAFETY_STOPS = ('PROTECTIVE_STOP', 'EMERGENCY_STOP')
UNSAFE_CODES = ('GRIP_UNCERTAIN', 'SAFETY_STOP', 'DRIVER_LOST')  # 받으면 현장 확인이 필요한 코드
ITEM_MOTIONS = ('FETCH_ITEM', 'RETURN_ITEM')  # 로봇이 찾기부터 물러나기까지 맡는 동작
WHOLE_MOTIONS = (*ITEM_MOTIONS, 'WRITE')  # 집기부터 물러나기까지 한 목표로 끝내는 동작. 판서는 마카를 집어 쓰고 돌려놓는다
CARRY_MOTIONS = ('TRANSFER', *WHOLE_MOTIONS)  # 물체를 드는 동작
RECOVER = 'RECOVER'  # 보류한 뒤 그리퍼를 열고 홈으로 가는 동작. 물체를 든 상태에서도 받는다
ANSWER_STAGE = 'WRITING_ANSWER'  # 판서의 마지막 줄(답)을 쓰기 시작했다는 피드백 단계
WIPE_STAGE = 'WIPING'  # 보드에 남은 글씨를 지우기 시작했다는 피드백 단계. 화면에는 WRITE로 보인다
HELD_STAGES = ('MOVING', 'WRITING', ANSWER_STAGE, 'PLACING')  # WHOLE_MOTIONS에서 물체를 든 뒤에만 오는 피드백 단계
# 판서 중 화면에 보일 stage. 여기 없는 피드백 단계는 WRITE로 둔다
WRITE_STAGES = {'WRITING': 'WRITING', ANSWER_STAGE: 'WRITING', 'RETREATING': 'RETREATING'}
EMPTY_GRIPS = ('OPEN', 'CLOSED')  # 물체를 들고 있지 않다고 볼 수 있는 그리퍼 상태


def is_done(operation, outcome):
    """동작이 정상으로 끝났는지 반환한다. 판서는 쓰지 않고 순서만 확인한 PREVIEW_ONLY도 정상 종료다."""
    codes = ('OK', 'PREVIEW_ONLY') if operation == 'WRITE' else ('OK',)
    return outcome.status == 'SUCCEEDED' and outcome.code in codes


def judge_motion(operation, outcome, grasped):
    """로봇 액션의 결과를 판정해 Outcome을 반환한다. 안전을 확인하지 못하면 stopped가 False다.

    outcome.data는 ExecuteMotion 결과 필드, grasped는 이 목표에서 물체를 든 것이 확인됐는지다.
    """
    data, code = outcome.data, outcome.code
    done = is_done(operation, outcome)
    need_open = operation == RECOVER or operation in CARRY_MOTIONS and (done or grasped)
    grips = ('OPEN',) if need_open else EMPTY_GRIPS
    if code in UNSAFE_CODES:
        return replace(outcome, status='ABORTED', stopped=False)
    if not data['motion_stopped']:
        problem = 'STOP_UNCONFIRMED', '로봇이 멈췄는지 확인하지 못했습니다.'
    elif data['held_object_id'] or data['gripper_state'] not in grips:
        problem = 'GRIP_UNCERTAIN', '물체를 내려놓았는지 확인하지 못했습니다.'
    else:
        return outcome if done or outcome.status == 'CANCELED' else replace(
            outcome, status='ABORTED')
    return Outcome('ABORTED', problem[0], problem[1] if done else
                   f'{problem[1]} ({code} {outcome.detail})', stopped=False, data=data)


class RobotMonitor:
    """로봇 상태 토픽의 최신 값과 연결 여부를 알려 주는 객체. 액션 결과를 대신하지 않는다."""

    received_at = None  # 마지막 상태를 받은 시각(ns). 다른 PC의 시계와 섞지 않으려고 따로 잰다

    def __init__(self, node, topic, lost_seconds):
        """topic을 구독한다. lost_seconds는 발행자가 안 보이거나 새 상태가 안 올 때의 유예 시간(초)이다."""
        self.node, self.lost_seconds = node, lost_seconds
        self.topic = node.resolve_topic_name(topic)
        self.latest = None
        self.lost_since = None  # 발행자가 안 보이기 시작한 시각(ns)
        self.sent_at = 0  # 마지막 로봇 목표를 보낸 시각(ns). 이보다 이른 상태는 쓰지 않는다
        self.listeners = []  # 새 상태를 받을 때 부를 함수
        node.create_subscription(RobotState, topic, self.on_state, STATE_QOS)

    def on_state(self, message):
        """로봇 상태 콜백. 최신 값을 바꾸고 기다리는 쪽에 알린다."""
        self.latest, self.received_at = message, self.now()
        for listener in self.listeners:
            listener()

    def now(self):
        """현재 ROS 시각(ns)을 반환한다."""
        return self.node.get_clock().now().nanoseconds

    def tick(self):
        """주기적으로 호출한다. 상태 발행자가 보이는지 확인한다."""
        if self.node.count_publishers(self.topic):
            self.lost_since = None
        elif self.lost_since is None:
            self.lost_since = self.now()

    def newer(self, since):
        """since(ns) 이후에 발행된 최신 상태를 반환한다. 없으면 None이다."""
        fresh = self.latest and to_nanoseconds(self.latest.stamp) >= max(since, self.sent_at)
        return self.latest if fresh else None

    def lost_reason(self):
        """발행자나 새 상태가 유예 시간 넘게 없으면 (코드, 설명)을, 아니면 None을 반환한다."""
        since = [time for time in (self.lost_since, self.received_at) if time is not None]
        if not since or self.now() - min(since) < self.lost_seconds * 1e9:
            return None
        return 'ROBOT_LOST', '로봇 상태를 받지 못합니다. 현장을 확인해 주세요.'

    def stop_reason(self):
        """비상·보호 정지 상태면 (코드, 설명)을, 아니면 None을 반환한다."""
        if self.latest and self.latest.safety_state in SAFETY_STOPS:
            return 'SAFETY_STOP', f'로봇이 {self.latest.safety_state} 상태입니다.'
        return None

    def hazard(self):
        """작업을 끝내면 안 되는 상태면 (코드, 설명)을, 아니면 None을 반환한다."""
        if self.latest and self.latest.held_object_id:
            return self.stop_reason() or (
                'GRIP_UNCERTAIN', f'로봇이 {self.latest.held_object_id}을(를) 들고 있습니다.')
        return self.stop_reason()

    def disagreement(self, goal, gripper_state, succeeded, moved):
        """최신 상태가 goal의 결과와 다르면 (코드, 설명)을, 같으면 None을 반환한다.

        성공이면 다음 동작을 받을 수 있는 READY여야 한다. 실패는 움직인 뒤(moved) 끊긴 것만 더 본다.
        """
        state, reason = self.newer(0), ''
        if (state and (state.task_id, state.step_id) == (goal.task_id, goal.step_id)
                and state.gripper_state == gripper_state
                and state.state not in ('MOVING', 'HOLDING', 'WRITING')):
            if succeeded:
                reason = self.not_ready(True)
                if state.state == 'READY' and not reason:
                    return None
            elif state.driver_connected or not moved:
                return None
        return 'STOP_UNCONFIRMED', ' '.join(filter(None, (
            '동작 결과와 로봇 상태가 맞지 않습니다. 현장을 확인해 주세요.', reason)))

    def is_inhibited(self, since):
        """since(ns) 이후의 상태에서 재시작이 차단됐는지 반환한다."""
        state = self.newer(since)
        return bool(state and state.motion_inhibited)

    def not_ready(self, gripper, since=0):
        """새 동작을 보낼 수 없는 이유를 반환한다. 보낼 수 있으면 빈 문자열이다.

        gripper가 True면 그리퍼 연결도 확인한다. since(ns)보다 먼저 발행된 상태는 인정하지 않는다.
        """
        state = self.newer(since)
        if not state or self.lost_since is not None or self.lost_reason():
            return '로봇의 새 상태를 받지 못했습니다.'
        checks = ((state.driver_connected, '로봇 연결이 끊겼습니다.'),
                  (state.gripper_connected or not gripper, '그리퍼 연결이 끊겼습니다.'),
                  (state.safety_state == 'NORMAL', f'안전 상태가 {state.safety_state}입니다.'),
                  (not state.motion_inhibited, '재시작이 차단돼 있습니다.'),
                  (not state.held_object_id, '이미 물체를 들고 있습니다.'),
                  (state.can_execute, '새 동작을 받을 수 없는 상태입니다.'))
        reason = next((reason for passed, reason in checks if not passed), '')
        return f'{reason} {state.detail}'.strip() if reason else ''

    def not_recoverable(self):
        """복구를 시작할 수 없는 이유를 반환한다. 시작할 수 있으면 빈 문자열이다.

        조건은 관리자 화면에 보이는 것(기획 04-2)과 같다. 물체를 들고 있는지는 이유로 삼지 않는다.
        """
        state = self.newer(0)
        if not state or self.lost_since is not None or self.lost_reason():
            return '로봇의 새 상태를 받지 못했습니다.'
        checks = ((state.driver_connected, '로봇 연결이 끊겼습니다.'),
                  (state.gripper_connected, '그리퍼 연결이 끊겼습니다.'),
                  (state.safety_state == 'NORMAL', f'안전 상태가 {state.safety_state}입니다.'),
                  (not state.motion_inhibited, '재시작이 차단돼 있습니다.'),
                  (state.state not in ('MOVING', 'WRITING'), '이전 동작이 끝나지 않았습니다.'))
        return next((reason for passed, reason in checks if not passed), '')


class MotionCall:
    """로봇 동작 하나를 준비 확인부터 정지 확인까지 추적하고 결과를 done(Outcome)으로 알리는 객체."""

    def __init__(self, port, robot, goal, done, on_feedback):
        """로봇이 준비됐으면 바로 목표를 보내고, 아니면 server_wait_seconds까지 기다린다."""
        self.port, self.robot, self.goal = port, robot, goal
        self.done, self.on_feedback = done, on_feedback
        self.deadline = port.now() + port.wait_seconds
        self.call = None  # 보낸 목표. None이면 아직 보내지 않았다
        self.result = None  # 로봇 상태와 대조 중인 최종 결과
        self.grasped = self.moved = self.ended = False  # moved는 동작 단계를 하나라도 받았는지다

    def tick(self):
        """시작할 때, 주기적으로, 새 로봇 상태를 받을 때 호출한다. 다음에 할 일을 정한다."""
        if self.ended:
            return
        stopped = self.robot.stop_reason() or self.call and self.robot.lost_reason()
        if stopped:
            self.end(Outcome('ABORTED', *stopped, stopped=False))
        elif self.result:
            self.settle()
        elif self.call:
            self.watch()
            self.call.tick()
        else:
            self.send()

    def send(self):
        """로봇과 서버가 준비됐으면 목표를 한 번 보낸다. 기다려도 안 되면 실패로 끝낸다."""
        reason = (self.robot.not_recoverable() if self.goal.operation == RECOVER
                  else self.robot.not_ready(self.goal.operation in CARRY_MOTIONS))
        online = self.port.client.server_is_ready()
        if online and not reason:
            self.robot.sent_at = self.robot.now()
            self.call = ActionCall(self.port, self.goal, self.on_result, self.on_stage)
        elif self.port.now() >= self.deadline:
            self.end(Outcome('ABORTED', 'ROBOT_NOT_READY', reason) if online else Outcome(
                'ABORTED', 'SERVER_UNAVAILABLE', f'{self.port.name} 서버가 실행 중이 아닙니다.'))

    def on_stage(self, feedback):
        """피드백을 받으면 호출한다. 물체를 든 뒤의 단계면 기억하고 진행 상황을 알린다."""
        self.moved = True
        if self.goal.operation in WHOLE_MOTIONS and feedback.stage in HELD_STAGES:
            self.grasped = True
        self.on_feedback(feedback)

    def watch(self):
        """이 목표에서 물체를 든 상태가 보고됐으면 기억한다."""
        state = self.robot.newer(0)
        if state and state.step_id == self.goal.step_id and (
                state.held_object_id or state.gripper_state == 'HOLDING'):
            self.grasped = True

    def on_result(self, outcome):
        """액션이 끝나면 호출한다. 결과를 모르면 BLOCKED로, 알면 로봇 상태와 대조한다."""
        if not outcome.data and outcome.code in ('GOAL_REJECTED', 'SERVER_UNAVAILABLE'):
            return self.end(outcome)
        if not outcome.data:
            return self.end(outcome if outcome.status == 'CANCELED' else Outcome(
                'ABORTED', 'ROBOT_LOST', f'동작 결과를 알 수 없습니다. {outcome.detail}',
                stopped=False))
        self.watch()
        self.result = judge_motion(self.goal.operation, outcome, self.grasped)
        self.deadline = self.port.now() + self.port.lost_seconds
        self.settle()

    def settle(self):
        """결과와 로봇 상태가 어긋나지 않으면 끝낸다. 계속 어긋나면 BLOCKED로 끝낸다."""
        hazard = self.robot.hazard()
        if self.goal.operation in (*WHOLE_MOTIONS, RECOVER) and self.result.stopped:
            hazard = hazard or self.robot.disagreement(
                self.goal, self.result.data['gripper_state'],
                self.result.status == 'SUCCEEDED', self.moved)
        if not hazard or not self.result.stopped:
            self.end(self.result)
        elif self.port.now() >= self.deadline:
            self.end(Outcome('ABORTED', *hazard, stopped=False))

    def cancel(self):
        """취소를 요청한다. 보내기 전이면 바로 끝내고, 보낸 뒤에는 최종 결과를 기다린다."""
        if self.call:
            self.call.cancel()
        elif not self.ended:
            self.end(Outcome('CANCELED'))

    def end(self, outcome):
        """한 번만 결과를 알린다. 이후 도착하는 결과는 무시한다."""
        if self.ended:
            return
        self.ended = True
        if self.call:
            self.call.ended = True
        self.done(replace(outcome, data={**outcome.data, 'grasped': self.grasped}))


class ItemWorker:
    """물품 관측(look)과 로봇 동작(move, write, recover) 단계를 액션으로 처리하는 실행기."""

    def __init__(self, observe, execute, robot, label, on_progress):
        """observe와 execute는 ActionPort, label은 상태 설명, on_progress는 진행 알림이다.

        로봇이 스스로 찾는 구성에서는 observe가 None이다.
        """
        self.observe, self.execute, self.robot = observe, execute, robot
        self.label, self.on_progress = label, on_progress
        self.calls = {}  # step_id: 진행 중인 요청
        robot.listeners.append(self.tick_calls)

    def describe(self, kind):
        """단계를 시작할 때 상태에 표시할 설명을 반환한다."""
        return self.label

    def start(self, step_id, kind, state, finish, request=None):
        """작업 규칙이 단계를 시작할 때 호출한다. request는 작업 규칙이 정한 목표 필드다."""
        ids = {'task_id': state.task_id, 'step_id': step_id}

        def done(outcome):
            """요청이 끝나면 목록에서 지우고 작업 규칙에 알린다."""
            self.calls.pop(step_id, None)
            if outcome.status == 'SUCCEEDED' and not is_done(request.get('operation'), outcome):
                outcome = replace(outcome, status='ABORTED')
            finish(step_id, outcome)

        def progress(feedback):
            """서버가 알린 진행 단계를 상태 설명에 덧붙인다. 품목 동작, 판서, 복구면 stage로도 알린다."""
            stage = feedback.stage if request.get('operation') in (*WHOLE_MOTIONS, RECOVER) else ''
            self.on_progress(step_id, f'{self.label} · {feedback.stage}', stage)
        if kind == 'look':
            seconds, nanoseconds = divmod(request['not_before'], 10**9)
            goal = Observe.Goal(**ids, session_id=state.session_id, **{
                **request, 'not_before': Time(sec=seconds, nanosec=nanoseconds)})
            self.calls[step_id] = call = ActionCall(self.observe, goal, done, progress)
            if call.ended:
                self.calls.pop(step_id, None)
        elif kind in ('move', 'write', 'recover'):
            self.calls[step_id] = call = MotionCall(
                self.execute, self.robot, self.make_motion(ids, **request), done, progress)
            call.tick()
        else:
            raise ValueError(f'물품 실행기가 모르는 단계입니다: {kind}')

    def make_motion(self, ids, header=None, position=None, **fields):
        """동작 목표를 만든다. 이송이면 관측의 시각·프레임·위치를 그대로 넣고 회전은 단위 회전이다."""
        goal = ExecuteMotion.Goal(**ids, **fields)
        goal.grasp_pose.pose.orientation.w = 1.0
        if header:
            goal.grasp_pose.header, goal.grasp_pose.pose.position = header, position
        return goal

    def cancel(self, step_id):
        """취소 요청 때 호출한다. 해당 단계의 목표를 취소한다."""
        if step_id in self.calls:
            self.calls[step_id].cancel()

    def tick_calls(self):
        """새 로봇 상태를 받을 때와 주기적으로 호출한다. 진행 중인 요청을 확인한다."""
        for call in list(self.calls.values()):
            call.tick()

    def tick(self):
        """설정 주기마다 호출한다. 로봇 연결과 진행 중인 요청을 확인한다."""
        self.robot.tick()
        self.tick_calls()
