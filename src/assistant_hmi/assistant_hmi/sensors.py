"""카메라 영상, 거리, 로봇의 관절 각도를 ROS 2로 받는다. 화면이 요청하는 동안에만 구독한다.

입력은 D435i와 두산 드라이버의 토픽, 출력은 최신 값이다. 받기만 하고 아무것도 보내지 않는다.
"""
import math
import time

import numpy as np

FRESH = 2.0          # 이 시간(초) 동안 오지 않은 값은 쓰지 않고, 이만큼 요청이 없으면 구독을 끝낸다.


class Sensors:
    """토픽마다 최신 값 하나만 보관한다. 값은 {이름: (받은 때, 값)}이다."""

    def __init__(self, node, settings):
        """노드와 토픽 이름을 보관한다. 구독은 처음 요청할 때 시작한다."""
        self.node = node
        self.topics = {name: settings[name + '_topic'] for name in ('camera', 'depth', 'lens', 'joint')}
        self.cameras = settings['camera_names']
        self.driver_service = settings['driver_service']
        self.links, self.asked, self.latest, self.count = {}, {}, {}, 0

    def _topic(self, name):
        """받을 토픽의 이름을 반환한다. 카메라의 값은 지금 켜져 있는 카메라의 것이다."""
        if name == 'joint':
            return self.topics[name]
        return f'{self._camera_name() or self.cameras[0]}/{self.topics[name]}'

    def _camera_name(self):
        """영상을 보내고 있는 카메라의 이름을 반환한다. 없으면 None이다."""
        return next((name for name in self.cameras
                     if self.node.count_publishers(f"{name}/{self.topics['camera']}")), None)

    def _get(self, name):
        """최신 값을 반환한다. 최근에 받지 못했으면 None이다. 처음 부르면 구독을 시작한다."""
        self.asked[name] = time.monotonic()
        topic = self._topic(name)
        if name in self.links and self.links[name].topic_name != topic:    # 카메라를 다른 이름으로 다시 켰다.
            self.node.destroy_subscription(self.links.pop(name))
        if name not in self.links:
            from rclpy.qos import qos_profile_sensor_data
            from sensor_msgs.msg import CameraInfo, CompressedImage, Image, JointState
            kind, receive = {'camera': (CompressedImage, self._on_camera), 'depth': (Image, self._on_depth),
                             'lens': (CameraInfo, self._on_lens), 'joint': (JointState, self._on_joints)}[name]
            self.links[name] = self.node.create_subscription(kind, topic, receive, qos_profile_sensor_data)
        at, value = self.latest.get(name, (-FRESH, None))
        return value if time.monotonic() - at < FRESH else None

    def rest(self):
        """요청이 끊긴 구독을 끝낸다. 자주 불러야 한다."""
        for name in list(self.links):
            if time.monotonic() - self.asked[name] > FRESH:
                self.node.destroy_subscription(self.links.pop(name))
                self.latest.pop(name, None)

    def connected(self, name):
        """robot이나 camera가 연결됐는지 반환한다. 구독하거나 부르지 않고 확인한다.

        관절 토픽은 로봇과 연결되기 전에도 나올 수 있어, 로봇은 연결된 뒤에만 생기는 서비스로 확인한다.
        """
        if name == 'robot':
            return self.node.count_services(self.driver_service) > 0
        return self._camera_name() is not None

    def camera(self):
        """최신 컬러 영상을 JPEG로 반환한다."""
        return self._get('camera')

    def pose(self):
        """로봇의 관절 각도(도) 여섯 개를 반환한다."""
        return self._get('joint')

    def shot(self):
        """최신 깊이 한 장을 {number, depth, lens, joints, image(JPEG)}로 반환한다. 깊이가 없으면 None이다."""
        self._get('camera'), self._get('joint')
        lens, depth = self._get('lens'), self._get('depth')
        return depth and lens and {**depth, 'lens': lens}

    def _on_camera(self, message):
        """컬러 영상을 보관한다."""
        self.latest['camera'] = time.monotonic(), bytes(message.data)

    def _on_lens(self, message):
        """초점거리와 중심을 보관한다."""
        fx, _, cx, _, fy, cy, *_ = message.k
        self.latest['lens'] = time.monotonic(), (fx, fy, cx, cy)

    def _on_depth(self, message):
        """깊이(mm)를 그때의 관절 각도, 컬러 영상과 함께 보관한다."""
        if message.encoding not in ('16UC1', 'mono16'):
            return
        self.count += 1
        rows = np.frombuffer(message.data, '>u2' if message.is_bigendian else '<u2').reshape(message.height, -1)
        self.latest['depth'] = time.monotonic(), {
            'number': self.count, 'depth': rows[:, :message.width], 'image': self.latest.get('camera', (0, None))[1],
            'joints': self.latest.get('joint', (0, None))[1]}

    def _on_joints(self, message):
        """관절 각도를 보관한다. 순서가 섞여 올 수 있어 이름으로 찾는다.

        그리퍼까지 묶어 보내는 노드의 값은 늦거나 0일 수 있어 여섯 개만 온 것만 쓴다.
        """
        found = dict(zip(message.name, message.position))
        names = [f'joint_{number}' for number in range(1, 7)]
        if set(found) == set(names):
            self.latest['joint'] = time.monotonic(), [math.degrees(found[name]) for name in names]
