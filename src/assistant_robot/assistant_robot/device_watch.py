"""로봇 프로그램이 돌지 않을 때도 두산 드라이버와 RG2의 현재 상태를 읽어 둔다. 움직이는 명령은 보내지 않는다.

입력: 드라이버의 get_robot_state 서비스, joint_states 토픽, RG2의 Modbus 레지스터. 출력: Reading.
로봇 프로그램이 도는 동안에는 RG2를 그 프로그램만 쓰게 하고 여기서는 읽지 않는다.
"""
import threading
import time
from dataclasses import dataclass, replace

CALL_SECONDS = 4.  # 드라이버 응답을 기다리는 시간. pen_real.Arm.call과 같은 값
STANDBY, MOVING = 1, 2
STATES = {0: '초기화 중', STANDBY: '대기', MOVING: '움직이는 중', 3: '서보 꺼짐', 4: '직접교시 중',
          5: '안전 정지', 6: '비상정지', 7: '원점 맞추는 중', 8: '복구 모드', 9: '안전 정지 2',
          10: '서보 꺼짐 2', 15: '준비 안 됨'}
SAFETY = {STANDBY: 'NORMAL', MOVING: 'NORMAL', 5: 'PROTECTIVE_STOP', 9: 'PROTECTIVE_STOP',
          6: 'EMERGENCY_STOP'}  # 나머지는 UNKNOWN


@dataclass(frozen=True)
class Reading:
    """한 번에 읽은 장비 값. robot_state는 드라이버가 준 번호이며 답이 없으면 None이다."""

    alive: bool = False  # 드라이버가 답했거나 관절 값을 보내고 있는지
    robot_state: int = None
    grip: tuple = None  # (움직이는 중, 잡음 신호, 폭 mm). 읽지 못했으면 None
    problem: str = '로봇과 그리퍼 상태를 확인하는 중입니다.'
    at: float = float('-inf')  # 읽은 시각(monotonic 초)

    @property
    def safety(self):
        """RobotState의 안전 상태 이름을 반환한다."""
        return SAFETY.get(self.robot_state, 'UNKNOWN')


def read_rg2(host, port):
    """RG2에 잠깐 연결해 (움직이는 중, 잡음 신호, 폭 mm)를 읽는다. 읽지 못하면 RuntimeError로 알린다."""
    from pymodbus.client import ModbusTcpClient
    client = ModbusTcpClient(host, port=port, timeout=1, retries=0)
    try:
        if not client.connect():
            raise RuntimeError(f'그리퍼(RG2 {host}:{port})에 연결하지 못했습니다.')
        result = client.read_holding_registers(address=258, count=18, slave=65)
        if result.isError() or len(result.registers) != 18:
            raise RuntimeError('그리퍼(RG2) 값을 읽지 못했습니다.')
        status, width = result.registers[10], result.registers[17]
        if status & ~3 or width > 1100:  # pen_real.RG2.read와 같은 기준
            raise RuntimeError(f'그리퍼(RG2)가 오류 상태입니다: 상태 {status:#x}, 폭 {width / 10} mm')
        return bool(status & 1), bool(status & 2), width / 10
    finally:
        client.close()


class DeviceWatch:
    """장비 상태를 별도 스레드에서 주기적으로 읽어 최신 Reading을 들고 있는 객체."""

    def __init__(self, node, settings):
        """드라이버 접속을 만들고 읽기를 시작한다. settings는 robot_server.yaml의 real이다."""
        from dsr_msgs2.srv import GetRobotState
        from rclpy.callback_groups import ReentrantCallbackGroup
        from rclpy.qos import qos_profile_sensor_data
        from sensor_msgs.msg import JointState
        self.settings, self.request = settings, GetRobotState.Request
        group = ReentrantCallbackGroup()
        self.client = node.create_client(
            GetRobotState, settings['driver'] + 'system/get_robot_state', callback_group=group)
        node.create_subscription(JointState, settings['joint_topic'], self.on_joints,
                                 qos_profile_sensor_data, callback_group=group)
        self.joints_at = float('-inf')  # 마지막 관절 값을 받은 시각
        self.pending = None  # 아직 답이 오지 않은 요청. 새 요청을 쌓지 않는다
        self.latest = Reading()
        self.turn = threading.Lock()  # 한 번에 한 곳에서만 읽고, 그동안 로봇 프로그램을 켜지 않는다
        self.busy = False  # 로봇 프로그램이 도는 중인지
        self.closed = threading.Event()
        self.thread = threading.Thread(target=self.loop, daemon=True)
        self.thread.start()

    def on_joints(self, _):
        """관절 값 콜백. 드라이버가 살아 있는 근거로만 쓴다."""
        self.joints_at = time.monotonic()

    def loop(self):
        """닫을 때까지 주기적으로 읽는다."""
        while not self.closed.is_set():
            try:
                self.read()
            except Exception as error:  # 읽기가 멈춰 옛 값이 남지 않게 한다
                self.latest = Reading(problem=f'장비 상태를 읽지 못했습니다: {error}')
            self.closed.wait(self.settings['read_seconds'])

    def current(self):
        """마지막으로 읽은 값을 바로 반환한다. 너무 오래됐으면 모르는 상태를 반환한다."""
        latest = self.latest
        if latest.problem or time.monotonic() - latest.at < 2 * CALL_SECONDS:
            return latest
        return Reading(problem='장비 상태를 새로 읽지 못하고 있습니다.')

    def hold(self, busy):
        """로봇 프로그램을 켜기 전에 True, 끝난 뒤 False로 부른다. 읽는 중이면 끝날 때까지 기다린다."""
        with self.turn:
            self.busy = busy
            if busy:
                self.latest = replace(self.latest, grip=None)  # 도는 동안 옛 그리퍼 값을 쓰지 않는다

    def read(self):
        """장비를 새로 읽어 latest에 넣고 반환한다."""
        with self.turn:
            state = self.robot_state()
            alive = state is not None or time.monotonic() - self.joints_at < CALL_SECONDS
            problem = '' if state is not None else (
                '로봇이 안전 상태 요청에 아직 답하지 않습니다.' if alive
                else '로봇 드라이버가 응답하지 않습니다.')
            grip = None
            if not self.busy:
                try:
                    grip = read_rg2(self.settings['gripper_host'], self.settings['gripper_port'])
                except Exception as error:  # 모듈이 없거나 통신이 끊긴 모든 경우
                    problem = f'{problem} {error}'.strip()
            self.latest = Reading(alive, state, grip, problem, time.monotonic())
            return self.latest

    def robot_state(self):
        """드라이버에 로봇 상태 번호를 물어 반환한다. 답이 없으면 None이다."""
        if self.pending is None:
            if not self.client.service_is_ready():
                return None
            answered = threading.Event()
            future = self.client.call_async(self.request())
            future.add_done_callback(lambda _: answered.set())
            self.pending = future, answered
        future, answered = self.pending
        if not answered.wait(CALL_SECONDS):
            if not self.client.service_is_ready():  # 답할 드라이버가 사라졌다
                self.client.remove_pending_request(future)
                self.pending = None
            return None
        self.pending = None
        result = future.result()
        return result.robot_state if result and result.success else None

    def settled(self):
        """로봇 프로그램이 끝난 뒤 멈춘 상태가 읽힐 때까지 다시 읽어 마지막 Reading을 반환한다."""
        if self.pending:  # 움직이는 동안 물은 것의 답은 마지막 상태로 쓰지 않는다
            self.read()
        end = time.monotonic() + CALL_SECONDS
        while True:
            reading = self.read()
            if (reading.robot_state not in (None, MOVING) and not (
                    reading.grip and reading.grip[0])) or (
                    self.closed.is_set() or time.monotonic() > end):
                return reading
            self.closed.wait(0.1)

    def close(self):
        """읽기를 끝낸다."""
        self.closed.set()
        self.thread.join(2 * CALL_SECONDS)
