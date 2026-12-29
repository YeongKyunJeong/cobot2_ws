#!/usr/bin/env python3
"""D435 화면을 보면서 학습용 사진을 저장한다. 로봇에는 아무 명령도 보내지 않는다.

사용법: python3 scripts/capture_photos.py book        스페이스바: 저장, q 또는 Esc: 끝내기
        python3 scripts/capture_photos.py book --shots 1   화면 없이 한 장만 저장

저장 위치: datasets/이름/color/날짜_시간.png       컬러 사진 (학습용)
           datasets/이름/depth/날짜_시간.png       컬러에 맞춘 깊이, 16비트, mm
"""
import argparse
from pathlib import Path
import re
import time

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
CAMERA = '/camera/camera'  # rs_launch.py의 기본 이름. 팀 bringup의 camera:=true는 /camera다.


def to_array(msg):
    """sensor_msgs/Image를 OpenCV 배열로 바꾼다. 컬러는 BGR 8비트, 깊이는 16비트 mm다."""
    kinds = {'rgb8': (np.uint8, 3), 'bgr8': (np.uint8, 3), '16UC1': (np.uint16, 1)}
    if msg.encoding not in kinds:
        raise ValueError('지원하지 않는 영상 형식: '+msg.encoding)
    kind, channels = kinds[msg.encoding]
    size = np.dtype(kind).itemsize
    image = np.frombuffer(bytes(msg.data), kind).reshape(msg.height, msg.step//size)[:, :msg.width*channels]
    if channels == 1:
        return image.copy()
    image = image.reshape(msg.height, msg.width, 3)
    return (image[:, :, ::-1] if msg.encoding == 'rgb8' else image).copy()


def save(folder, color, depth):
    """컬러와 깊이를 같은 이름으로 저장하고 컬러 경로를 돌려준다. 기존 사진은 덮어쓰지 않는다."""
    import cv2
    name = f'{time.strftime("%Y%m%d_%H%M%S")}_{time.time_ns()//1_000_000 % 1000:03d}.png'
    for kind, image in (('color', color), ('depth', depth)):
        path = folder/kind/name
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() or not cv2.imwrite(str(path), image):
            raise OSError(f'저장 실패: {path}')
    return folder/'color'/name


def main():
    parser = argparse.ArgumentParser(formatter_class=argparse.RawDescriptionHelpFormatter, description=__doc__)
    parser.add_argument('name')
    parser.add_argument('--shots', type=int, default=0, help='화면 없이 이 장수만 저장')
    parser.add_argument('--camera', default=CAMERA)
    args = parser.parse_args()
    if not re.fullmatch(r'[a-z][a-z0-9_]*', args.name):
        parser.error('이름은 영어 소문자, 숫자, _만 사용. 예: book')
    import cv2
    import rclpy
    from message_filters import ApproximateTimeSynchronizer, Subscriber
    from rclpy.qos import qos_profile_sensor_data
    from sensor_msgs.msg import Image
    folder = ROOT/'datasets'/args.name
    latest = {}
    rclpy.init(args=[])
    node = rclpy.create_node('capture_photos')
    topics = [Subscriber(node, Image, args.camera+t, qos_profile=qos_profile_sensor_data)
              for t in ('/color/image_raw', '/aligned_depth_to_color/image_raw')]
    # 컬러와 깊이는 찍힌 시각 차이가 0.05초 이내인 쌍만 쓴다.
    sync = ApproximateTimeSynchronizer(topics, 5, .05)
    sync.registerCallback(lambda c, d: latest.update(pair=(c, d), at=time.monotonic()))
    saved, started = 0, time.monotonic()
    try:
        while True:
            rclpy.spin_once(node, timeout_sec=.05)
            if time.monotonic()-latest.get('at', started) > 10:
                raise SystemExit('카메라 영상이 10초 동안 안 들어옴. 카메라 실행 터미널을 확인하세요')
            if 'pair' not in latest:
                continue
            color, depth = map(to_array, latest['pair'])
            if args.shots:
                if time.monotonic()-started < 2:  # 밝기가 자동으로 맞춰질 시간
                    continue
                key = 32
            else:
                view = cv2.resize(color, None, fx=.75, fy=.75)
                cv2.putText(view, f'SPACE: save  Q: quit  saved {saved}', (12, 30), 0, .8, (0, 255, 0), 2)
                cv2.imshow('D435', view)
                key = cv2.waitKey(1) & 0xff
            if key == 32:
                path = save(folder, color, depth)
                saved += 1
                print(f'{saved}장 저장: {path}  깊이가 잡힌 비율 {np.mean(depth > 0):.0%}', flush=True)
                if args.shots and saved >= args.shots:
                    return
            elif key in (27, ord('q')):
                return
    except KeyboardInterrupt:
        pass
    finally:
        cv2.destroyAllWindows()
        node.destroy_node()
        rclpy.shutdown()
        print(f'끝. 모두 {saved}장')


if __name__ == '__main__':
    main()
