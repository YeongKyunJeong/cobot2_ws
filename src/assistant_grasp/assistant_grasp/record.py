"""D435i 영상과 그 순간의 로봇 자세, 그리퍼 폭을 함께 저장한다.

한 장마다 색상(번호.png), 깊이 여러 장(번호.npz, mm), 상태(번호.json)를 records/<날짜>_<장면>에 남긴다.
"""
import json
import time
from pathlib import Path

import cv2
import numpy as np
import yaml

from assistant_hmi.arm import reading

ROOT = Path(__file__).parents[1]
CONFIG = ROOT / 'config' / 'capture.yaml'
NAMES = [f'joint_{number}' for number in range(1, 7)]


def load_config():
    """설정 YAML을 읽어 반환한다."""
    return yaml.safe_load(CONFIG.read_text(encoding='utf-8'))


def read_gripper(config):
    """RG2의 상태를 읽는다. 연결되지 않으면 None이며, 촬영은 폭 없이 계속할 수 있다."""
    from pymodbus.client import ModbusTcpClient
    client = ModbusTcpClient(config['host'], port=config['port'], timeout=1, retries=0)
    try:
        if not client.connect():
            return None
        result = client.read_holding_registers(address=258, count=18, slave=65)
        if result.isError() or len(result.registers) != 18:
            return None
        r = [value - 65536 if value >= 32768 else value for value in result.registers]
        return {'width_mm': r[17] / 10, 'raw_width_mm': r[9] / 10, 'finger_offset_mm': r[0] / 10,
                'busy': bool(r[10] & 1), 'gripped': bool(r[10] & 2), 'status': r[10:17]}
    except Exception:   # 그리퍼를 못 읽는다고 촬영까지 멈추지 않는다.
        return None
    finally:
        client.close()


class Recorder:
    """카메라와 관절 토픽을 받아 한 장씩 저장한다."""

    def __init__(self, node, scene, config=None, folder=None):
        """토픽을 구독하고 저장할 폴더를 정한다."""
        from cv_bridge import CvBridge
        from sensor_msgs.msg import CameraInfo, Image, JointState
        self.node, self.scene, self.config = node, scene, config or load_config()
        self.folder = Path(folder or ROOT / 'records' / f'{time.strftime("%m%d_%H%M%S")}_{scene}')
        self.bridge, self.color, self.info, self.depths, self.joints = CvBridge(), None, None, [], []
        for kind, name, keep in ((Image, 'color', self._color), (Image, 'depth', self._depth),
                                 (CameraInfo, 'info', self._info), (JointState, 'joints', self._joints)):
            # 기본 방식(reliable)은 빠진 조각을 다시 받는다. 센서용 방식으로는 큰 깊이 영상이 자주 빠졌다.
            node.create_subscription(kind, self.config['topics'][name], keep, 10)

    def _color(self, message):
        """가장 최근 색상 영상을 보관한다."""
        self.color = message

    def _info(self, message):
        """카메라의 내부 값을 보관한다."""
        self.info = message

    def _depth(self, message):
        """깊이 영상을 모은다."""
        if len(self.depths) < self.config['depth_frames']:    # 기다리는 동안 메모리가 늘지 않게 한다.
            self.depths.append(message)

    def _joints(self, message):
        """관절 각도를 이름에 맞춰 J1~J6 순서의 도 단위로 모은다."""
        found = dict(zip(message.name, message.position))
        if all(name in found for name in NAMES):
            self.joints.append(np.degrees([found[name] for name in NAMES]))

    def missing(self):
        """아직 한 번도 들어오지 않은 값의 이름을 반환한다."""
        return [name for name, got in (('색상', self.color), ('카메라 정보', self.info), ('관절', self.joints),
                                       ('깊이', self.depths)) if not got]

    def shoot(self, note='', seconds=10, asked=None):
        """지금부터 새로 들어온 영상으로 한 장을 저장하고 파일 경로를 반환한다.

        asked는 드라이버에 직접 물어본 관절 각도다. 토픽으로 온 값과 다르면 옛 값일 수 있어 저장하지 않는다.
        """
        import rclpy
        self.color, self.info, self.depths, self.joints = None, None, [], []
        need, deadline = self.config['depth_frames'], time.time() + seconds
        while not (self.color and self.info and self.joints and len(self.depths) >= need):
            if time.time() > deadline:
                missing = [name for name, ok in (('색상', self.color), ('카메라 정보', self.info), ('관절', self.joints),
                                                 ('깊이', len(self.depths) >= need)) if not ok]
                raise TimeoutError(f'{", ".join(missing)} 토픽이 오지 않습니다. 드라이버와 도메인을 확인하세요')
            rclpy.spin_once(self.node, timeout_sec=0.1)
        joints = np.array(self.joints)
        moved = float(np.ptp(joints, axis=0).max())
        if moved > self.config['still_deg']:
            raise ValueError(f'찍는 동안 로봇이 {moved:.2f}도 움직였습니다. 멈춘 뒤 다시 찍으세요')
        if asked is not None and np.abs(joints.mean(0) - asked).max() > 0.5:
            raise ValueError('들어온 관절 값이 로봇의 현재 값과 다릅니다. r로 다시 연결하세요')
        depth = np.stack([self.bridge.imgmsg_to_cv2(m, 'passthrough') for m in self.depths[:need]])
        if depth.dtype != np.uint16:                  # 실수(m)로 오는 카메라도 mm로 맞춘다.
            depth = np.nan_to_num(depth * 1000, posinf=0, neginf=0).astype(np.uint16)
        self.folder.mkdir(parents=True, exist_ok=True)
        path = self.folder / f'{len(list(self.folder.glob("*.json"))):03d}.json'
        cv2.imwrite(str(path.with_suffix('.png')), self.bridge.imgmsg_to_cv2(self.color, 'bgr8'))
        np.savez_compressed(path.with_suffix('.npz'), depth_mm=depth)
        middle = joints.mean(0)
        path.write_text(json.dumps({
            'scene': self.scene, 'note': note, 'saved': time.strftime('%Y-%m-%d %H:%M:%S'),
            'joints_deg': middle.round(4).tolist(),
            'tcp_mm_deg': np.round(reading(np.radians(middle))[6:], 3).tolist(),   # 관절로 계산한 값
            'gripper': read_gripper(self.config['gripper']),
            'camera': {'width': self.info.width, 'height': self.info.height, 'k': list(self.info.k),
                       'd': list(self.info.d), 'frame': self.color.header.frame_id},
        }, ensure_ascii=False, indent=1), encoding='utf-8')
        filled = (depth[0] > 0).mean() * 100
        print(f'저장 {path.name}: 깊이가 있는 곳 {filled:.0f}%, 관절 {middle.round(1).tolist()}')
        return path
