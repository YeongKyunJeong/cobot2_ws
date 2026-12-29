"""펼친 책에서 채점할 페이지를 골라 카메라가 훑을 시작점과 끝점을 구한다. 카메라와 ROS를 사용하지 않는다.

좌표는 책 전체를 찍은 순간의 카메라 광학 좌표계이며 단위는 m다(x 오른쪽, y 아래, z 앞).
"""
from collections import namedtuple

import numpy as np

from .cloud import compare_size, measure

# start, end: 카메라가 바라볼 종이 위의 점, normal: 종이에서 카메라 쪽을 보는 방향, up: 페이지의 위쪽 방향
Scan = namedtuple('Scan', 'start end normal up')


def find_scan(depth, contour, matrix, side, config):
    """side('left'나 'right', 문제 푸는 사람 기준) 페이지의 (Scan, 빈 글자)나 (None, 못 구한 이유)를 반환한다.

    사람은 늘 같은 쪽에 앉으므로 책이 옮겨지거나 조금 돌아가도 위아래는 page_up으로 정한다.
    """
    if contour.min() <= 1 or (contour.max(axis=0) >= np.subtract(depth.shape[::-1], 2)).any():
        return None, 'cut'
    surface, reason = measure(depth, contour, matrix, config)
    if surface is None:
        return None, reason
    if surface.kind != 'cover' or compare_size(surface, config['open_book'], config['size_tolerance']) != 'ok':
        return None, 'not open'
    # 펼친 책은 가로가 길어서 짧은 변이 페이지의 위아래 방향이다.
    up = min(np.diff(surface.corners[:3], axis=0), key=np.linalg.norm)
    up = up / np.linalg.norm(up)
    toward = up @ [*config['page_up'], 0]
    if abs(toward) < np.cos(np.radians(config['max_book_turn'])):
        return None, 'turned'
    up = up * np.sign(toward)
    right = np.cross(up, surface.normal)
    width, height = config['open_book']
    center = surface.corners.mean(axis=0) + right * width / 4 * {'left': -1, 'right': 1}[side]
    half = up * (height / 2 - config['scan_inset'])
    return Scan(center + half, center - half, surface.normal, up), ''
