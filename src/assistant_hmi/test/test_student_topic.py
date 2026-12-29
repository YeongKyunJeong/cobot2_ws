"""로그인한 학생이 바뀔 때만 알리고, 나중에 켜진 ROS 2 노드도 이 PC 안에서 받는지 시험한다."""
import os
import subprocess
import sys

import pytest

from helpers import PASSWORD, login

DOMAIN = '52'      # HMI 시험용 도메인
SEND = '''
import os, sys
from assistant_hmi.student_topic import StudentTopic
topic = StudentTopic('/test/active_student')
import rclpy
assert rclpy.get_rmw_implementation_identifier() == 'rmw_cyclonedds_cpp'
assert os.environ['ROS_AUTOMATIC_DISCOVERY_RANGE'] == 'LOCALHOST'
assert not {'ROS_DISCOVERY_SERVER', 'ROS_SUPER_CLIENT', 'CYCLONEDDS_URI', 'ROS_STATIC_PEERS'} & set(os.environ)
print('ready', flush=True)
for line in sys.stdin:
    topic.send(line.strip() or None)
topic.close()
'''
RECEIVE = '''
import rclpy
from rclpy.qos import DurabilityPolicy, QoSProfile
from std_msgs.msg import String
rclpy.init()
node = rclpy.create_node('listener')
def show(message):
    print(repr(message.data), flush=True)
keep = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL)
node.create_subscription(String, '/test/active_student', show, keep)
rclpy.spin(node)
'''


def test_only_real_changes_are_announced(env):
    """로그인과 로그아웃을 알리고, 같은 학생이 다시 로그인한 것은 알리지 않는다."""
    client, _, prefix = env
    sent = []
    client.app.state.service.on_student = sent.append
    login(client, prefix + 'a')
    login(client, prefix + 'a')
    assert client.post('/api/login', json={
        'login_id': prefix + 'b', 'password': PASSWORD + 'x'}).status_code == 403
    assert sent == [prefix + 'a']
    login(client, prefix + 'b')
    client.post('/api/logout')
    login(client, prefix + 'a')
    assert sent == [prefix + 'a', prefix + 'b', None, prefix + 'a']


def test_late_node_hears_current_student():
    """공유 서버가 설정된 터미널에서 켜도 이 PC 안에만 보내고, 나중에 켠 노드도 지금 값을 받는다."""
    pytest.importorskip('rclpy')
    local = {**os.environ, 'ROS_DOMAIN_ID': DOMAIN, 'ROS_AUTOMATIC_DISCOVERY_RANGE': 'LOCALHOST',
             'RMW_IMPLEMENTATION': 'rmw_cyclonedds_cpp'}
    for name in ('ROS_DISCOVERY_SERVER', 'ROS_SUPER_CLIENT', 'ROS_LOCALHOST_ONLY',
                 'CYCLONEDDS_URI', 'ROS_STATIC_PEERS'):
        local.pop(name, None)
    # 192.0.2.1은 아무도 쓰지 않는 문서용 주소다.
    shared = {**local, 'ROS_DISCOVERY_SERVER': '192.0.2.1:11811', 'ROS_SUPER_CLIENT': 'TRUE',
              'RMW_IMPLEMENTATION': 'rmw_fastrtps_cpp', 'ROS_AUTOMATIC_DISCOVERY_RANGE': 'SUBNET',
              'ROS_STATIC_PEERS': '192.0.2.2', 'CYCLONEDDS_URI': 'file:///missing.xml'}
    pipes = {'stdin': subprocess.PIPE, 'stdout': subprocess.PIPE, 'text': True}
    sender = subprocess.Popen([sys.executable, '-c', SEND], env=shared, **pipes)
    listener = None
    try:
        assert sender.stdout.readline() == 'ready\n'
        sender.stdin.write('student-1\n')
        sender.stdin.flush()
        listener = subprocess.Popen(['timeout', '20', sys.executable, '-c', RECEIVE], env=local, **pipes)
        assert listener.stdout.readline() == "'student-1'\n"
        sender.stdin.write('\n')
        sender.stdin.flush()
        assert listener.stdout.readline() == "''\n"
    finally:
        sender.stdin.close()
        sender.wait(10)
        if listener:
            listener.terminate()
            listener.wait(10)
