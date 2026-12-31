"""품목 하나를 가져오거나 돌려놓고, 보드에 판서하는 ExecuteMotion 액션 서버. 로봇 상태도 발행한다.

입력: robot/execute 액션(FETCH_ITEM, RETURN_ITEM, WRITE, RECOVER). 출력: 피드백, 결과, robot/state 토픽.
목표 검사와 ROS 응답만 맡고 장비는 시작할 때 고른 실행부(robot_runner) 하나만 다룬다.
"""
import threading
from dataclasses import replace

import rclpy
from assistant_interfaces.action import ExecuteMotion
from assistant_interfaces.msg import RobotState
from rclpy.action import ActionServer, CancelResponse, GoalResponse
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import ExternalShutdownException, MultiThreadedExecutor
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy

from .board_check import check_lines
from .robot_modes import check_control
from .robot_runner import MARKER, OPERATIONS, WRITING, Job, Result, Status, make_runner

STATE_QOS = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                       durability=DurabilityPolicy.TRANSIENT_LOCAL)
DONE = ('OK', 'PREVIEW_ONLY')  # 정상 종료 코드. PREVIEW_ONLY는 모의 판서다
THREADS = 4  # 동작 하나가 도는 동안에도 취소, 새 목표 거절, 상태 발행을 처리할 수 있는 스레드 수


def refused(code, detail):
    """움직이기 전에 거절한 결과를 만든다. 이 목표로 움직인 적이 없으므로 정지 상태다."""
    return Result(code, detail, stopped=True)


class RobotServer(Node):
    """목표를 한 번에 하나만 실행하고 결과와 최신 로봇 상태를 알리는 노드."""

    def __init__(self, **options):
        """설정을 검사하고 실행부를 하나 만든 뒤 통신을 연다. options는 시험에서만 쓴다."""
        super().__init__('robot_server', automatically_declare_parameters_from_overrides=True,
                         **options)
        self.mode, control = self.value('robot_mode'), self.value('control_mode')
        if self.mode not in ('sim', 'real'):
            raise ValueError(f'robot_server의 robot_mode는 sim 또는 real입니다. 받은 값: "{self.mode}"')
        check_control(control)
        self.items = self.tree('items')
        self.runner = make_runner(self.mode, control, self.items, self.tree(self.mode), self)
        self.lock = threading.RLock()  # busy, seen, locked, ids와 상태 발행 순서를 지킨다
        self.busy, self.stage = False, ''  # stage는 도는 동작이 마지막으로 알린 단계
        self.seen = set()  # 받은 step_id. 재전송된 목표를 다시 실행하지 않는다
        self.locked = ''  # 결과를 믿을 수 없어 다음 동작을 막은 이유. 재시작해야 풀린다
        self.ids = {'task_id': '', 'step_id': ''}
        names = self.tree('names')[self.mode]
        group = ReentrantCallbackGroup()
        self.publisher = self.create_publisher(RobotState, names['state_topic'], STATE_QOS)
        self.create_timer(self.value('publish_seconds'), self.publish, callback_group=group)
        self.server = ActionServer(
            self, ExecuteMotion, names['execute_action'], self.on_execute, callback_group=group,
            goal_callback=self.on_goal, cancel_callback=self.on_cancel)
        self.publish()
        self.get_logger().info(
            f'robot_mode={self.mode} control_mode={control} 동작={names["execute_action"]} '
            f'{self.runner.status().detail}')

    def value(self, name):
        """설정 값을 반환한다. 설정 파일에 없는 이름이면 예외가 난다."""
        return self.get_parameter(name).value

    def tree(self, prefix):
        """'이름.항목' 형태의 설정을 중첩 dict로 반환한다."""
        result = {}
        for key, parameter in self.get_parameters_by_prefix(prefix).items():
            *parents, name = key.split('.')
            table = result
            for parent in parents:
                table = table.setdefault(parent, {})
            table[name] = parameter.value
        return result

    def read(self):
        """실행부의 현재 상태를 반환한다. 읽지 못하면 이전 값 대신 연결을 모르는 상태를 반환한다."""
        try:
            return self.runner.status()
        except Exception as error:  # 어떤 오류든 정상 상태로 발행하지 않는다
            return Status(code='DRIVER_LOST', detail=f'장비 상태를 읽지 못했습니다: {error}')

    def publish(self, now=None):
        """상태가 바뀔 때와 주기적으로 호출한다. now가 없으면 실행부에서 읽어 로봇 상태를 발행한다."""
        with self.lock:
            now = now or self.read()
            ready = not self.locked and not now.problem()
            state = ('OFFLINE' if not now.driver_connected
                     else 'ERROR' if now.safety_state != 'NORMAL' or self.locked
                     else 'WRITING' if self.busy and self.stage in WRITING
                     else 'HOLDING' if now.held_object_id else 'MOVING' if self.busy
                     else 'READY' if ready else 'ERROR')
            self.publisher.publish(RobotState(
                stamp=self.get_clock().now().to_msg(), **self.ids, state=state,
                safety_state=now.safety_state, gripper_state=now.gripper_state,
                held_object_id=now.held_object_id, driver_connected=now.driver_connected,
                gripper_connected=now.gripper_connected, can_execute=ready and not self.busy,
                motion_inhibited=now.motion_inhibited or bool(self.locked),
                code='STOP_UNCONFIRMED' if self.locked else now.code,
                detail=self.locked or now.detail))

    # 액션 콜백 --------------------------------------------------------------

    def on_goal(self, goal):
        """새 목표를 받을지 정한다. 작업 중이거나 이미 받은 단계면 거절한다."""
        with self.lock:
            if self.busy or not goal.step_id or goal.step_id in self.seen:
                self.get_logger().warning(
                    f'목표 거절: 작업 중이거나 step_id가 비었거나 중복입니다. step={goal.step_id}')
                return GoalResponse.REJECT
            self.busy, self.stage = True, ''
            self.seen.add(goal.step_id)
            self.ids = {'task_id': goal.task_id, 'step_id': goal.step_id}
        return GoalResponse.ACCEPT

    def on_cancel(self, handle):
        """취소를 접수할지 정한다. 접수해도 실제로 멈춘 뒤에 결과를 보낸다."""
        return CancelResponse.REJECT if self.runner.refuses_cancel else CancelResponse.ACCEPT

    def on_execute(self, handle):
        """수락한 목표를 끝까지 처리한다. 마지막 상태를 발행한 뒤 결과를 돌려준다."""
        goal = handle.request
        about = (f'{self.mode}/{self.runner.mode} {goal.operation} {goal.class_id} '
                 f'task={goal.task_id} step={goal.step_id}')
        self.get_logger().info(f'시작 {about} {goal.zone_id} → {goal.destination_id}')
        result = self.refuse(goal)
        now = self.read()  # 결과와 마지막 상태 토픽은 이 값 하나로 만든다
        if not result:
            result = self.run(handle, goal)
            now = self.read()
            result = self.judge(result, now)
        with self.lock:
            if not result.stopped:
                self.locked = f'{result.detail} 현장을 확인하고 서버를 다시 시작하세요.'
            self.busy = False
            self.publish(now)
        self.get_logger().info(f'종료 {about} {result.code} {result.detail}')
        if result.code in DONE:
            handle.succeed()
        elif result.code == 'CANCELED' and handle.is_cancel_requested:
            handle.canceled()
        else:
            handle.abort()
        return ExecuteMotion.Result(
            code=result.code, detail=result.detail, motion_stopped=result.stopped,
            held_object_id=now.held_object_id, gripper_state=now.gripper_state)

    def refuse(self, goal):
        """장비를 움직이면 안 되는 목표면 사유를 담은 Result를, 괜찮으면 None을 반환한다."""
        about = f'{self.runner.mode} 방식 · {goal.operation} · {goal.class_id}'
        if goal.operation not in OPERATIONS:
            return refused('NOT_IMPLEMENTED', f'지원하지 않는 동작입니다. ({about})')
        if goal.operation in ('WRITE', 'RECOVER'):
            if not goal.task_id:
                return refused('INVALID_GOAL', f'작업 ID가 없습니다. ({about})')
            if goal.operation == 'WRITE' and (problem := check_lines(goal.board_lines)):
                return refused(*problem)
            return self.refuse_job(goal, about)
        item = self.items.get(goal.class_id)
        if not goal.task_id or not goal.object_id or not item:
            return refused('INVALID_GOAL', f'작업·물품 ID가 없거나 모르는 품목입니다. ({about})')
        zones = item['home'], item['desk']
        if goal.operation == 'RETURN_ITEM':
            zones = zones[::-1]
        if (goal.zone_id, goal.destination_id) != zones:
            return refused('INVALID_GOAL', '출발지나 목적지가 품목 설정과 다릅니다. '
                           f'({about} · {goal.zone_id} → {goal.destination_id})')
        return self.refuse_job(goal, about)

    def refuse_job(self, goal, about):
        """형식이 맞는 목표를 지금 이 장비로 할 수 없으면 사유를 담은 Result를, 할 수 있으면 None을 반환한다."""
        if reason := self.runner.unsupported(self.job(goal)):
            return refused('NOT_IMPLEMENTED', f'{reason} ({about})')
        problem = self.read().problem(goal.operation == 'RECOVER')
        if self.locked or problem:
            return refused('ROBOT_NOT_READY', self.locked or problem[1])
        return None

    def job(self, goal):
        """액션 목표에서 실행부에 넘길 값만 골라 Job을 만든다. 파지 자세와 관측 ID는 쓰지 않는다."""
        if goal.operation == 'WRITE':  # 마카 자리와 보드는 로봇의 실측 설정으로 정해져 있다
            return Job(goal.operation, MARKER, MARKER, '', '', goal.task_id, goal.step_id,
                       tuple(goal.board_lines))
        return Job(goal.operation, goal.class_id, goal.object_id, goal.zone_id,
                   goal.destination_id, goal.task_id, goal.step_id)

    def run(self, handle, goal):
        """실행부로 물건 하나를 옮기거나 판서하고 그 Result를 반환한다. 성공인지는 judge가 장비 상태와 대조한다."""
        def on_stage(name):
            """실행부가 새 단계를 시작할 때 호출한다. 피드백과 로봇 상태를 보낸다."""
            self.stage = name
            handle.publish_feedback(ExecuteMotion.Feedback(stage=name, object_id=goal.object_id))
            self.publish()
        try:
            return self.runner.run(self.job(goal), on_stage, lambda: handle.is_cancel_requested)
        except Exception as error:  # 어디서 멈췄는지 모르므로 다음 동작을 막는다
            self.get_logger().error(f'실행부 오류: {error!r}')
            return Result('ACTION_FAILED', f'로봇 동작 중 오류가 났습니다: {error}')

    def judge(self, result, now):
        """동작을 마친 뒤 읽은 장비 상태 now와 대조해 보낼 Result를 정한다. 어긋나면 성공으로 두지 않는다."""
        if not now.driver_connected:  # 로봇에 물어볼 수 없으면 멈췄다고 볼 근거가 없다
            result = replace(result, stopped=False)
        if result.code not in DONE:
            return result
        if problem := now.problem():
            return Result(*problem, stopped=result.stopped and problem[0] != 'DRIVER_LOST')
        if not result.stopped:
            return Result('STOP_UNCONFIRMED', '로봇이 멈췄는지 확인하지 못했습니다.')
        if now.gripper_state != 'OPEN':
            return Result('GRIP_UNCERTAIN', '물건을 내려놓았는지 확인하지 못했습니다.', stopped=True)
        return result


def main():
    """robot_server 실행 진입점. 종료 신호까지 요청을 처리한다."""
    rclpy.init()
    executor, server = MultiThreadedExecutor(THREADS), None
    try:
        server = RobotServer()
        executor.add_node(server)
        executor.spin()
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        if server:
            server.runner.close()  # 켜 둔 로봇 프로그램이 멈출 때까지 기다린다
        rclpy.try_shutdown()
