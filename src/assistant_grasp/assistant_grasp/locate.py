"""깊이 사진과 물건 영역에서 물건의 위치, 방향, 크기를 로봇 베이스 기준(mm)으로 잰다. 로봇에는 접근하지 않는다.

물건 둘레에서 바닥 평면을 찾고(RANSAC), 바닥보다 높은 점만 남겨 바닥에 내려 그린 뒤, 넓이가 가장 작은
사각형을 맞춘다. 물건의 이름이나 크기를 미리 알 필요가 없다.
"""
from dataclasses import dataclass

import cv2
import numpy as np

from .book_pose import fit_plane

NEAR = 2.5        # 바닥에서 이 높이(mm)까지는 깊이 오차로 보고 물건으로 세지 않는다.
EDGE = 0.02       # 사각형 밖으로 버리는 점의 비율. 물건 가장자리에서 깊이가 섞인 점을 뺀다.


@dataclass
class Thing:
    """물건 하나. size는 (긴 변, 짧은 변, 높이), yaw는 긴 변의 방향(rad), floor는 바닥 높이다."""

    center: np.ndarray
    yaw: float
    size: np.ndarray
    floor: float
    points: np.ndarray
    share: float = 1.0     # 영역 가운데 깊이가 있는 비율
    reason: str = ''       # 믿으면 안 되는 이유. 비어 있으면 써도 된다.


def cloud(depth, lens, camera):
    """깊이(mm)를 베이스 기준 점(세로×가로×3)으로 바꾼다. 깊이가 없는 곳은 NaN이다."""
    v, u = np.indices(depth.shape)
    z = np.where(depth > 0, depth, np.nan).astype(float)
    points = np.stack([(u - lens[0, 2]) / lens[0, 0] * z, (v - lens[1, 2]) / lens[1, 1] * z, z], -1)
    return points @ camera[:3, :3].T + camera[:3, 3]


def steady(depths):
    """여러 장의 깊이를 하나로 합치고, 앞뒤 물건이 섞인 가장자리의 점을 지운다."""
    stack = np.where(depths > 0, depths, np.nan).astype(np.float32)
    seen = np.isfinite(stack).sum(0)
    middle = np.zeros(depths.shape[1:], np.float32)
    good = seen > len(depths) / 2
    middle[good] = np.nanmedian(stack[:, good], 0)
    kernel = np.ones((3, 3), np.uint8)
    far = cv2.dilate(middle, kernel)
    close = cv2.erode(np.where(middle > 0, middle, 1e5).astype(np.float32), kernel)
    middle[far - close > 0.02 * middle] = 0
    return middle


def smallest_box(flat):
    """점을 감싸는 넓이가 가장 작은 사각형의 (중심, 긴 변 방향, 긴 변, 짧은 변)을 반환한다."""
    def extent(angle):
        """angle 방향과 그 수직 방향에서 양 끝을 반환한다."""
        c, s = np.cos(angle), np.sin(angle)
        return np.quantile(flat @ np.array([[c, -s], [s, c]]), [EDGE, 1 - EDGE], axis=0)

    def area(angle):
        """angle로 놓은 사각형의 넓이를 반환한다."""
        return np.prod(np.diff(extent(angle), axis=0))
    angle = min(np.radians(np.arange(0, 90, 3)), key=area)
    for step in np.radians([1, .3, .1]):
        angle = min(angle + step * np.arange(-4, 5), key=area)
    low, high = extent(angle)
    long, short = (high - low) / (1 - 2 * EDGE)      # 버린 가장자리만큼 되돌린다.
    c, s = np.cos(angle), np.sin(angle)
    middle = np.array([[c, -s], [s, c]]) @ ((low + high) / 2)
    if long < short:
        long, short, angle = short, long, angle + np.pi / 2
    return middle, float(angle % np.pi), long, short


def level(height):
    """점이 가장 많이 모인 높이, 곧 윗면의 높이를 반환한다."""
    count, edges = np.histogram(height, np.arange(0, height.max() + 2, 1))
    count = np.convolve(count, np.ones(5), 'same')
    best = edges[count.argmax()] + .5
    return float(np.median(height[np.abs(height - best) < 3]))


def locate(points, mask, others=None, tall=None):
    """물건의 Thing을 반환한다. others는 바닥을 찾을 때 뺄 다른 물건의 영역이다.

    tall(mm)을 주면 바닥 평면 대신 그 높이보다 위의 점만 쓴다. 컵에 꽂힌 물건처럼 둘레가 바닥이 아닐 때 쓴다.
    """
    mask = np.asarray(mask, bool)
    inner = cv2.erode(mask.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
    share = float(np.isfinite(points[inner][:, 2]).mean()) if inner.any() else 0
    own = points[inner]
    own = own[np.isfinite(own).all(1)]
    if len(own) < 60:
        raise ValueError(f'물건에서 깊이가 있는 점이 {len(own)}개뿐입니다')
    if tall is None:
        ring = cv2.dilate(mask.astype(np.uint8), np.ones((5, 5), np.uint8), iterations=9) > 0
        ring &= cv2.dilate(mask.astype(np.uint8), np.ones((5, 5), np.uint8), iterations=2) == 0
        if others is not None:
            ring &= ~others
        normal, spot = fit_plane(points[ring], tolerance=2.0)
        if normal[2] < .97:
            raise ValueError('물건 둘레의 바닥이 평평하지 않습니다')
        height = (own - spot) @ normal
        own, height = own[height > NEAR], height[height > NEAR]
        if len(own) < 60:
            raise ValueError('바닥보다 높은 점이 거의 없습니다')
        top = level(height)
        # 비스듬히 보면 옆면이 섞여 짧은 변이 길어 보인다. 윗면의 점만 쓴다.
        own = own[np.abs(height - top) < max(4, .3 * top)]
        flat = own[:, :2]
        floor = float(spot[2] - (normal[:2] @ (np.median(flat, 0) - spot[:2])) / normal[2])
    else:
        own = own[own[:, 2] > tall]
        if len(own) < 60:
            raise ValueError('정한 높이보다 위에 있는 점이 거의 없습니다')
        flat, floor, top = own[:, :2], float(tall), float(np.quantile(own[:, 2], .98) - tall)
    middle, yaw, long, short = smallest_box(flat)
    rows, columns = np.nonzero(mask)
    cut = min(rows.min(), columns.min()) < 4 or rows.max() > mask.shape[0] - 5 or columns.max() > mask.shape[1] - 5
    reason = '사진 끝에서 잘렸습니다' if cut else '깊이가 빈 곳이 많습니다' if share < .9 else ''
    return Thing(np.r_[middle, floor + top / 2], yaw, np.array([long, short, top]), floor, own, share, reason)


@dataclass
class Stick:
    """펜 같은 막대. low와 high는 보이는 양 끝(mm), direction은 아래에서 위로 가는 단위 벡터다."""

    low: np.ndarray
    high: np.ndarray
    direction: np.ndarray
    error: float           # 점이 직선에서 떨어진 거리의 중앙값(mm)
    share: float           # 영역 가운데 직선에 맞는 점의 비율


def stick(points, mask, radius=8.0, tries=300, seed=0):
    """물건 영역의 점에서 3차원 직선을 RANSAC으로 찾아 Stick을 반환한다. 컵 벽처럼 섞인 점은 저절로 빠진다."""
    own = points[np.asarray(mask, bool)]
    count = len(own)
    own = own[np.isfinite(own).all(1)]
    if len(own) < 60:
        raise ValueError(f'물건에서 깊이가 있는 점이 {len(own)}개뿐입니다')
    random = np.random.default_rng(seed)
    sample = own[random.choice(len(own), min(len(own), 2000), replace=False)]
    best = None
    for _ in range(tries):
        a, b = sample[random.choice(len(sample), 2, replace=False)]
        if np.linalg.norm(b - a) < 30:
            continue
        axis = (b - a) / np.linalg.norm(b - a)
        near = np.linalg.norm(np.cross(sample - a, axis), axis=1) < radius
        if best is None or near.sum() > best[0]:
            best = near.sum(), a, axis
    if best is None:
        raise ValueError('막대로 보기에는 너무 짧습니다')
    _, spot, axis = best
    for _ in range(3):                            # 맞는 점만으로 다시 맞춘다.
        near = own[np.linalg.norm(np.cross(own - spot, axis), axis=1) < radius]
        spot = near.mean(0)
        axis = np.linalg.svd(near - spot, full_matrices=False)[2][0]
    axis = axis * (np.sign(axis[2]) if abs(axis[2]) > .1 else np.sign(axis[1]) or 1)
    along = np.quantile((near - spot) @ axis, [.01, .99])
    return Stick(spot + axis * along[0], spot + axis * along[1], axis,
                 float(np.median(np.linalg.norm(np.cross(near - spot, axis), axis=1))), len(near) / count)
