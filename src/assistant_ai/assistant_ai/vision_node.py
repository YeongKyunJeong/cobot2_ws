"""손목 카메라로 물건을 찾아 ai/observe 요청에 답하는 노드. GPU를 사용하며 로봇을 움직이지 않는다.

입력: 컬러·depth·렌즈 값 토픽, ai/observe 목표. 출력: 물건의 종류와 카메라 기준 좌표(Scene), 지금 상태(ai/state/vision).
사진을 저장하거나 외부로 보내지 않는다.
"""
import threading
import time
import uuid
from pathlib import Path

import cv2
import numpy as np
import rclpy
import yaml
from ament_index_python.packages import get_package_share_directory
from assistant_interfaces.action import Observe
from assistant_interfaces.msg import Scene
from rclpy.action import ActionServer, CancelResponse
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import ExternalShutdownException, MultiThreadedExecutor
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import CameraInfo, Image
from ultralytics import YOLO

from .detect import find_objects
from .smooth import Smoother
from .status import Status
from .vision import fill_scene

PURPOSES = ('LOCATE', 'INVENTORY', 'VERIFY')


class VisionNode(Node):
    """카메라의 최근 영상을 들고 있다가 관측 요청이 오면 새로 찍힌 영상 여러 장으로 답하는 노드."""

    def __init__(self):
        """설정과 모델을 읽고 카메라와 액션을 연다. 누락된 설정이 있으면 예외가 난다."""
        super().__init__('vision_worker', automatically_declare_parameters_from_overrides=True)
        self.status = Status(self, 'vision')
        share = Path(get_package_share_directory('assistant_ai'))
        self.config = {'point_pixels': self.value('point_pixels')}
        for name in ('live', 'cloud'):
            self.config.update(yaml.safe_load((share / f'vision/{name}.yaml').read_text()))
        self.places = {tuple(key.split('.')): item.value for key, item in
                       self.get_parameters_by_prefix('places').items()}
        self.model = YOLO(share / 'models/study_items.pt')
        find_objects(self.model, np.zeros((720, 1280, 3), np.uint8), self.config)
        self.frames, self.lens, self.fresh = {}, None, threading.Condition()
        self.working = threading.Lock()  # 모델은 한 번에 한 요청만 쓴다
        group = ReentrantCallbackGroup()
        for kind, topic in (('color', self.value('color_topic')),
                            ('depth', self.config['depth_topic'])):
            self.create_subscription(
                Image, topic, lambda message, kind=kind: self.keep(kind, message),
                qos_profile_sensor_data, callback_group=group)
        self.create_subscription(CameraInfo, self.config['info_topic'], self.on_lens,
                                 qos_profile_sensor_data, callback_group=group)
        self.server = ActionServer(
            self, Observe, self.value('observe_action'), self.on_observe, callback_group=group,
            cancel_callback=lambda goal: CancelResponse.ACCEPT)
        self.seen, self.lost = float('-inf'), self.value('camera_lost_seconds')
        self.status.ready(lambda: {
            'detector_ready': True, 'camera_ready': time.monotonic() - self.seen <= self.lost})
        self.get_logger().info('관측 요청을 받을 준비가 됐습니다.')

    def value(self, name):
        """ai.yaml에 적힌 값을 반환한다."""
        return self.get_parameter(name).value

    # 카메라 ----------------------------------------------------------------

    def on_lens(self, message):
        """렌즈 값 콜백. 픽셀을 좌표로 바꿀 때 쓰는 3x3 행렬을 기억한다."""
        self.lens = np.reshape(message.k, (3, 3))

    def keep(self, kind, message):
        """영상 콜백. 촬영 시각이 같은 컬러와 depth를 짝지어 최근 10개 시각만 남긴다."""
        stamp, self.seen = message.header.stamp, time.monotonic()
        with self.fresh:
            self.frames.setdefault(stamp.sec * 10**9 + stamp.nanosec, {})[kind] = message
            while len(self.frames) > 10:
                self.frames.pop(min(self.frames))
            self.fresh.notify_all()

    def next_frame(self, after, deadline, handle):
        """after(ns)보다 늦게 찍힌 가장 새 영상을 기다려 (시각, 짝)을 반환한다. 늦거나 취소되면 None이다."""
        with self.fresh:
            while time.monotonic() < deadline and not handle.is_cancel_requested:
                ready = [stamp for stamp, pair in self.frames.items()
                         if len(pair) == 2 and stamp > after]
                if ready and self.lens is not None:
                    return max(ready), self.frames[max(ready)]
                self.fresh.wait(0.1)
        return None

    # 관측 ------------------------------------------------------------------

    def on_observe(self, handle):
        """관측 목표 콜백. 결과 코드가 OK가 아니면 목표를 실패로 끝낸다."""
        goal = handle.request
        scene = Scene(task_id=goal.task_id, step_id=goal.step_id, zone_id=goal.zone_id,
                      observation_id=str(uuid.uuid4()), occupancy='UNKNOWN', book_state='UNKNOWN',
                      board_state='UNKNOWN', verification='UNKNOWN', code='OK')
        if goal.purpose not in PURPOSES or not goal.class_ids:
            scene.code, scene.detail = 'NOT_IMPLEMENTED', '물건 찾기 요청만 처리합니다.'
        else:
            handle.publish_feedback(Observe.Feedback(stage='OBSERVING'))
            with self.working, self.status.doing('DETECTING', goal, target=', '.join(goal.class_ids)):
                self.look(handle, scene)
        if handle.is_cancel_requested:
            scene.code, scene.detail = 'CANCELED', '관측을 취소했습니다.'
            handle.canceled()
        elif scene.code == 'OK':
            handle.succeed()
        else:
            handle.abort()
        self.get_logger().info(f'{goal.purpose} {goal.zone_id} {list(goal.class_ids)} → {scene.code} '
                               f'{[item.object_id for item in scene.objects]}')
        return Observe.Result(scene=scene)

    def look(self, handle, scene):
        """요청한 시각 뒤에 찍힌 영상 여러 장에서 물건을 찾아 scene을 채운다."""
        goal, smoother = handle.request, Smoother(self.config)
        # not_before와 같은 시각의 영상은 써도 되므로 1 ns 앞부터 찾는다.
        stamp = goal.not_before.sec * 10**9 + goal.not_before.nanosec - 1
        if stamp < 0:
            stamp = self.get_clock().now().nanoseconds
        deadline = time.monotonic() + self.value('camera_timeout_seconds')
        for _ in range(self.config['history_frames']):
            frame = self.next_frame(stamp, deadline, handle)
            if frame is None:
                scene.code, scene.detail = 'CAMERA_UNAVAILABLE', '새 카메라 영상이 오지 않습니다.'
                return
            stamp, pair = frame
            shape = pair['color'].height, pair['color'].width
            color = np.frombuffer(pair['color'].data, np.uint8).reshape(*shape, 3)
            objects = smoother.update(find_objects(
                self.model, cv2.cvtColor(color, cv2.COLOR_RGB2BGR), self.config))
        scene.header = pair['color'].header
        depth = np.frombuffer(pair['depth'].data, np.uint16).reshape(shape)
        fill_scene(scene, goal, objects, depth, self.lens, self.places, self.config)


def main():
    """vision_node 실행 진입점. 영상을 받는 동안 관측할 수 있게 여러 스레드로 처리한다."""
    rclpy.init()
    try:
        executor = MultiThreadedExecutor()
        executor.add_node(VisionNode())
        executor.spin()
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        rclpy.try_shutdown()


if __name__ == '__main__':
    main()
