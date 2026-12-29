"""Gazebo의 물건을 옮기는 별도 프로세스. virtual_camera.py가 켜고 끈다.

Gazebo 파이썬 모듈은 답을 기다리는 동안 파이썬 전체를 멈춘다. 영상을 받는 프로그램에서 함께 쓰면 서로
기다리다 멈추므로 나눈다. 입력은 한 줄에 {이름: [x, y, z, yaw]} JSON 하나, 출력은 한 줄에 ok 또는 fail이다.
"""
import json
import math
import sys

from gz.msgs10.boolean_pb2 import Boolean
from gz.msgs10.pose_v_pb2 import Pose_V
from gz.transport13 import Node


def main(service):
    """입력이 끝날 때까지 물건을 옮기고 결과를 알린다."""
    node = Node()
    for line in sys.stdin:
        request = Pose_V()
        for name, (x, y, z, yaw) in json.loads(line).items():
            pose = request.pose.add(name=name)
            pose.position.x, pose.position.y, pose.position.z = x, y, z
            pose.orientation.w, pose.orientation.z = math.cos(yaw / 2), math.sin(yaw / 2)
        done, reply = node.request(service, request, Pose_V, Boolean, 5000)
        print('ok' if done and reply.data else 'fail', flush=True)


if __name__ == '__main__':
    main(sys.argv[1])
