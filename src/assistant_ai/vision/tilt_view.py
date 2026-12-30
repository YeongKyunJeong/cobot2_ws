#!/usr/bin/env python3
"""카메라가 페이지를 똑바로 내려다보는지 각도로 보여 주고 스페이스바로 연속 촬영을 켜고 끈다.

입력: 컬러·depth·렌즈 값 토픽, 촬영 회차 이름. 출력: 화면 창, <회차>_<시각>_tilt<각도>.png, depth/ 폴더의 같은 이름 거리 영상(mm),
사진마다 로봇 관절값·좌표·거리를 적은 <회차>_log.csv.
사진을 외부로 보내지 않으며 로봇을 움직이지 않는다.
"""
import argparse
import time
from datetime import datetime

import cv2
import numpy as np
import yaml

from cloud_view import open_camera
from live import HERE, ROOT
from shot_log import RobotReader, add_row
from assistant_ai.cloud import fit_plane, to_points

WINDOW = 'tilt'


def find_tilt(depth, box, matrix, config):
    """box(x0, y0, x1, y1) 안의 면이 카메라 정면에서 기운 (좌우, 상하) 각도(도)와 거리(m)를 반환한다.

    똑바로 보면 0도다. 거리값이 부족하거나 평평하지 않으면 None이다. 휘어진 면은 box 안의 평균 방향이다.
    """
    mask = np.zeros(depth.shape, bool)
    mask[box[1]:box[3], box[0]:box[2]] = True
    points = to_points(depth, mask, matrix)
    if len(points) < config['min_depth_ratio'] * mask.sum():
        return None
    center, normal, near = fit_plane(points, config)
    if near.mean() < config['min_plane_ratio']:
        return None
    return *np.degrees(np.arctan2(normal[:2], -normal[2])), center[2]


def is_open():
    """창이 열려 있는지 반환한다. 창을 X로 닫으면 OpenCV가 오류를 내므로 닫힌 것으로 본다."""
    try:
        return cv2.getWindowProperty(WINDOW, cv2.WND_PROP_VISIBLE) >= 1
    except cv2.error:
        return False


def main():
    """명령행 진입점. 창이 닫힐 때까지 각도를 보여 준다. 스페이스바는 연속 촬영 시작과 멈춤, q는 종료다."""
    parser = argparse.ArgumentParser(description='카메라 각도 확인과 페이지 촬영')
    parser.add_argument('session', help='촬영 회차 이름. 예: normal')
    parser.add_argument('--interval', type=float, help='촬영 간격(초). 없으면 cloud.yaml의 값')
    args = parser.parse_args()
    session = args.session
    config = yaml.safe_load((HERE / 'cloud.yaml').read_text())
    interval = args.interval or config['shot_interval_seconds']
    folder = ROOT / config['page_dir']
    (folder / 'depth').mkdir(parents=True, exist_ok=True)
    log = folder / f'{session}_log.csv'
    read = open_camera(yaml.safe_load((HERE / 'capture.yaml').read_text())['cameras']['page'], config)
    robot = RobotReader(config)
    cv2.namedWindow(WINDOW, cv2.WINDOW_NORMAL)
    cv2.resizeWindow(WINDOW, 1280, 720)
    shooting, count, last = False, 0, 0.0
    print('카메라 영상을 기다립니다.', flush=True)
    while is_open():
        if frame := read():
            image, depth, matrix = frame
            height, width = depth.shape
            box = width // 4, height // 4, width * 3 // 4, height * 3 // 4
            tilt = find_tilt(depth, box, matrix, config)
            text, color = 'no depth', (0, 0, 255)
            if tilt:
                text = f'left-right {tilt[0]:+.0f}  up-down {tilt[1]:+.0f} deg   {tilt[2] * 100:.0f} cm'
                good = max(map(abs, tilt[:2])) <= config['max_page_tilt']
                color = (0, 255, 0) if good else (0, 200, 255)
            if shooting and time.monotonic() - last >= interval:
                last, now, pose = time.monotonic(), datetime.now(), robot.read()
                angle = f'{np.hypot(*tilt[:2]):.0f}' if tilt else 'none'
                stamp = f'{now:%m%d_%H%M%S_%f}'[:-4]
                path = folder / f'{session}_{stamp}_tilt{angle}.png'
                cv2.imwrite(str(path), image)
                cv2.imwrite(str(folder / 'depth' / path.name), depth)
                add_row(log, now.isoformat(timespec='milliseconds'), path.name, f'depth/{path.name}', pose,
                        depth, tilt, matrix)
                count += 1
                print(f'저장 {count}장 {path.name}', '' if pose else '(로봇 값 없음)', flush=True)
            view = cv2.rectangle(image.copy(), box[:2], box[2:], color, 2)
            for shade, thickness in (((0, 0, 0), 5), (color, 2)):
                cv2.putText(view, text, (20, 40), cv2.FONT_HERSHEY_SIMPLEX, 1, shade, thickness)
            if not robot.ready():
                cv2.putText(view, robot.problem, (20, height - 20), cv2.FONT_HERSHEY_SIMPLEX, 1, (0, 0, 255), 2)
            if shooting:
                cv2.putText(view, f'REC {count}', (20, 90), cv2.FONT_HERSHEY_SIMPLEX, 1.2, (0, 0, 255), 3)
            cv2.imshow(WINDOW, view)
        key = cv2.waitKey(1) & 0xFF
        if key == ord('q'):
            break
        if key == ord(' '):
            shooting = not shooting
            print('촬영 시작' if shooting else f'촬영 멈춤, 모두 {count}장. 기록 {log}', flush=True)


if __name__ == '__main__':
    main()
