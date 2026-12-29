#!/usr/bin/env python3
"""카메라 화면을 창에 띄우고 스페이스바를 누를 때마다 사진을 저장한다.

입력: capture.yaml, 카메라 이름(desk/page), 촬영 회차 이름. 출력: 화면 창, <회차>_<번호>.png.
사진을 외부로 보내지 않으며 로봇을 움직이지 않는다.
"""
import argparse
from pathlib import Path

import cv2
import numpy as np
import yaml

HERE = Path(__file__).resolve().parent
WINDOW = 'capture'


def open_webcam(path, config):
    """웹캠을 연다. 부를 때마다 새 사진(BGR 배열)이나 None을 반환하는 함수를 돌려준다."""
    camera = cv2.VideoCapture(path, cv2.CAP_V4L2)
    camera.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*'MJPG'))
    camera.set(cv2.CAP_PROP_FRAME_WIDTH, config['width'])
    camera.set(cv2.CAP_PROP_FRAME_HEIGHT, config['height'])
    camera.set(cv2.CAP_PROP_FPS, config['fps'])
    if not camera.isOpened():
        raise SystemExit(f'웹캠을 열 수 없습니다: {path}')
    return lambda: camera.read()[1]


def open_topic(topic):
    """rgb8 ROS 영상 토픽을 구독한다. 반환하는 함수는 open_webcam과 같다."""
    import rclpy
    from rclpy.qos import qos_profile_sensor_data
    from sensor_msgs.msg import Image
    rclpy.init()
    node, frames = rclpy.create_node('capture'), []
    node.create_subscription(Image, topic, frames.append, qos_profile_sensor_data)

    def read():
        """콜백을 처리하고 새 영상이 있으면 BGR 배열로 바꿔 반환한다."""
        rclpy.spin_once(node, timeout_sec=0.05)
        if not frames:
            return None
        message = frames.pop()
        image = np.frombuffer(message.data, np.uint8)
        return cv2.cvtColor(image.reshape(message.height, message.width, 3), cv2.COLOR_RGB2BGR)
    return read


def draw_guide(image, text):
    """화면에 보여 줄 사본을 만든다. 중심선과 안내 글을 그려 반환하며 원본은 바꾸지 않는다."""
    view = image.copy()
    height, width = view.shape[:2]
    cv2.line(view, (width // 2, 0), (width // 2, height), (0, 255, 255), 1)
    cv2.line(view, (0, height // 2), (width, height // 2), (0, 255, 255), 1)
    for color, thickness in (((0, 0, 0), 5), ((0, 255, 0), 2)):
        cv2.putText(view, text, (20, 40), cv2.FONT_HERSHEY_SIMPLEX, 1, color, thickness)
    return view


def run(read, folder, session):
    """창이 닫힐 때까지 영상을 보여 준다. 스페이스바는 저장, d는 방금 것 삭제, q는 종료다."""
    cv2.namedWindow(WINDOW, cv2.WINDOW_NORMAL)
    cv2.resizeWindow(WINDOW, 1280, 720)
    number = max((int(path.stem.rsplit('_', 1)[1]) for path in folder.glob(f'{session}_*.png')),
                 default=0)
    image, saved = None, []
    while cv2.getWindowProperty(WINDOW, cv2.WND_PROP_VISIBLE) >= 1:
        frame = read()
        image = image if frame is None else frame
        if image is not None:
            cv2.imshow(WINDOW, draw_guide(
                image, f'{session}: {len(saved)} saved   SPACE save / d delete / q quit'))
        key = cv2.waitKey(1) & 0xFF
        if key == ord('q'):
            break
        if key == ord(' ') and image is not None:
            number += 1
            saved.append(folder / f'{session}_{number:04d}.png')
            cv2.imwrite(str(saved[-1]), image)
            print(f'저장 {saved[-1].name}', flush=True)
        if key == ord('d') and saved:
            path = saved.pop()
            path.unlink()
            print(f'삭제 {path.name}', flush=True)
    print(f'종료 · {session} {len(saved)}장 · {folder}')


def main():
    """명령행 진입점. 카메라와 회차 이름을 받아 저장 폴더를 만들고 촬영을 시작한다."""
    config = yaml.safe_load((HERE / 'capture.yaml').read_text())
    parser = argparse.ArgumentParser(description='카메라 화면 확인과 사진 촬영')
    parser.add_argument('camera', choices=config['cameras'], help='desk는 C270, page는 D435i')
    parser.add_argument('session', help='촬영 회차 이름. 예: cover1')
    args = parser.parse_args()
    folder = HERE.parents[2] / config['data_dir']
    folder.mkdir(parents=True, exist_ok=True)
    source = config['cameras'][args.camera]
    try:
        run(open_webcam(source, config) if source.startswith('/dev/') else open_topic(source),
            folder, args.session)
    except KeyboardInterrupt:
        pass
    finally:
        cv2.destroyAllWindows()


if __name__ == '__main__':
    main()
