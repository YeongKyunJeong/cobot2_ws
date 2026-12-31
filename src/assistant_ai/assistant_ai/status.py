"""AI 기능마다 지금 상태(AiState)를 자기 토픽으로 따로 알린다. 장비를 움직이거나 요청을 받지 않는다.

토픽은 설정의 ai_state_topic 뒤에 기능 이름을 붙인 것이다. 예: ai/state/grade
"""
import threading
from contextlib import contextmanager

from assistant_interfaces.msg import AiState
from rclpy._rclpy_pybind11 import InvalidHandle, RCLError
from rclpy.qos import DurabilityPolicy, QoSProfile

LATCHED = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL)


class Status:
    """AI 기능 하나의 상태. LOADING으로 시작하며, 바뀔 때마다 바로 보내고 state_period_seconds마다 다시 보낸다.

    모델을 여는 동안에는 ROS 콜백이 돌지 않으므로 별도 스레드에서 다시 보낸다. 프로그램이 꺼지면 신호도 끊긴다.
    """

    def __init__(self, node, name):
        """node의 설정에서 토픽과 간격을 읽고 바로 보내기 시작한다. name은 토픽 끝에 붙는 기능 이름이다."""
        topic, self.period = (node.get_parameter(key).value for key in ('ai_state_topic', 'state_period_seconds'))
        self.node, self.publisher = node, node.create_publisher(AiState, f'{topic}/{name}', LATCHED)
        self.look, self.now, self.lock = dict, {'state': 'LOADING'}, threading.Lock()
        self.publish()
        threading.Thread(target=self.repeat, daemon=True).start()

    def ready(self, look=dict):
        """요청을 받을 준비가 되면 호출한다. look은 보낼 때마다 불러 AiState의 다른 칸을 채울 dict를 받는 함수다."""
        self.look = look
        self.show()

    def show(self, **now):
        """상태를 바꾸고 바로 보낸다. now는 look보다 먼저 쓰는 AiState의 칸이고, 비우면 READY로 돌아간다."""
        self.now = now
        self.publish()

    @contextmanager
    def doing(self, state, goal=None, **fields):
        """일하는 동안 state로 알리고, 끝나거나 실패하면 READY로 돌아간다. goal은 작업 번호가 든 액션 목표다."""
        if goal:
            fields.update(task_id=goal.task_id, step_id=goal.step_id)
        self.show(state=state, **fields)
        try:
            yield
        finally:
            self.show()

    def publish(self):
        """지금 상태를 한 번 보낸다. 여러 스레드가 불러도 새 상태 뒤에 옛 상태가 나가지 않는다."""
        with self.lock:
            if self.node.context.ok():
                self.publisher.publish(AiState(**{
                    'stamp': self.node.get_clock().now().to_msg(), 'state': 'READY', 'code': 'OK', **self.look(), **self.now}))

    def repeat(self):
        """별도 스레드에서 노드가 닫힐 때까지 같은 상태를 다시 보낸다."""
        stop = threading.Event()
        while self.node.context.ok() and not stop.wait(self.period):
            try:
                self.publish()
            except (InvalidHandle, RCLError):
                return  # 노드가 닫혔다
