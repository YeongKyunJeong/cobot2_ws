"""작업 관리자 ROS 2 노드. 로봇, 카메라, 외부 API에 직접 접근하지 않는다.

입력: task/submit·task/answer·task/cancel 서비스, 교재 시험의 로봇 상태.
출력: task/state 토픽, 혼합 모드의 AI 액션과 교재 시험의 관측·동작 액션 요청.
콜백은 한 스레드에서 차례로 처리하며 사용자 대답이나 하위 작업을 기다리지 않는다.
"""
import rclpy
from assistant_interfaces.action import (ExecuteMotion, InterpretRequest, Observe, SolveProblem,
                                         Speak)
from assistant_interfaces.msg import TaskState
from assistant_interfaces.srv import AnswerPrompt, CancelTask, SubmitTask
from rclpy.executors import ExternalShutdownException
from rclpy.node import Node

from .action_worker import ActionPort, ActionWorker, Speaker
from .item_flow import ItemFlow
from .items import check_items
from .robot_worker import STATE_QOS, ItemWorker, RobotMonitor
from .task_logic import TaskLogic
from .worker import MockWorker, SplitWorker, UnavailableWorker, check_mock, is_seconds


class TaskManager(Node):
    """서비스 요청을 TaskLogic에 넘기고 그 상태를 발행하는 노드."""

    def __init__(self, **options):
        """설정을 읽고 통신을 연다. 누락되거나 충돌하는 설정이 있으면 예외가 난다.

        options는 rclpy Node에 그대로 넘기며 시험에서만 쓴다.
        """
        super().__init__('task_manager', automatically_declare_parameters_from_overrides=True,
                         **options)
        self.shown = None  # 마지막으로 로그에 남긴 (작업 ID, 단계 ID, phase)
        self.publisher = self.create_publisher(TaskState, self.value('state_topic'), STATE_QOS)
        self.watched = []  # 주기적으로 서버 상태를 확인할 액션 실행기
        self.speaker = None
        self.items = None  # 교재 시험에서만 만드는 ItemFlow
        worker = self.make_worker()
        self.logic = TaskLogic(worker, self.publish, self.items)
        self.create_service(SubmitTask, self.value('submit_service'), self.on_submit)
        self.create_service(AnswerPrompt, self.value('answer_service'), self.on_answer)
        self.create_service(CancelTask, self.value('cancel_service'), self.on_cancel)
        self.create_timer(self.value('state_period_seconds'), self.on_timer)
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

    def make_worker(self):
        """실행 인자에 맞는 하위 단계 실행기를 만들어 반환하고 단계별 실행 방식을 로그에 남긴다."""
        mock, hybrid, speak, book_test = (
            self.value('use_' + key) for key in ('mock', 'hybrid', 'speak', 'book_test'))
        if mock and hybrid:
            raise ValueError('mock과 hybrid는 함께 켤 수 없습니다. 하나만 true로 지정하세요.')
        if speak and not hybrid:
            raise ValueError('speak는 hybrid:=true와 함께 써야 합니다.')
        if book_test and not (mock or hybrid):
            raise ValueError('book_test는 mock:=true나 hybrid:=true와 함께 써야 합니다.')
        if mock:
            self.get_logger().warning('모의 실행입니다. 해석·관측·풀이·판서가 모두 모의입니다.')
            fake = self.mock_worker()
            return SplitWorker({**dict.fromkeys(('interpret', 'observe', 'solve', 'write'), fake),
                                **self.item_workers()}) if book_test else fake
        if not hybrid:
            self.get_logger().warning('외부 기능이 연결되지 않았습니다. 요청은 NOT_IMPLEMENTED로 끝납니다.')
            return UnavailableWorker()
        fake = self.mock_worker()
        ai = ActionWorker(self.port(InterpretRequest, 'interpret_action'),
                          self.port(SolveProblem, 'solve_action'))
        self.watched.append(ai)
        if speak:
            self.speaker = Speaker(self.port(Speak, 'speak_action'))
            self.watched.append(self.speaker)
        self.get_logger().info(
            f'혼합 실행입니다. 해석={ai.interpret.name} 관측=모의 풀이={ai.solve.name} 판서=모의 '
            f'질문 읽기={self.speaker.port.name if speak else "화면만"}')
        return SplitWorker({'interpret': ai, 'observe': fake, 'solve': ai, 'write': fake,
                            **(self.item_workers() if book_test else {})})

    def item_workers(self):
        """교재 시험의 물품 순서와 액션 연결을 만들어 단계별 실행기로 반환한다. 시험용 이름에만 연결한다."""
        config = {key: self.value(key) for key in (
            'default_subject', 'desk_zone', 'retreat_zone', 'area_zones')}
        config['items'] = self.table('items')
        config['subjects'] = {key: item.value for key, item in
                              self.get_parameters_by_prefix('subjects').items()}
        check_items(config['items'], config['subjects'], config['default_subject'])
        observe = self.port(Observe, 'book_test.observe_action')
        execute = self.port(ExecuteMotion, 'book_test.execute_action')
        topic = self.resolve_topic_name(self.value('book_test.robot_state_topic'))
        if not all('/test/' in name for name in (observe.name, execute.name, topic)):
            raise ValueError('book_test의 이름에는 test/가 있어야 합니다. 실제 장비에 연결하지 않습니다.')
        robot = RobotMonitor(self, topic, execute.lost_seconds)
        self.items = ItemFlow(config, robot)
        worker = ItemWorker(observe, execute, robot, '교재 시험 · 모의 로봇·비전',
                            lambda *progress: self.logic.progress(*progress))
        robot.listeners.append(self.items.check)
        self.watched.append(worker)
        self.get_logger().warning(
            f'교재 시험입니다. 실제 장비를 쓰지 않습니다. 관측={observe.name} 동작={execute.name} '
            f'로봇 상태={robot.topic}')
        return {'look': worker, 'move': worker}

    def port(self, kind, setting):
        """설정에 적힌 이름과 대기 시간으로 액션 연결을 만들어 반환한다."""
        limits = [self.value(key) for key in ('server_wait_seconds', 'server_lost_seconds')]
        if not all(is_seconds(value) for value in limits):
            raise ValueError('server_wait_seconds와 server_lost_seconds는 0 이상의 숫자(초)여야 합니다.')
        return ActionPort(self, kind, self.value(setting), *limits)

    def mock_worker(self):
        """mock 설정을 검사하고 모의 실행기를 만들어 반환한다. 잘못된 설정이면 예외가 난다."""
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

    def on_timer(self):
        """설정 주기마다 호출한다. 액션 서버를 확인하고 현재 상태를 다시 발행한다."""
        for item in self.watched:
            item.tick()
        if self.items:
            self.items.check()
        self.publish(self.logic.state)

    def publish(self, state):
        """상태가 바뀔 때와 주기적으로 호출한다. 발행 시각만 갱신해 상태를 발행하고 새 질문을 읽게 한다."""
        state.stamp = self.get_clock().now().to_msg()
        self.publisher.publish(state)
        current = state.task_id, state.step_id, state.phase
        if current != self.shown:
            self.shown = current
            self.get_logger().info(
                f'{state.phase} {state.stage} task={state.task_id} code={state.code} '
                f'{state.detail}')
        if self.speaker:
            self.speaker.follow(state)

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
