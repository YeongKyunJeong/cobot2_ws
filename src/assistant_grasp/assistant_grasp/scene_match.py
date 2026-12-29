"""체커보드 없이, 고정된 물건의 무늬와 깊이로 손목에 붙은 카메라의 위치를 구한다. 로봇에는 접근하지 않는다.

여러 자세에서 같은 무늬를 찾고, 한 사진의 점을 깊이로 3차원으로 바꾼 뒤 다른 사진에 다시 그려 본다.
그린 위치가 실제 무늬와 가장 잘 맞는 카메라 위치를 고른다. 길이는 mm다.
"""
from itertools import combinations

import cv2
import numpy as np
from scipy.optimize import least_squares

MIN_MATCH = 25    # 두 사진을 이어 쓸 최소 무늬 수
KEEP = 60         # 두 사진에서 쓰는 최대 무늬 수. 겹침이 큰 사진만 결과를 끌고 가지 않게 한다.


def pose_of(values):
    """[회전 벡터 3개, 위치 3개]를 4×4 자세로 바꾼다."""
    result = np.eye(4)
    result[:3, :3], result[:3, 3] = cv2.Rodrigues(np.asarray(values[:3], float))[0], values[3:]
    return result


def find_marks(image, depth, lens, spread):
    """사진의 무늬마다 (특징, 픽셀, 3차원 위치)를 반환한다. 깊이가 없거나 흔들리는 곳은 뺀다."""
    points, words = cv2.SIFT_create(3000).detectAndCompute(cv2.cvtColor(image, cv2.COLOR_BGR2GRAY), None)
    if words is None:
        return np.zeros((0, 128), np.float32), np.zeros((0, 2)), np.zeros((0, 3))
    pixels = np.array([point.pt for point in points])
    steady = np.ma.median(np.ma.masked_equal(depth, 0), axis=0).filled(0)
    column, row = np.clip(pixels.round().astype(int), 0, np.array(steady.shape[::-1]) - 1).T
    distance = steady[row, column]
    seen = (depth[:, row, column] > 0).mean(0) > .7
    flat = cv2.undistortPoints(pixels[:, None], lens, spread)[:, 0]
    keep = seen & (distance > 0)
    return words[keep], pixels[keep], (np.c_[flat, np.ones(len(flat))] * distance[:, None])[keep]


def match(first, second, lens, spread):
    """두 사진에서 같은 무늬의 (첫 사진 번호, 둘째 사진 번호)를 찾는다. 모자라면 None이다."""
    if min(len(first[0]), len(second[0])) < MIN_MATCH:
        return None
    pairs = cv2.BFMatcher().knnMatch(first[0], second[0], k=2)
    good = np.array([(a.queryIdx, a.trainIdx) for a, b in pairs if a.distance < .75 * b.distance])
    if len(good) < MIN_MATCH:
        return None
    ok, _, _, inside = cv2.solvePnPRansac(first[2][good[:, 0]], second[1][good[:, 1]], lens, spread,
                                          reprojectionError=4, iterationsCount=500)
    if not ok or inside is None or len(inside) < MIN_MATCH:
        return None
    good = good[inside[:, 0]]
    return good[np.linspace(0, len(good) - 1, min(KEEP, len(good))).astype(int)]


def solve_scene(wrists, shots, guess):
    """손목 자세들과 [(사진, 깊이들, 렌즈, 왜곡)]으로 카메라 위치를 구한다.

    guess는 {position: 위치 mm, turn: 회전 벡터(도)}인 대략의 카메라 위치다. 반환값은 (카메라 자세, 정보)다. 정보에는 무늬가 어긋난 픽셀, 같은 점이 흩어진 mm, 책상 높이가 있다.
    """
    marks = [find_marks(*shot) for shot in shots]
    links = []
    for i, j in combinations(range(len(shots)), 2):
        found = match(marks[i], marks[j], *shots[j][2:])
        if found is not None:
            links += [(i, j, found[:, 0], found[:, 1]), (j, i, found[:, 1], found[:, 0])]
    used = sorted({number for link in links for number in link[:2]})
    if len(used) < 6:
        raise ValueError(f'서로 이어지는 사진이 {len(used)}장뿐입니다. 글자나 그림이 많은 종이를 더 놓고 다시 찍으세요')

    def errors(values, some=None):
        """무늬를 다른 사진에 다시 그렸을 때 어긋난 픽셀을 모두 반환한다."""
        camera, result = pose_of(values), []
        for i, j, a, b in links if some is None else some:
            move = np.linalg.inv(wrists[j] @ camera) @ wrists[i] @ camera
            spots = marks[i][2][a] @ move[:3, :3].T + move[:3, 3]
            if (spots[:, 2] < 50).any():          # 카메라 뒤로 가는 잘못된 값에서도 계산이 이어지게 한다.
                result.append(np.full(2 * len(a), 1000.))
                continue
            drawn = cv2.projectPoints(spots, np.zeros(3), np.zeros(3), *shots[j][2:])[0][:, 0]
            result.append((drawn - marks[j][1][b]).ravel())
        return np.concatenate(result)

    def agreeing(values, limit):
        """이 카메라 위치에서 무늬가 limit 픽셀 안으로 맞는 사진 쌍만 반환한다."""
        return [link for link in links
                if np.median(np.linalg.norm(errors(values, [link]).reshape(-1, 2), axis=1)) < limit]

    def improve(start, some, scale, count=None):
        """some의 사진 쌍으로 카메라 위치를 다듬는다."""
        return least_squares(errors, start, loss='soft_l1', f_scale=scale, x_scale=[.01] * 3 + [1] * 3,
                             max_nfev=count, args=(some,)).x

    side, starts = np.linalg.norm(guess['position'][:2]), [[*np.radians(guess['turn']), *guess['position']]]
    for turn in (0, 90, 180, -90):                # 짐작이 틀려도 찾게 다른 방향에서도 시작한다.
        starts += [[0, 0, np.radians(turn), x * side, y * side, guess['position'][2]]
                   for x, y in ((1, 0), (-1, 0), (0, 1), (0, -1))]
    best, most = None, -1
    for start in starts:
        rough = improve(start, links, 20, 15)
        # 반복되는 무늬나 움직인 물건 때문에 잘못 이어진 쌍이 있어, 맞는 쌍이 가장 많은 답을 고른다.
        count = len(agreeing(rough, 25))
        if count > most:
            best, most = rough, count
    for limit in (25, 12, 6):
        some = agreeing(best, limit)
        if len(some) < 10:
            break
        links = some
        best = improve(best, links, 2)
    used = sorted({number for link in links for number in link[:2]})
    if len(used) < 6:
        raise ValueError(f'서로 잘 맞는 사진이 {len(used)}장뿐입니다. 무늬가 많은 물건을 고정하고 다시 찍으세요')
    values = improve(best, links, 1)
    camera = pose_of(values)
    world = [(wrists[i] @ camera @ np.c_[m[2], np.ones(len(m[2]))].T).T[:, :3] for i, m in enumerate(marks)]
    apart = np.concatenate([np.linalg.norm(world[i][a] - world[j][b], axis=1) for i, j, a, b in links])
    pixels = np.linalg.norm(errors(values).reshape(-1, 2), axis=1)
    return camera, {'pixel': float(np.median(pixels)), 'spread_mm': float(np.median(apart)), 'photos': len(used),
                    'surface_z': [round(float(np.median(world[i][:, 2])), 1) for i in used]}
