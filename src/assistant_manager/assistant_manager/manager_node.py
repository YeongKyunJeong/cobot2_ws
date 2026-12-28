"""작업 관리자 ROS 2 노드. 로봇, 카메라, 외부 API에 접근하지 않는다.

입력: task/submit·task/answer·task/cancel 서비스. 출력: task/state 토픽.
콜백은 한 스레드에서 차례로 처리하며 사용자 대답이나 하위 작업을 기다리지 않는다.
"""
import rclpy
from assistant_interfaces.msg import TaskState
from assistant_interfaces.srv import AnswerPrompt, CancelTask, SubmitTask
from rclpy.executors import ExternalShutdownException
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy

from .task_logic import TaskLogic
from .worker import MockWorker, UnavailableWorker, check_mock

STATE_QOS = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                       durability=DurabilityPolicy.TRANSIENT_LOCAL)


class TaskManager(Node):
    """서비스 요청을 TaskLogic에 넘기고 그 상태를 발행하는 노드."""

    def __init__(self):
        """설정을 읽고 통신을 연다. 누락된 설정이 있으면 예외가 난다."""
        super().__init__('task_manager', automatically_declare_parameters_from_overrides=True)
        self.shown = None  # 마지막으로 로그에 남긴 (작업 ID, 단계 ID, phase)
        self.publisher = self.create_publisher(TaskState, self.value('state_topic'), STATE_QOS)
        worker = self.mock_worker() if self.value('use_mock') else UnavailableWorker()
        self.logic = TaskLogic(worker, self.publish)
        self.create_service(SubmitTask, self.value('submit_service'), self.on_submit)
        self.create_service(AnswerPrompt, self.value('answer_service'), self.on_answer)
        self.create_service(CancelTask, self.value('cancel_service'), self.on_cancel)
        self.create_timer(self.value('state_period_seconds'),
                          lambda: self.publish(self.logic.state))
        self.publish(self.logic.state)

    def value(self, name):
        """설정 값을 반환한다. manager.yaml에 없는 이름이면 예외가 난다."""
        return self.get_parameter(name).value

    def table(self, prefix):
        """'이름.항목' 형태의 설정을 {이름: {항목: 값}}으로 묶어 반환한다."""
        rows = {}
        for key, parameter in self.get_parameters_by_prefix(prefix).items():
            name, field = key.split('.')
            rows.setdefault(name, {})[field] = parameter.value
        return rows

    def mock_worker(self):
        """mock 설정을 검사하고 모의 실행기를 만들어 반환한다. 잘못된 설정이면 예외가 난다."""
        self.get_logger().warning('모의 실행입니다. 실제 AI와 로봇을 사용하지 않습니다.')
        seconds, page = self.value('mock.step_seconds'), self.value('mock.page')
        problems, requests = self.table('mock.problems'), self.table('mock.requests')
        check_mock(seconds, page, problems, requests)
        return MockWorker(page, list(problems.values()), list(requests.values()),
                          lambda call: self.delay(seconds, call))

    def delay(self, seconds, call):
        """seconds초 뒤 call을 한 번 부르도록 예약하고, 예약을 취소하는 함수를 반환한다."""
        def fire():
            """예약 시각에 호출한다. 타이머를 없애고 call을 부른다."""
            self.destroy_timer(timer)
            call()
        timer = self.create_timer(seconds, fire)
        return lambda: self.destroy_timer(timer)

    def publish(self, state):
        """상태가 바뀔 때와 주기적으로 호출한다. 발행 시각만 갱신해 상태를 발행한다."""
        state.stamp = self.get_clock().now().to_msg()
        self.publisher.publish(state)
        current = state.task_id, state.step_id, state.phase
        if current != self.shown:
            self.shown = current
            self.get_logger().info(
                f'{state.phase} {state.stage} task={state.task_id} code={state.code}')

    def on_submit(self, request, response):
        """task/submit 콜백. 접수 결과를 바로 반환한다."""
        response.accepted, response.task_id, response.code, response.detail = self.logic.submit(
            request.request_id, request.source, request.text)
        return response

    def on_answer(self, request, response):
        """task/answer 콜백. 답을 반영했는지 바로 반환한다."""
        response.accepted, response.code, response.detail = self.logic.answer(
            request.task_id, request.prompt_id, request.choice_id)
        return response

    def on_cancel(self, request, response):
        """task/cancel 콜백. 취소를 접수했는지 바로 반환한다."""
        response.accepted, response.code, response.detail = self.logic.cancel(request.task_id)
        return response


def main():
    """task_manager 실행 진입점. 종료 신호까지 요청을 처리한다."""
    rclpy.init()
    try:
        rclpy.spin(TaskManager())
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        rclpy.try_shutdown()
