"""Gazebo의 가상 깊이 카메라로 책상 위 책을 찍는다. 로봇과 실제 카메라는 쓰지 않는다.

입력은 책과 가리는 물건의 자세, 출력은 깊이(m)·책 마스크·카메라 정보다. 마스크는 Gazebo가 아는 정답을
쓰므로 AI의 세그멘테이션이 생기면 그 자리에 넣는다. add_noise로 D435 수준의 오차를 더한다.
"""
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import cv2
import numpy as np
import yaml

from .book_pose import Camera

CONFIG = Path(__file__).parents[1] / 'config' / 'book.yaml'
WORLD, BOOK_LABEL = 'grasp_view', 10
COVER = {'eraser': (0.06, 0.03, 0.015), 'box': (0.14, 0.10, 0.05)}   # 책을 가리는 물건의 크기(m)
AWAY = (0, 0, -2)                                                    # 쓰지 않는 물건을 치워 두는 곳


def load_config():
    """설정 YAML을 읽어 반환한다."""
    return yaml.safe_load(CONFIG.read_text(encoding='utf-8'))


def camera_of(config, view):
    """설정의 한 자세에 놓인 카메라 정보를 만든다."""
    c, pose = config['camera'], config['views'][view]
    focal = c['width'] / 2 / np.tan(np.radians(c['fov_deg']) / 2)
    pitch = np.radians(pose['pitch_deg'])
    forward = np.array([np.cos(pitch), 0, -np.sin(pitch)])
    right = np.array([0, -1., 0])
    return Camera(focal, focal, c['width'] / 2, c['height'] / 2,
                  np.c_[right, np.cross(forward, right), forward], np.array(pose['position'], float))


def world_sdf(config):
    """책상, 책, 가리는 물건, 두 카메라가 있는 Gazebo 세계를 SDF 글로 만든다."""
    def box(name, size, pose, color, label):
        """색과 구분 번호가 있는 상자 모델을 만든다."""
        size = ' '.join(map(str, size))
        return f'''<model name="{name}"><static>true</static><pose>{pose}</pose><link name="link">
          <visual name="look"><geometry><box><size>{size}</size></box></geometry>
          <material><ambient>{color} 1</ambient><diffuse>{color} 1</diffuse></material>
          <plugin filename="gz-sim-label-system" name="gz::sim::systems::Label"><label>{label}</label></plugin>
          </visual></link></model>'''

    def cameras(name, view):
        """같은 자리에서 깊이와 물체 번호를 찍는 카메라 한 쌍을 만든다."""
        c, x = config['camera'], config['views'][view]
        lens = (f'<horizontal_fov>{np.radians(c["fov_deg"])}</horizontal_fov><image><width>{c["width"]}</width>'
                f'<height>{c["height"]}</height></image><clip><near>0.1</near><far>5</far></clip>')
        pose = ' '.join(map(str, x['position'])) + f' 0 {np.radians(x["pitch_deg"])} 0'
        return f'''<model name="{name}"><static>true</static><pose>{pose}</pose><link name="link">
          <sensor name="depth" type="depth_camera"><topic>{name}/depth</topic><update_rate>10</update_rate>
            <always_on>1</always_on><camera>{lens.replace('</image>', '<format>R_FLOAT32</format></image>')}</camera></sensor>
          <sensor name="label" type="segmentation"><topic>{name}/label</topic><update_rate>10</update_rate>
            <always_on>1</always_on><camera><segmentation_type>semantic</segmentation_type>{lens}</camera></sensor>
          </link></model>'''
    book, desk = config['book'], config['desk']
    models = [box('desk', (*desk['size'], 0.04), f"{desk['center'][0]} {desk['center'][1]} {desk['z'] - 0.02} 0 0 0",
                  '.75 .72 .65', 1),
              box('book', (book['length'], book['width'], book['thickness']), '0 0 -2 0 0 0', '.2 .35 .7', BOOK_LABEL)]
    models += [box(name, size, '0 0 -2 0 0 0', '.8 .3 .3', 20) for name, size in COVER.items()]
    models += [cameras(view, view) for view in config['views']]
    return f'''<?xml version="1.0"?><sdf version="1.9"><world name="{WORLD}">
      <physics name="fast" type="ignored"><max_step_size>0.01</max_step_size></physics>
      <plugin filename="gz-sim-physics-system" name="gz::sim::systems::Physics"/>
      <plugin filename="gz-sim-user-commands-system" name="gz::sim::systems::UserCommands"/>
      <plugin filename="gz-sim-sensors-system" name="gz::sim::systems::Sensors"><render_engine>ogre2</render_engine></plugin>
      <light type="directional" name="sun"><pose>0 0 3 0 0 0</pose><direction>-.3 .2 -1</direction></light>
      {''.join(models)}</world></sdf>'''


class VirtualCamera:
    """Gazebo를 창 없이 켜고 끈다. with 문으로 쓴다."""

    def __init__(self, config=None):
        """설정을 읽는다. Gazebo는 with에 들어갈 때 켠다."""
        self.config, self.frames, self.lock = config or load_config(), {}, threading.Condition()

    def __enter__(self):
        """이 프로그램만 쓰는 이름으로 Gazebo를 켜고 첫 영상을 기다린다."""
        os.environ.update(GZ_IP='127.0.0.1', GZ_PARTITION=f'assistant_grasp_{os.getpid()}')
        from gz.msgs10.image_pb2 import Image
        from gz.transport13 import Node
        self.folder = tempfile.TemporaryDirectory()
        world = Path(self.folder.name) / 'world.sdf'
        world.write_text(world_sdf(self.config), encoding='utf-8')
        self.log = open(Path(self.folder.name) / 'gz.log', 'w+', encoding='utf-8')
        self.process = subprocess.Popen(['gz', 'sim', '-s', '-r', '--headless-rendering', str(world)],
                                        stdout=self.log, stderr=subprocess.STDOUT, start_new_session=True)
        self.mover = subprocess.Popen(
            [sys.executable, '-m', 'assistant_grasp.mover', f'/world/{WORLD}/set_pose_vector'],
            cwd=CONFIG.parents[1], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.node = Node()
        for view in self.config['views']:
            for kind, topic in (('depth', 'depth'), ('label', 'label/labels_map')):
                self.node.subscribe(Image, f'/{view}/{topic}', lambda m, key=(view, kind): self._keep(key, m))
        try:
            self._wait(0, time.time() + 40)
        except TimeoutError:
            self.log.seek(0)
            text = self.log.read()[-1500:]
            self.__exit__()
            raise RuntimeError(f'Gazebo 카메라가 켜지지 않았습니다\n{text}') from None
        return self

    def __exit__(self, *_):
        """켜 둔 Gazebo와 옮기는 프로세스만 끈다."""
        self.mover.stdin.close()
        self.mover.wait(10)
        os.killpg(self.process.pid, signal.SIGTERM)
        try:
            self.process.wait(10)
        except subprocess.TimeoutExpired:
            os.killpg(self.process.pid, signal.SIGKILL)
            self.process.wait(10)
        self.log.close()
        self.folder.cleanup()

    def _keep(self, key, message):
        """가장 최근 영상과 촬영 시각(시뮬레이션 초)을 보관한다."""
        stamp = message.header.stamp.sec + message.header.stamp.nsec * 1e-9
        if key[1] == 'depth':
            image = np.frombuffer(message.data, np.float32).reshape(message.height, message.width)
        else:
            image = np.frombuffer(message.data, np.uint8).reshape(message.height, message.width, -1)[..., 0]
        with self.lock:
            self.frames[key] = stamp, image
            self.lock.notify_all()

    def _wait(self, after, deadline):
        """모든 카메라가 정한 시각 뒤에 찍은 영상을 줄 때까지 기다린다."""
        count = 2 * len(self.config['views'])
        with self.lock:
            while len(self.frames) < count or min(stamp for stamp, _ in self.frames.values()) <= after:
                if not self.lock.wait(timeout=max(0, deadline - time.time())):
                    raise TimeoutError('가상 카메라의 영상이 오지 않습니다')

    def place(self, poses):
        """{이름: (x, y, z, yaw)}로 물건을 옮기고 새 영상이 올 때까지 기다린다."""
        numbers = {name: [float(value) for value in pose] for name, pose in poses.items()}
        self.mover.stdin.write(json.dumps(numbers) + '\n')
        self.mover.stdin.flush()
        if self.mover.stdout.readline().strip() != 'ok':
            raise RuntimeError('Gazebo에서 물건을 옮기지 못했습니다')
        with self.lock:
            now = max(stamp for stamp, _ in self.frames.values())
        self._wait(now + 0.15, time.time() + 10)   # 옮기는 중에 찍힌 영상을 건너뛴다.

    def shoot(self, view):
        """한 자세의 (깊이, 책 마스크, 카메라)를 반환한다."""
        with self.lock:
            depth, label = self.frames[view, 'depth'][1].copy(), self.frames[view, 'label'][1]
        depth[~np.isfinite(depth)] = 0
        return depth, label == BOOK_LABEL, camera_of(self.config, view)


def add_noise(depth, mask, camera, noise, random):
    """깊이에 거리의 제곱에 비례하는 얼룩 오차와 빈 곳을, 마스크 경계에 흔들림을 더한다."""
    def smooth(sigma):
        """이웃끼리 비슷한 값을 가지는 표준편차 1의 잡음 그림을 만든다."""
        image = cv2.GaussianBlur(random.standard_normal(depth.shape).astype(np.float32), (0, 0), sigma)
        return image / image.std()
    wrong = noise['subpixel'] * depth ** 2 / (camera.fx / 2 * noise['baseline'])
    noisy = depth + wrong * smooth(4)
    holes = smooth(5)
    noisy[holes > np.quantile(holes, 1 - noise['hole_rate'])] = 0
    height, width = depth.shape
    shift = noise['mask_pixels'] * np.stack([smooth(12), smooth(12)])
    grid = np.mgrid[:height, :width].astype(np.float32)
    moved = cv2.remap(mask.astype(np.uint8), (grid[1] + shift[0]).astype(np.float32),
                      (grid[0] + shift[1]).astype(np.float32), cv2.INTER_NEAREST)
    return noisy, moved > 0
