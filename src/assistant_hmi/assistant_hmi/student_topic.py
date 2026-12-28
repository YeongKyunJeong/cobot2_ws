"""지금 로그인한 학생이 바뀌면 작업 관리자가 알 수 있게 ROS 2 토픽으로 알린다.

입력은 학생의 임의 번호, 출력은 std_msgs/String이다. 이름과 로그인 아이디는 보내지 않고, 로그인한
학생이 없으면 빈 문자열을 보낸다. 이 PC 안에만 보내며 로봇에는 아무 명령도 하지 않는다.
"""
import logging
import os
from pathlib import Path

# 다른 PC와 이어질 수 있는 ROS 환경변수. 터미널에 설정돼 있어도 이 프로그램에서는 쓰지 않는다.
NETWORK_SETTINGS = ('ROS_DISCOVERY_SERVER', 'ROS_SUPER_CLIENT', 'ROS_STATIC_PEERS',
                    'FASTDDS_BUILTIN_TRANSPORTS', 'FASTDDS_DEFAULT_PROFILES_FILE')
LOCAL_PROFILE = Path(__file__).parents[1] / 'config' / 'ros_local.xml'


def stay_on_this_pc():
    """ROS 통신을 이 PC 안으로 묶는다. rclpy를 시작하기 전에 불러야 한다."""
    for name in NETWORK_SETTINGS:
        os.environ.pop(name, None)
    # LOCALHOST로 두면 랜 주소에도 포트가 열리므로, 127.0.0.1만 쓰는 설정 파일에 맡긴다.
    os.environ['ROS_AUTOMATIC_DISCOVERY_RANGE'] = 'SYSTEM_DEFAULT'
    # 이 설정 파일은 Fast DDS 전용이라 통신 프로그램도 고정한다.
    os.environ['RMW_IMPLEMENTATION'] = 'rmw_fastrtps_cpp'
    os.environ['FASTRTPS_DEFAULT_PROFILES_FILE'] = str(LOCAL_PROFILE)


class StudentTopic:
    """마지막 값을 남겨 두는 발행기. 나중에 켜진 노드도 지금 학생을 바로 받는다."""

    def __init__(self, topic):
        """발행기를 만들고, 아직 로그인한 학생이 없다고 알린다."""
        stay_on_this_pc()
        try:
            import rclpy
            from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
            from std_msgs.msg import String
        except ImportError as error:
            raise SystemExit('ROS 2를 찾을 수 없습니다. /opt/ros/jazzy/setup.bash를 먼저 '
                             '적용하세요.') from error
        self.message = String
        self.context = rclpy.Context()
        # Ctrl+C는 웹 서버가 처리하므로 rclpy가 가로채지 않게 한다.
        rclpy.init(context=self.context,
                   signal_handler_options=rclpy.SignalHandlerOptions.NO)
        self.node = rclpy.create_node('assistant_hmi', context=self.context)
        self.publisher = self.node.create_publisher(String, topic, QoSProfile(
            depth=1, reliability=ReliabilityPolicy.RELIABLE,
            durability=DurabilityPolicy.TRANSIENT_LOCAL))
        self.send(None)

    def send(self, student_id):
        """학생 번호를 보낸다. 없으면 빈 문자열이다. 실패해도 로그인은 막지 않는다."""
        try:
            self.publisher.publish(self.message(data=student_id or ''))
        except Exception:
            logging.exception('로그인한 학생을 ROS로 알리지 못했습니다')

    def close(self):
        """로그인한 학생이 없다고 알리고 노드를 정리한다."""
        self.send(None)
        self.node.destroy_node()
        self.context.try_shutdown()
