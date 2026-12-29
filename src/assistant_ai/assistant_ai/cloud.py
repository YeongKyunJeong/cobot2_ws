"""물건의 윤곽과 depth로 3D 점(포인트 클라우드)과 실제 크기를 구한다. GPU·ROS를 사용하지 않는다.

좌표는 모두 카메라 광학 좌표계이며 단위는 m다(x 오른쪽, y 아래, z 앞).
matrix는 camera_info의 k를 3x3으로 바꾼 렌즈 행렬이다.
"""
from collections import namedtuple

import cv2
import numpy as np

# kind: 넓은 면은 'cover', 얇고 긴 윗면은 'top', points: 물건 표면의 3D 점, center: 면 위의 한 점, normal: 카메라 쪽을 보는 면의 방향,
# corners: 물건을 감싸는 직사각형의 네 꼭짓점, size: 그 직사각형의 (긴 변, 짧은 변)
Surface = namedtuple('Surface', 'kind points center normal corners size')


def to_points(depth, mask, matrix):
    """mask 안에서 거리값이 있는 픽셀을 3D 점 배열(N, 3)로 바꾼다. depth 단위는 mm다."""
    v, u = np.nonzero(mask & (depth > 0))
    return to_rays(np.column_stack([u, v]), matrix) * (depth[v, u, None] / 1000)


def to_rays(pixels, matrix):
    """픽셀 (x, y)마다 카메라에서 나가는 방향을 z가 1인 벡터로 반환한다."""
    pixels = np.asarray(pixels, float)
    return np.column_stack([(pixels - matrix[:2, 2]) / matrix[[0, 1], [0, 1]],
                            np.ones(len(pixels))])


def to_pixels(points, matrix):
    """3D 점을 화면 픽셀 (x, y)로 바꾼다. 계산 결과를 화면에 그릴 때 쓴다."""
    return points[:, :2] / points[:, 2:] * matrix[[0, 1], [0, 1]] + matrix[:2, 2]


def fit_plane(points, config):
    """점이 가장 많이 놓인 평면을 찾아 (면 위의 점, 방향, 면에 가까운 점 표시)를 반환한다.

    뒤쪽 배경이나 튀는 점에 끌려가지 않도록 세 점씩 뽑아 본 뒤 가까운 점만으로 다시 맞춘다.
    """
    random = np.random.default_rng(0)
    some = random.choice(points, config['plane_samples'])
    first, second, third = random.choice(points, (3, config['plane_trials']))
    normals = np.cross(second - first, third - first)
    length = np.linalg.norm(normals, axis=1)
    first, normals = first[length > 0], normals[length > 0] / length[length > 0, None]
    far = np.abs(some @ normals.T - (first * normals).sum(axis=1))
    best = (far < config['plane_tolerance']).sum(axis=0).argmax()
    near = np.abs((points - first[best]) @ normals[best]) < config['plane_tolerance']
    center = points[near].mean(axis=0)
    normal = np.linalg.eigh(np.cov((points[near] - center).T))[1][:, 0]
    normal *= -np.sign(normal @ center)
    return center, normal, np.abs((points - center) @ normal) < config['plane_tolerance']


def face_strip(points, config):
    """점들이 얇고 긴 띠면 카메라를 마주 보는 면의 방향을, 띠가 아니면 None을 반환한다.

    책을 위에서 보면 두께 1 cm의 윗면만 보인다. 이렇게 좁으면 평면이 어느 쪽으로든 맞으므로,
    믿을 수 있는 긴 방향만 점에서 구하고 나머지는 카메라를 마주 본다고 놓는다.
    """
    center = points.mean(axis=0)
    axes = np.linalg.eigh(np.cov((points - center).T))[1]
    if np.ptp(np.percentile((points - center) @ axes[:, 1], [5, 95])) > config['strip_width']:
        return None
    normal = (center @ axes[:, 2]) * axes[:, 2] - center
    return normal / np.linalg.norm(normal)


def measure(depth, contour, matrix, config):
    """윤곽(픽셀 점 배열) 하나를 재서 (Surface, 빈 글자)나 (None, 못 잰 이유)를 반환한다.

    면의 위치는 depth로, 테두리는 윤곽으로 구한다. 얇은 가장자리는 depth가 부정확하기 때문이다.
    """
    mask = np.zeros(depth.shape, np.uint8)
    cv2.fillPoly(mask, [np.asarray(contour, np.int32)], 1)
    size = 2 * config['edge_pixels'] + 1
    mask = cv2.erode(mask, np.ones((size, size), np.uint8), borderValue=0).astype(bool)
    points = to_points(depth, mask, matrix)
    if len(points) < max(config['min_depth_ratio'] * mask.sum(), config['min_points']):
        return None, 'little depth'
    center, normal, near = fit_plane(points, config)
    if near.mean() < config['min_plane_ratio']:
        return None, 'not flat'
    strip = face_strip(points[near], config)
    normal = normal if strip is None else strip
    rays = to_rays(contour, matrix)
    slope = rays @ normal / np.linalg.norm(rays, axis=1)
    if slope.max() > -config['min_view_slope']:
        return None, 'side view'  # 스치듯 보면 테두리 위치가 크게 틀어진다
    edge = rays * (center @ normal / (rays @ normal))[:, None]
    # 면 위의 가로·세로 방향으로 펼쳐 놓고 감싸는 직사각형을 구한다.
    side = np.cross(normal, [0, 1, 0] if abs(normal[1]) < 0.9 else [1, 0, 0])
    axes = np.stack([side / np.linalg.norm(side), np.cross(normal, side / np.linalg.norm(side))])
    box = cv2.minAreaRect(((edge - center) @ axes.T).astype(np.float32))
    return Surface('cover' if strip is None else 'top', points[near], center, normal,
                   center + cv2.boxPoints(box) @ axes, tuple(sorted(box[1], reverse=True))), ''


def compare_size(surface, known, tolerance):
    """잰 크기를 실제 크기(긴 변, 짧은 변)와 견줘 'ok', 'small'(가려짐), 'big'(잘못 잼)을 반환한다.

    윗면은 길이가 책의 짧은 변과 같은지만 본다. 폭은 책장이 벌어진 정도에 따라 달라진다.
    """
    gap = (np.subtract(surface.size, known) if surface.kind == 'cover'
           else np.array([surface.size[0] - known[1]]))
    return 'big' if gap.max() > tolerance else 'small' if gap.min() < -tolerance else 'ok'


def save_ply(path, points):
    """3D 점을 MeshLab, CloudCompare, Open3D에서 열 수 있는 PLY 파일로 저장한다."""
    head = (f'ply\nformat ascii 1.0\nelement vertex {len(points)}\n'
            'property float x\nproperty float y\nproperty float z\nend_header')
    np.savetxt(path, points, fmt='%.5f', header=head, comments='')
