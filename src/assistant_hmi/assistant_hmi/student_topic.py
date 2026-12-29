"""지금 로그인한 학생이 바뀌면 작업 관리자가 알 수 있게 ROS 2 토픽으로 알린다.

입력은 학생 번호, 출력은 std_msgs/String이다. 로그인한 학생이 없으면 빈 문자열을 보낸다.
"""
import logging

from .ros_node import latest_only, open_node


class StudentTopic:
    """마지막 값을 남겨 두는 발행기. 나중에 켜진 노드도 지금 학생을 바로 받는다."""

    def __init__(self, topic, config=None):
        """발행기를 만들고, 아직 로그인한 학생이 없다고 알린다."""
        self.node = open_node('assistant_hmi', config)
        from std_msgs.msg import String
        self.message = String
        self.publisher = self.node.create_publisher(String, topic, latest_only())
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
        self.node.context.try_shutdown()
