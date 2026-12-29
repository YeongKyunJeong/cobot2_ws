#!/usr/bin/env python3
"""카메라 화면에 찾은 물건의 테두리, 이름, 확신도를 그려 보여 준다. 로봇에는 아무 명령도 보내지 않는다.

사용법: .venv/bin/python scripts/camera_view.py     끝내기: 창에서 q 또는 Esc
이름: math_book 수학책, pen 펜, eraser 지우개, board_eraser 보드 지우개
"""
import argparse
import sys
import time

import cv2
import numpy as np

from capture_photos import CAMERA, ROOT, to_array

sys.path.insert(0, str(ROOT/'src/assistant_grasp'))


def draw(image, found):
    """찾은 물건마다 테두리와 가운데 점, 이름을 그린 사진을 반환한다."""
    from assistant_grasp.segment import COLORS
    view = image.copy()
    for one in found:
        color, mask = COLORS[one.name], np.asarray(one.mask, np.uint8)
        edges = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0]
        cv2.drawContours(view, edges, -1, color, 3)
        rows, columns = np.nonzero(mask)
        if len(rows):
            cv2.drawMarker(view, (int(columns.mean()), int(rows.mean())), color, cv2.MARKER_CROSS, 24, 2)
            place = int(columns.min()), max(int(rows.min())-10, 24)
            for ink, width in (((0, 0, 0), 5), (color, 2)):
                cv2.putText(view, f'{one.name} {one.score:.2f}', place, 0, .9, ink, width)
    if not found:
        cv2.putText(view, 'nothing found', (12, 34), 0, 1, (0, 0, 255), 2)
    return view


def main():
    parser = argparse.ArgumentParser(formatter_class=argparse.RawDescriptionHelpFormatter, description=__doc__)
    parser.add_argument('--camera', default=CAMERA)
    args = parser.parse_args()
    try:
        from assistant_grasp.segment import Segmenter
        finder = Segmenter(threads=2)  # 로봇 드라이버가 느려지지 않게 CPU를 조금만 쓴다.
    except ModuleNotFoundError as error:
        parser.error(f'{error.name}이 없음. python3 대신 .venv/bin/python으로 실행하세요')
    import rclpy
    from rclpy.qos import qos_profile_sensor_data
    from sensor_msgs.msg import Image
    latest, started = {}, time.monotonic()
    rclpy.init(args=[])
    node = rclpy.create_node('camera_view')
    node.create_subscription(Image, args.camera+'/color/image_raw',
                             lambda m: latest.update(image=m, at=time.monotonic()), qos_profile_sensor_data)
    try:
        while True:
            rclpy.spin_once(node, timeout_sec=.05)
            if time.monotonic()-latest.get('at', started) > 10:
                raise SystemExit('카메라 영상이 10초 동안 안 들어옴. 카메라 실행 터미널을 확인하세요')
            if 'image' in latest:
                image = to_array(latest.pop('image'))
                cv2.imshow('camera_view', cv2.resize(draw(image, finder.find(image)), None, fx=.75, fy=.75))
            if cv2.waitKey(1) & 0xff in (27, ord('q')):
                return
    except KeyboardInterrupt:
        pass
    finally:
        cv2.destroyAllWindows()
        node.destroy_node()
        rclpy.try_shutdown()  # Ctrl+C면 이미 끝나 있을 수 있다.


if __name__ == '__main__':
    main()
