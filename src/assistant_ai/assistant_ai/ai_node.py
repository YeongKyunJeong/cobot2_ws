"""AI 액션 서버 노드. ai/interpret와 ai/solve를 제공하며 로봇을 움직이지 않는다."""
import rclpy
from assistant_interfaces.action import InterpretRequest, SolveProblem
from assistant_interfaces.msg import Choice
from rclpy.action import ActionServer
from rclpy.node import Node
from rclpy.parameter import Parameter

from .intent import KEYWORDS, interpret
from .solver import introduce, solve

CHOICES = {'GRADE': '채점', 'HINT': '힌트', 'SOLVE': '문제 풀이', 'CLEANUP': '정리'}


class AiNode(Node):
    """작업 관리자의 해석·풀이 목표를 받아 결과를 돌려주는 노드."""

    def __init__(self):
        """YAML 파라미터를 읽고 두 액션 서버를 연다. 누락된 값이 있으면 예외가 난다."""
        super().__init__('ai_worker')
        self.keywords = {key: self.param(key.lower() + '_keywords', Parameter.Type.STRING_ARRAY)
                         for key in KEYWORDS}
        self.example = {key: self.param('example_' + key, Parameter.Type.STRING)
                        for key in ('problem', 'explanation', 'answer')}
        self.example['board_lines'] = self.param(
            'example_board_lines', Parameter.Type.STRING_ARRAY)
        self.intro = self.param('solve_intro', Parameter.Type.STRING)
        self.servers_ = [
            ActionServer(self, InterpretRequest,
                         self.param('interpret_action', Parameter.Type.STRING),
                         self.on_interpret),
            ActionServer(self, SolveProblem,
                         self.param('solve_action', Parameter.Type.STRING),
                         self.on_solve)]

    def param(self, name, kind):
        """생성자에서 호출한다. 기본값 없이 선언한 파라미터의 값을 반환한다."""
        self.declare_parameter(name, kind)
        return self.get_parameter(name).value

    def on_interpret(self, goal):
        """해석 목표 콜백. 의도를 분류하고 모호하면 선택지를 담아 반환한다."""
        result = InterpretRequest.Result()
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
        result = SolveProblem.Result(**solve(
            problem.text, self.example, introduce(problem.problem_number, self.intro)))
        goal.succeed()
        return result


def main():
    """ai_node 실행 진입점. 종료 신호까지 액션 요청을 처리한다."""
    rclpy.init()
    try:
        rclpy.spin(AiNode())
    except KeyboardInterrupt:
        pass
    finally:
        rclpy.try_shutdown()
