"""책 위치를 찾는 세 방법을 같은 가상 장면에서 비교해 표로 출력한다.

실행은 run_compare.sh로 한다. 장면은 정해진 순서로 만들어 다시 실행해도 같다. 로봇은 쓰지 않는다.
"""
import sys

import numpy as np

from .book_pose import by_box, find_book
from .virtual_camera import AWAY, COVER, VirtualCamera, add_noise

CASES = {'clear': '가림 없음', 'eraser': '지우개가 가장자리를 가림', 'box': '필통이 모서리를 가림',
         'cut': '영상 밖으로 잘림'}
METHODS = {'pca': 'PCA', 'rectangle': '최소 사각형', 'known': '크기를 아는 사각형'}


def scene(case, view, book, random):
    """한 장면의 (책 x, y, yaw)와 {물건: 자세}를 만든다."""
    yaw = random.uniform(0, np.pi)
    x, y = 0.45 + random.uniform(-.02, .02), random.uniform(-.08, .08)
    if case == 'cut':                         # 책의 한쪽이 영상 밖으로 나가게 둔다.
        x, y = (0.45 + random.choice([-1, 1]) * random.uniform(.12, .15), y) if view == 'close' \
            else (random.uniform(.25, .29), y)
    poses = {'book': (x, y, book['thickness'] / 2, yaw), **{name: (*AWAY, 0) for name in COVER}}
    if case in COVER:
        corner = random.choice([-1, 1], 2) * [book['length'] / 2, book['width'] / 2]
        if case == 'eraser':                  # 모서리가 아니라 변의 중간쯤에 둔다.
            corner = corner * random.permutation([1, random.uniform(0, .6)])
        c, s = np.cos(yaw), np.sin(yaw)
        spot = np.array([x, y]) + np.array([[c, -s], [s, c]]) @ corner
        poses[case] = (*spot, book['thickness'] + COVER[case][2] / 2, random.uniform(0, np.pi))
    return (x, y, yaw), poses


def errors(center, yaw, truth):
    """중심 거리(mm)와 각도 차이(도)를 반환한다. 앞뒤가 바뀐 180도는 같은 것으로 본다."""
    turn = abs((yaw - truth[2] + np.pi / 2) % np.pi - np.pi / 2)
    return np.linalg.norm(center[:2] - truth[:2]) * 1000, np.degrees(turn)


def run(count=12, seed=1):
    """모든 장면을 찍어 {(자세, 상황, 방법): [(거리, 각도, 믿을 수 있는지)]}를 반환한다."""
    random, rows = np.random.default_rng(seed), {}
    with VirtualCamera() as camera:
        book = camera.config['book']
        size = book['length'], book['width'], book['thickness']
        for view in camera.config['views']:
            for case in CASES:
                for _ in range(count):
                    truth, poses = scene(case, view, book, random)
                    camera.place(poses)
                    depth, mask, info = camera.shoot(view)
                    depth, mask = add_noise(depth, mask, info, camera.config['noise'], random)
                    pose = find_book(depth, mask, info, size)
                    rows.setdefault((view, case, 'known'), []).append(
                        (*errors(pose.center, pose.yaw, truth), pose.valid))
                    for method in ('pca', 'rectangle'):
                        found = by_box(depth, mask, info, size, method)
                        rows.setdefault((view, case, method), []).append((*errors(*found, truth), True))
    return rows


def main():
    """비교 결과를 중앙값과 최댓값으로 출력한다. 스스로 거절한 장면은 개수만 센다."""
    rows = run(int(sys.argv[1]) if len(sys.argv) > 1 else 12)
    for view in ('wide', 'close'):
        print(f"\n[{'책상 전체를 보는 자세' if view == 'wide' else '책 위에서 다시 보는 자세'}]")
        for case, title in CASES.items():
            print(title)
            for method, name in METHODS.items():
                values = np.array(rows[view, case, method])
                kept = values[values[:, 2] > 0]
                text = '모두 거절' if not len(kept) else (
                    f'위치 {np.median(kept[:, 0]):5.1f} (최대 {kept[:, 0].max():5.1f}) mm  '
                    f'각도 {np.median(kept[:, 1]):4.1f} (최대 {kept[:, 1].max():4.1f})도')
                print(f'  {name:<11}\t{text}  거절 {len(values) - len(kept)}/{len(values)}')


if __name__ == '__main__':
    main()
