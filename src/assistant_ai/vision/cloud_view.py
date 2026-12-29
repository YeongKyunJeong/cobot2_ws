#!/usr/bin/env python3
"""카메라가 찾은 책을 3D 점으로 바꿔 실제 크기를 재고 화면에 보여 준다.

입력: cloud.yaml, live.yaml, 컬러·depth·렌즈 값 토픽.
출력: 화면 창, 스페이스바를 누르면 컬러(png), depth(png), 렌즈 값(txt), 물건별 3D 점(ply).
로봇을 움직이지 않으며 좌표는 카메라 기준이다.
"""
from datetime import datetime

import cv2
import numpy as np
import rclpy
import yaml
from capture import HERE
from live import ROOT, draw, find_objects
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import CameraInfo, Image
from ultralytics import YOLO

from assistant_ai.cloud import compare_size, measure, save_ply, to_pixels

WINDOW = 'cloud'
RESULT_COLORS = {'ok': (0, 255, 0), 'small': (0, 200, 255), 'big': (0, 0, 255)}


def open_camera(color_topic, config):
    """토픽을 구독한다. 부를 때마다 같은 순간의 (컬러 BGR, depth mm, 렌즈 행렬)이나 None을 주는 함수를 반환한다."""
    rclpy.init()
    node, frames, lens = rclpy.create_node('cloud_view'), {}, []

    def keep(kind, message):
        """촬영 시각별로 영상을 모으고, 메모리가 늘지 않게 최근 10개 시각만 남긴다."""
        stamp = message.header.stamp
        frames.setdefault((stamp.sec, stamp.nanosec), {})[kind] = message
        while len(frames) > 10:
            frames.pop(min(frames))

    for kind, topic in (('color', color_topic), ('depth', config['depth_topic'])):
        node.create_subscription(Image, topic, lambda message, kind=kind: keep(kind, message),
                                 qos_profile_sensor_data)
    node.create_subscription(CameraInfo, config['info_topic'],
                             lambda message: lens.append(message.k) if not lens else None,
                             qos_profile_sensor_data)

    def read():
        """콜백을 처리하고 컬러와 depth가 모두 도착한 가장 최근 시각의 영상을 꺼낸다."""
        rclpy.spin_once(node, timeout_sec=0.02)
        ready = [stamp for stamp, pair in frames.items() if len(pair) == 2]
        if not ready or not lens:
            return None
        pair = frames[max(ready)]
        frames.clear()
        shape = pair['color'].height, pair['color'].width
        color = np.frombuffer(pair['color'].data, np.uint8).reshape(*shape, 3)
        depth = np.frombuffer(pair['depth'].data, np.uint16).reshape(shape)
        return cv2.cvtColor(color, cv2.COLOR_RGB2BGR), depth, np.reshape(lens[0], (3, 3))
    return read


def draw_sizes(view, surfaces, matrix, config):
    """잰 직사각형과 크기(cm), 카메라까지의 거리를 view에 그린다. 재지 못하면 이유를 표시한다."""
    for row, (name, surface, reason) in enumerate(surfaces):
        text, color = f'{name}: {reason}', (0, 0, 255)
        if surface:
            result = compare_size(surface, config['sizes'][name], config['size_tolerance'])
            color = RESULT_COLORS[result]
            text = (f'{name} {surface.kind}: {surface.size[0] * 100:.1f} x {surface.size[1] * 100:.1f} cm  '
                    f'{surface.center[2] * 100:.1f} cm away  {result}')
            corners = to_pixels(surface.corners, matrix).round().astype(np.int32)
            cv2.polylines(view, [corners], True, color, 3)
        for shade, thickness in (((0, 0, 0), 5), (color, 2)):
            cv2.putText(view, text, (20, len(view) - 20 - 35 * row), cv2.FONT_HERSHEY_SIMPLEX, 1, shade,
                        thickness)
    return view


def save(folder, image, depth, matrix, surfaces):
    """나중에 카메라 없이 다시 계산할 수 있게 원본과 3D 점을 folder에 저장한다."""
    folder.mkdir(parents=True, exist_ok=True)
    stem = f'{datetime.now():%m%d_%H%M%S_%f}'
    cv2.imwrite(str(folder / f'{stem}_color.png'), image)
    cv2.imwrite(str(folder / f'{stem}_depth.png'), depth)
    np.savetxt(folder / f'{stem}_lens.txt', matrix)
    for number, (name, surface, _) in enumerate(surfaces):
        if surface:
            save_ply(folder / f'{stem}_{name}_{number}.ply', surface.points)
    print(f'저장 {folder / stem}', flush=True)


def run(read, model, live, config):
    """창이 닫힐 때까지 책의 크기를 재서 보여 준다. 스페이스바는 저장, q는 종료다."""
    cv2.namedWindow(WINDOW, cv2.WINDOW_NORMAL)
    cv2.resizeWindow(WINDOW, 1280, 720)
    last = None
    while cv2.getWindowProperty(WINDOW, cv2.WND_PROP_VISIBLE) >= 1:
        frame = read()
        if frame:
            image, depth, matrix = frame
            objects = [item for item in find_objects(model, image, live)
                       if item[0] in config['sizes']]
            surfaces = [(name, *measure(depth, contour, matrix, config))
                        for name, _, contour in objects]
            last = image, depth, matrix, surfaces
            view = draw(image, objects, live['colors'], 'SPACE save / q quit')
            cv2.imshow(WINDOW, draw_sizes(view, surfaces, matrix, config))
        key = cv2.waitKey(1) & 0xFF
        if key == ord('q'):
            break
        if key == ord(' ') and last:
            save(ROOT / config['save_dir'], *last)


def main():
    """명령행 진입점. 모델을 불러와 한 번 돌려 준비한 뒤 카메라 영상을 기다린다."""
    config, live, capture = (yaml.safe_load((HERE / f'{name}.yaml').read_text())
                             for name in ('cloud', 'live', 'capture'))
    model = YOLO(ROOT / live['weights'])
    find_objects(model, np.zeros((720, 1280, 3), np.uint8), live)
    print('카메라 영상을 기다립니다. 화면이 비어 있으면 카메라 노드가 켜져 있는지 확인하세요.', flush=True)
    try:
        run(open_camera(capture['cameras'][live['camera']], config), model, live, config)
    except KeyboardInterrupt:
        pass
    finally:
        cv2.destroyAllWindows()


if __name__ == '__main__':
    main()
