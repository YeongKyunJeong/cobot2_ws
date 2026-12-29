"""교재 시험용 모의 비전·로봇 서버. 카메라, 로봇, 그리퍼 관련 모듈을 사용하지 않는다.

입력: test/ 아래의 관측·동작 액션. 출력: 액션 결과와 모의 로봇 상태.
물체 위치를 기억해 이송 결과를 다음 관측에 반영하고, 받은 목표가 최신 관측과 다르면 거절한다.
"""
import uuid

import rclpy
from assistant_interfaces.action import ExecuteMotion, Observe
from assistant_interfaces.msg import ObjectCandidate, RobotState, Scene
from rclpy.action import ActionServer, CancelResponse, GoalResponse
from rclpy.executors import ExternalShutdownException
from rclpy.node import Node
from rclpy.task import Future

from .items import to_nanoseconds
from .robot_worker import STATE_QOS

FAULTS = ('none', 'reject', 'before_grasp', 'holding', 'drop_failed', 'emergency', 'retreat',
          'mismatch', 'unknown')


class BookTest(Node):
    """모의 책장과 책상을 가진 시험 서버. 속성을 바꾸면 이후 요청에 적용된다."""

    def __init__(self, **options):
        """설정을 읽어 처음 배치를 만들고 서버를 연다. options는 시험에서만 쓴다."""
        super().__init__('book_test', automatically_declare_parameters_from_overrides=True,
                         **options)
        self.areas = {key: item.value for key, item in
                      self.get_parameters_by_prefix('areas').items()}
        self.objects = {}  # {개별 ID: {class_id, label, zone, point}}
        for key, item in self.get_parameters_by_prefix('objects').items():
            object_id, name = key.split('.')
            self.objects.setdefault(object_id, {})[name] = item.value
        self.occupied = set(self.value('occupied_zones'))
        self.unknown = set(self.value('unknown_zones'))
        self.book_state, self.fault = self.value('book_state'), self.value('fault')
        if self.fault not in FAULTS:
            raise ValueError(f'book_test.yaml의 fault는 {", ".join(FAULTS)} 중 하나여야 합니다.')
        self.goals, self.problems = [], []  # 받은 동작 목표와 잘못된 목표의 사유
        self.looks = []  # 받은 관측 목표
        self.scene = None  # 마지막 관측
        self.view = None  # 카메라가 보고 있는 구역
        self.hold_at = ''  # '동작 구간' 형식. 취소되거나 값이 바뀔 때까지 그 구간에서 멈춰 있는다
        self.refuse_cancel = self.saw_open = self.busy = False
        self.state = RobotState(state='READY', safety_state='NORMAL', gripper_state='OPEN',
                                driver_connected=True, gripper_connected=True, code='OK')
        self.publisher = self.create_publisher(
            RobotState, self.value('book_test.robot_state_topic'), STATE_QOS)
        self.timer = self.create_timer(self.value('publish_seconds'), self.publish)
        self.observe = ActionServer(
            self, Observe, self.value('book_test.observe_action'), self.on_observe,
            cancel_callback=self.on_cancel)
        self.execute = ActionServer(
            self, ExecuteMotion, self.value('book_test.execute_action'), self.on_execute,
            goal_callback=self.on_goal, cancel_callback=self.on_cancel)
        self.publish()
        self.get_logger().warning('교재 시험용 모의 비전·로봇입니다. 실제 장비를 쓰지 않습니다.')

    def value(self, name):
        """설정 값을 반환한다. 설정 파일에 없는 이름이면 예외가 난다."""
        return self.get_parameter(name).value

    def publish(self):
        """모의 로봇 상태가 바뀔 때와 주기적으로 호출한다."""
        state = self.state
        state.stamp = self.get_clock().now().to_msg()
        state.can_execute = (state.safety_state == 'NORMAL' and state.driver_connected
                             and not (self.busy or state.motion_inhibited or state.held_object_id))
        self.publisher.publish(state)

    def sleep(self, seconds):
        """seconds초 뒤 끝나는 Future를 반환한다. 기다리는 동안 다른 콜백을 막지 않는다."""
        future = Future()

        def fire():
            """예약 시각에 호출한다."""
            self.destroy_timer(timer)
            future.set_result(None)
        timer = self.create_timer(seconds, fire)
        return future

    def on_goal(self, goal):
        """동작 목표를 수락할지 정한다."""
        return GoalResponse.REJECT if self.fault == 'reject' else GoalResponse.ACCEPT

    def on_cancel(self, handle):
        """취소를 받아들일지 정한다."""
        return CancelResponse.REJECT if self.refuse_cancel else CancelResponse.ACCEPT

    # 관측 ------------------------------------------------------------------

    def cells(self, zone):
        """구역에서 보이는 칸 목록을 반환한다."""
        return self.areas.get(zone, [zone])

    async def on_observe(self, handle):
        """관측 목표를 처리한다. 카메라가 그 구역을 보고 있을 때만 현재 배치를 돌려준다."""
        goal = handle.request
        self.looks.append(goal)
        self.get_logger().info(f'관측 {goal.purpose} zone={goal.zone_id} '
                               f'classes={list(goal.class_ids)} id={goal.expected_object_id}')
        await self.stage(handle, 'OBSERVING')
        scene = self.make_scene(goal)
        if handle.is_cancel_requested:
            handle.canceled()
        elif scene.code == 'OK':
            handle.succeed()
        else:
            handle.abort()
        return Observe.Result(scene=scene)

    def make_scene(self, goal):
        """현재 배치에서 요청한 구역의 관측 결과를 만든다."""
        now = self.get_clock().now()
        scene = Scene(task_id=goal.task_id, step_id=goal.step_id, zone_id=goal.zone_id, code='OK',
                      observation_id=str(uuid.uuid4()), book_state=self.book_state,
                      occupancy='UNKNOWN')
        scene.header.frame_id, scene.header.stamp = self.value('frame_id'), now.to_msg()
        if goal.zone_id != self.view and goal.zone_id not in self.cells(self.view):
            problem = f'{self.view}을(를) 보는 중에 {goal.zone_id} 관측을 요청했습니다.'
        elif to_nanoseconds(goal.not_before) > now.nanoseconds or not goal.class_ids:
            problem = '관측 목표의 시각이나 종류가 잘못됐습니다.'
        else:
            problem = ''
        if problem:
            self.problems.append(problem)
            scene.code, scene.detail = 'INVALID_GOAL', problem
            return scene
        shift = len(self.looks) * 0.001  # 관측마다 점을 바꿔 이전 좌표를 쓰면 드러나게 한다
        cells = self.cells(goal.zone_id)
        for object_id, item in self.objects.items():
            if item['zone'] in cells and item['class_id'] in goal.class_ids:
                found = ObjectCandidate(
                    object_id=object_id, class_id=item['class_id'], zone_id=item['zone'],
                    label=item['label'], confidence=0.9, grasp_valid=item.get('valid', True))
                point = found.grasp_pose.position
                point.x, point.y, point.z = item['point']
                point.y += shift
                found.grasp_pose.orientation.w = 0.0  # 회전은 약속하지 않은 값이다
                scene.objects.append(found)
        if goal.zone_id not in self.areas and goal.zone_id not in self.unknown:
            used = self.occupied | {item['zone'] for item in self.objects.values()}
            scene.occupancy = 'OCCUPIED' if goal.zone_id in used else 'FREE'
        if goal.zone_id == 'desk' and scene.objects and self.book_state == 'OPEN':
            self.saw_open = True
        if goal.purpose == 'VERIFY':
            there = self.objects.get(goal.expected_object_id, {}).get('zone') in cells
            scene.verification = {'mismatch': 'MISMATCH', 'unknown': 'UNKNOWN'}.get(
                self.fault, 'MATCH' if there else 'MISMATCH')
        self.scene = scene
        return scene

    # 동작 ------------------------------------------------------------------

    def check_motion(self, goal):
        """동작 목표가 최신 관측과 현재 배치에 맞는지 확인한다. 문제가 없으면 빈 문자열이다."""
        if not goal.task_id or not goal.step_id or not goal.zone_id:
            return '작업·단계·구역이 비었습니다.'
        if self.busy or self.state.motion_inhibited or self.state.safety_state != 'NORMAL':
            return '동작할 수 없는 상태에서 목표를 받았습니다.'
        if goal.operation != 'TRANSFER':
            return '' if goal.operation in ('VIEW', 'RETREAT') else '모르는 동작입니다.'
        item, scene = self.objects.get(goal.object_id), self.scene
        if not item or (goal.class_id, goal.zone_id) != (item['class_id'], item['zone']):
            return '물체 ID, 종류, 출발 칸이 실제와 다릅니다.'
        used = self.occupied | self.areas.keys() | {
            other['zone'] for other in self.objects.values()}
        if not goal.destination_id or goal.destination_id in used:
            return '목적지가 잘못됐거나 차 있습니다.'
        if not scene or goal.observation_id != scene.observation_id:
            return '최신 관측이 아닙니다.'
        found = next((c for c in scene.objects if c.object_id == goal.object_id), None)
        pose, turn = goal.grasp_pose, goal.grasp_pose.pose.orientation
        if (not found or pose.header != scene.header
                or pose.pose.position != found.grasp_pose.position
                or (turn.x, turn.y, turn.z, turn.w) != (0.0, 0.0, 0.0, 1.0)):
            return '파지 기준점이 최신 관측과 다릅니다.'
        return ''

    async def on_execute(self, handle):
        """동작 목표를 처리하고 멈춘 뒤의 그리퍼 상태를 함께 돌려준다."""
        goal, state = handle.request, self.state
        self.goals.append(goal)
        self.get_logger().info(
            f'동작 {goal.operation} zone={goal.zone_id} destination={goal.destination_id} '
            f'id={goal.object_id} class={goal.class_id}')
        problem = self.check_motion(goal)
        if problem:
            self.problems.append(problem)
            self.get_logger().error(problem)
            code = 'INVALID_GOAL'
        else:
            self.busy, self.view = True, None
            state.task_id, state.step_id, state.state = goal.task_id, goal.step_id, 'EXECUTING'
            self.publish()
            code = await self.move(handle, goal)
            self.busy = False
            state.state = 'READY' if state.safety_state == 'NORMAL' else 'ERROR'
            self.publish()
        if code == 'OK':
            handle.succeed()
        elif code == 'CANCELED':
            handle.canceled()
        else:
            handle.abort()
        return ExecuteMotion.Result(
            code=code, detail=problem, motion_stopped=True, held_object_id=state.held_object_id,
            gripper_state=state.gripper_state)

    async def move(self, handle, goal):
        """동작 하나를 흉내 내고 결과 코드를 반환한다. 든 뒤에 취소되면 목적지에 내려놓는다."""
        kept = await self.stage(handle, 'MOVING')
        if not kept:
            return 'CANCELED'
        if goal.operation == 'VIEW':
            self.view = goal.zone_id
        elif goal.operation == 'RETREAT':
            if self.fault == 'retreat':
                return 'PLAN_FAILED'
            self.lock_if_open()
        elif self.fault == 'before_grasp':
            return 'PLAN_FAILED'
        else:
            self.state.held_object_id, self.state.gripper_state = goal.object_id, 'HOLDING'
            self.publish()
            kept = await self.stage(handle, 'HOLDING')
            if self.fault == 'emergency':
                self.state.safety_state = 'EMERGENCY_STOP'
                return 'SAFETY_STOP'
            if self.fault == 'drop_failed':
                return 'PLACE_FAILED'
            self.objects[goal.object_id]['zone'] = goal.destination_id
            self.state.held_object_id, self.state.gripper_state = '', 'OPEN'
            if self.fault == 'holding':
                return 'PLAN_FAILED'
        return 'OK' if kept else 'CANCELED'

    async def stage(self, handle, name):
        """구간 하나를 진행하고 취소되지 않았는지 반환한다. 시작할 때 피드백을 보낸다."""
        goal = handle.request
        look = isinstance(goal, Observe.Goal)
        kind, place = Observe if look else ExecuteMotion, goal.purpose if look else goal.operation
        handle.publish_feedback(kind.Feedback(stage=name))
        await self.sleep(self.value('step_seconds'))
        while self.hold_at == f'{place} {name}' and not handle.is_cancel_requested:
            await self.sleep(self.value('step_seconds'))
        return not handle.is_cancel_requested

    def lock_if_open(self):
        """펼친 책을 본 뒤 물러났으면 재시작을 차단하고, 설정된 시간 뒤 사람이 닫은 것으로 한다."""
        if self.saw_open:
            self.saw_open, self.state.motion_inhibited = False, True
            if self.value('release_seconds'):
                self.sleep(self.value('release_seconds')).add_done_callback(
                    lambda _: self.release())

    def release(self):
        """책이 닫히고 현장 확인이 끝나 차단이 풀린 상태로 바꾼다."""
        self.book_state, self.state.motion_inhibited = 'CLOSED', False
        self.publish()


def main():
    """book_test 실행 진입점. 종료 신호까지 요청을 처리한다."""
    rclpy.init()
    try:
        rclpy.spin(BookTest())
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        rclpy.try_shutdown()
