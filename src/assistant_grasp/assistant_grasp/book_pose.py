"""깊이 영상과 책의 마스크에서 책상에 누운 책의 위치와 방향을 찾는다.

입력은 깊이(m), 책 마스크, 카메라 정보, 책의 실제 크기이고 출력은 로봇 베이스 기준의 BookPose다.
책 윗면에 평면을 맞추고, 책의 윤곽을 그 평면에 옮겨 크기가 정해진 사각형을 맞춘다. ROS와 로봇을 쓰지 않는다.
"""
from dataclasses import dataclass

import cv2
import numpy as np
from scipy.optimize import least_squares

EDGE_SCALE = 0.003     # 이 거리(m)보다 벗어난 윤곽은 책 가장자리로 보는 정도를 줄인다.
RISE = 0.008           # 윤곽 바로 밖이 책보다 이만큼(m) 높으면 다른 물건이 책을 가린 곳이다.
SAME = 0.015           # 두 답이 이 거리(m) 안이면 같은 답으로 본다.


@dataclass
class Camera:
    """카메라 내부 값과 자세. rotation과 position은 카메라(z 앞, x 오른쪽, y 아래)를 베이스로 옮긴다."""

    fx: float
    fy: float
    cx: float
    cy: float
    rotation: np.ndarray
    position: np.ndarray

    def rays(self, pixels):
        """픽셀 (u, v)마다 깊이가 1일 때의 베이스 기준 방향을 반환한다."""
        u, v = np.asarray(pixels, float).T
        return np.c_[(u - self.cx) / self.fx, (v - self.cy) / self.fy, np.ones(len(u))] @ self.rotation.T

    def points(self, depth, pixels):
        """픽셀의 깊이를 베이스 기준 점으로 바꾼다. 깊이가 없는 픽셀은 NaN이 된다."""
        u, v = np.asarray(pixels, int).T
        z = depth[v, u].astype(float)
        z[z <= 0] = np.nan
        return self.position + self.rays(pixels) * z[:, None]


@dataclass
class BookPose:
    """책 윗면의 중심(x, y, z), 책등 방향의 각도(rad, 0~π), 믿을 수 있는지와 그 이유."""

    center: np.ndarray
    yaw: float
    normal: np.ndarray
    error: float       # 책 가장자리로 본 윤곽이 사각형에서 벗어난 거리의 중앙값(m)
    visible: float     # 네 변 가운데 실제로 보인 비율
    valid: bool
    reason: str = ''


def fit_plane(points, tolerance=0.004, tries=200, seed=0):
    """점의 다수가 놓인 평면 (법선, 한 점)을 RANSAC으로 찾는다. 법선은 위를 향한다."""
    points = points[np.isfinite(points).all(1)]
    if len(points) < 100:
        raise ValueError('책상 평면을 찾을 점이 부족합니다')
    random = np.random.default_rng(seed)
    sample = points[random.choice(len(points), min(len(points), 5000), replace=False)]
    best = None
    for _ in range(tries):
        a, b, c = sample[random.choice(len(sample), 3, replace=False)]
        normal = np.cross(b - a, c - a)
        if np.linalg.norm(normal) < 1e-6:
            continue
        near = np.abs((sample - a) @ (normal / np.linalg.norm(normal))) < tolerance
        if best is None or near.sum() > best.sum():
            best = near
    chosen = sample[best]
    middle = chosen.mean(0)
    normal = np.linalg.svd(chosen - middle, full_matrices=False)[2][2]
    return normal * np.sign(normal[2]), middle


def outline(depth, mask, camera, normal, origin):
    """책 윤곽을 책 윗면 평면으로 옮겨 (점, 진짜 책 가장자리인지)를 반환한다."""
    mask = mask.astype(np.uint8)
    contour = max(cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0],
                  key=cv2.contourArea)[:, 0]
    height, width = mask.shape
    inner = ((contour > 3) & (contour < [width - 4, height - 4])).all(1)   # 영상 끝에서 잘린 곳
    # 윤곽 바로 밖이 책보다 높으면 책이 끝난 것이 아니라 가려진 것이다.
    outside = cv2.dilate(mask, np.ones((3, 3), np.uint8), iterations=5) == 0
    distance, labels = cv2.distanceTransformWithLabels(
        (~outside).astype(np.uint8), cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL)
    rows, columns = np.nonzero(outside)
    table = np.zeros((labels.max() + 1, 2), int)
    table[labels[rows, columns]] = np.c_[columns, rows]
    nearby = table[labels[contour[:, 1], contour[:, 0]]]
    heights = []
    for shift in ((0, 0), (3, 0), (-3, 0), (0, 3), (0, -3)):
        pixels = np.clip(nearby + shift, 0, [width - 1, height - 1])
        value = (camera.points(depth, pixels) - origin) @ normal
        value[mask[pixels[:, 1], pixels[:, 0]] > 0] = np.nan
        heights.append(value)
    heights = np.array(heights)
    seen = np.isfinite(heights).any(0)
    rise = np.zeros(len(contour))
    rise[seen] = np.nanmedian(heights[:, seen], 0)
    rays = camera.rays(contour)
    scale = ((origin - camera.position) @ normal) / (rays @ normal)
    return camera.position + rays * scale[:, None], inner & (rise < RISE)


def signed(points, pose, half):
    """사각형 가장자리까지의 거리를 반환한다. 밖이면 양수, 안이면 음수다."""
    c, s = np.cos(pose[2]), np.sin(pose[2])
    local = np.abs((points - pose[:2]) @ np.array([[c, -s], [s, c]])) - half
    return np.linalg.norm(np.maximum(local, 0), axis=1) + np.minimum(local.max(1), 0)


def fit_rectangle(points, edge, half):
    """크기를 아는 사각형을 여러 시작점에서 맞추고, 좋은 순서로 (비용, 자세)를 반환한다."""
    step = max(1, len(points) // 500)
    points, edge = points[::step], edge[::step]

    def residual(pose):
        """책 밖으로 나간 점은 크게, 안쪽에 남은 점은 가장자리일 때만 제한된 크기로 센다."""
        distance = signed(points, pose, half) / EDGE_SCALE
        inside = np.sqrt(np.log1p(distance ** 2)) * edge
        return np.where(distance > 0, distance, inside)

    (cx, cy), (w, h), angle = cv2.minAreaRect(points.astype(np.float32))
    found = []
    for turn in (0, 90):
        yaw = np.radians(angle + turn)
        axes = np.array([[np.cos(yaw), np.sin(yaw)], [-np.sin(yaw), np.cos(yaw)]])
        # 가려져 작게 보이면 어느 쪽이 숨었는지 모르므로 양쪽으로 밀어 본다.
        spare = half - np.array([w, h] if turn == 0 else [h, w]) / 2
        for a, b in ((0, 0), (1, 1), (1, -1), (-1, 1), (-1, -1)):
            start = np.r_[np.array([cx, cy]) + np.array([a, b]) * spare @ axes, yaw]
            result = least_squares(residual, start, x_scale=[0.01, 0.01, 0.05], max_nfev=60)
            found.append((2 * result.cost / len(points), result.x))
    return sorted(found, key=lambda item: item[0])


def sides_seen(points, edge, pose, half):
    """네 변(책등 방향의 양 끝, 너비 방향의 양 끝)마다 보인 비율을 반환한다."""
    c, s = np.cos(pose[2]), np.sin(pose[2])
    local = ((points - pose[:2]) @ np.array([[c, -s], [s, c]]))[edge]
    shares = []
    for axis in (0, 1):
        along = local[:, 1 - axis]
        for sign in (1, -1):
            near = (np.abs(local[:, axis] - sign * half[axis]) < 2 * EDGE_SCALE) \
                & (np.abs(along) < half[1 - axis])
            bins = np.floor((along[near] / half[1 - axis] + 1) * 10)
            shares.append(len(np.unique(bins)) / 20)
    return np.array(shares)


def find_book(depth, mask, camera, size):
    """책의 자세를 찾는다. size는 (책등 방향 길이, 너비, 두께)다. 확실하지 않으면 valid가 거짓이다."""
    mask = np.asarray(mask, bool)
    if mask.sum() < 500:
        raise ValueError('책 마스크가 너무 작습니다')
    # 책 윗면에 바로 평면을 맞춘다. 책 둘레는 판, 매트, 책상처럼 높이가 다른 바닥이 섞일 수 있다.
    inner = cv2.erode(mask.astype(np.uint8), np.ones((9, 9), np.uint8), iterations=2) > 0
    rows, columns = np.nonzero(inner if inner.sum() > 500 else mask)
    normal, origin = fit_plane(camera.points(depth, np.c_[columns, rows]))
    points, edge = outline(depth, mask, camera, normal, origin)
    # 평면 위의 두 축. x는 베이스 x를 평면에 눕힌 방향이라 각도가 베이스 기준과 같다.
    x = np.array([1, 0, 0]) - normal * normal[0]
    x /= np.linalg.norm(x)
    axes = np.array([x, np.cross(normal, x)])
    flat, half = (points - origin) @ axes.T, np.array(size[:2]) / 2
    ranked = fit_rectangle(flat, edge, half)
    cost, pose = ranked[0]
    shares = sides_seen(flat, edge, pose, half)
    errors = np.abs(signed(flat[edge], pose, half))
    used = errors[errors < 2 * EDGE_SCALE]
    error = float(np.median(used)) if len(used) else np.inf

    def differs(other):
        """책을 180도 돌린 것은 같은 답으로 보고, 위치나 각도가 다른 답인지 반환한다."""
        turn = abs((other[2] - pose[2] + np.pi / 2) % np.pi - np.pi / 2)
        return np.linalg.norm(other[:2] - pose[:2]) > SAME or turn > np.radians(5)
    rival = next((c for c, other in ranked if differs(other)), np.inf)
    reason = ''
    if max(shares[:2]) < 0.25 or max(shares[2:]) < 0.25:
        reason = '가려져서 위치를 정할 수 없습니다'
    elif len(used) < 0.6 * max(edge.sum(), 1):
        reason = '윤곽이 등록된 책 크기와 맞지 않습니다'
    elif rival < 1.3 * cost + 0.05:
        reason = '가능한 위치가 두 곳 이상입니다'
    return BookPose(origin + pose[:2] @ axes, float(pose[2] % np.pi), normal, error,
                    float(shares.mean()), not reason, reason)


def by_box(depth, mask, camera, size, method='rectangle'):
    """비교용. 보이는 점만으로 PCA나 최소 넓이 사각형을 맞춰 (중심, 각도)를 반환한다."""
    rows, columns = np.nonzero(mask)
    points = camera.points(depth, np.c_[columns, rows])
    points = points[np.isfinite(points).all(1)]
    flat = points[:, :2].astype(np.float32)
    if method == 'pca':
        middle = flat.mean(0)
        axis = np.linalg.svd(flat[::7] - middle, full_matrices=False)[2][0]
        return np.r_[middle, points[:, 2].mean()], float(np.arctan2(axis[1], axis[0]) % np.pi)
    (cx, cy), (w, h), angle = cv2.minAreaRect(flat)
    return np.array([cx, cy, points[:, 2].mean()]), float(np.radians(angle + (90 if h > w else 0)) % np.pi)
