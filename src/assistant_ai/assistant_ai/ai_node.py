"""AI 액션 서버 노드. ai/interpret와 ai/solve를 제공하며 로봇을 움직이지 않는다.

해석, 풀이, 손목 카메라의 상태를 ai/state/interpret, ai/state/solve, ai/state/camera로 알린다.
"""
import time

import rclpy
from assistant_interfaces.action import InterpretRequest, SolveProblem
from assistant_interfaces.msg import Choice
from rclpy.action import ActionServer
from rclpy.executors import ExternalShutdownException
from rclpy.node import Node
from rclpy.parameter import Parameter
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import CameraInfo

from .intent import KEYWORDS, interpret
from .solver import introduce, solve
from .status import Status

CHOICES = {'GRADE': '채점', 'HINT': '힌트', 'SOLVE': '문제 풀이', 'CLEANUP': '정리'}


class AiNode(Node):
    """작업 관리자의 해석·풀이 목표를 받아 결과를 돌려주는 노드."""

    def __init__(self, **options):
        """YAML 파라미터를 읽고 두 액션 서버를 연다. 누락된 값이 있으면 예외가 난다. options는 시험에서만 준다."""
        super().__init__('ai_worker', **options)
        self.keywords = {key: self.param(key.lower() + '_keywords', Parameter.Type.STRING_ARRAY)
                         for key in KEYWORDS}
        self.intro = self.param('solve_intro', Parameter.Type.STRING)
        self.servers_ = [
            ActionServer(self, InterpretRequest,
                         self.param('interpret_action', Parameter.Type.STRING),
                         self.on_interpret),
            ActionServer(self, SolveProblem,
                         self.param('solve_action', Parameter.Type.STRING),
                         self.on_solve)]
        for name, kind in (('ai_state_topic', Parameter.Type.STRING), ('state_period_seconds', Parameter.Type.DOUBLE)):
            self.param(name, kind)
        self.interpreting, self.solving, self.camera = (Status(self, name) for name in ('interpret', 'solve', 'camera'))
        self.seen, self.lost = float('-inf'), self.param('camera_lost_seconds', Parameter.Type.DOUBLE)
        for topic in self.param('camera_info_topics', Parameter.Type.STRING_ARRAY):
            self.create_subscription(CameraInfo, topic, self.on_camera, qos_profile_sensor_data)
        self.interpreting.ready()
        self.solving.ready(lambda: {'solver_ready': True})
        self.camera.ready(self.look_camera)

    def param(self, name, kind):
        """생성자에서 호출한다. 기본값 없이 선언한 파라미터의 값을 반환한다."""
        self.declare_parameter(name, kind)
        return self.get_parameter(name).value

    def on_camera(self, _):
        """카메라가 영상마다 함께 보내는 렌즈 값 콜백. 값은 쓰지 않고 온 시각만 기억한다. 다시 오기 시작하면 바로 알린다."""
        back, self.seen = time.monotonic() - self.seen > self.lost, time.monotonic()
        if back:
            self.camera.publish()

    def look_camera(self):
        """카메라 상태를 보낼 때마다 호출된다. 최근에 온 값이 없으면 OFFLINE이다."""
        ready = time.monotonic() - self.seen <= self.lost
        return {'camera_ready': ready} if ready else {
            'state': 'OFFLINE', 'code': 'CAMERA_UNAVAILABLE', 'detail': '카메라 영상이 오지 않습니다.'}

    def on_interpret(self, goal):
        """해석 목표 콜백. 의도를 분류하고 모호하면 선택지를 담아 반환한다."""
        result = InterpretRequest.Result()
        with self.interpreting.doing('INTERPRETING', goal.request):
            result.intent, result.subject, result.problem_number, result.class_ids = interpret(
                goal.request.text, self.keywords)
        result.code = 'OK'
        if result.intent == 'UNKNOWN':
            result.choices = [Choice(choice_id=key, label=label)
                              for key, label in CHOICES.items()]
        goal.succeed()
        return result

    def on_solve(self, goal):
        """풀이 목표 콜백. 시작 안내를 붙인 풀이 결과를 반환한다."""
        problem = goal.request.problem
        with self.solving.doing('SOLVING', goal.request):
            result = SolveProblem.Result(**solve(problem.text, introduce(problem.problem_number, self.intro)))
        goal.succeed()
        return result


def main():
    """ai_node 실행 진입점. 종료 신호까지 액션 요청을 처리한다."""
    rclpy.init()
    try:
        rclpy.spin(AiNode())
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        rclpy.try_shutdown()
