"""깊이 사진을 로봇 기준의 색 있는 점들(포인트클라우드)로 바꾸고, 여러 장을 지금 모습 하나로 합친다.

입력은 D435i의 깊이·컬러와 찍을 때의 관절 각도, 출력은 관리자 앱이 그릴 점들이다. 새 사진에서 비어 보이는 곳의
옛 점과 로봇이 집어 간 물건의 점은 지워, 이미 없는 것이 남아 보이지 않게 한다. 길이는 mm, 각도는 도다.
"""
from collections import namedtuple

import numpy as np

from .arm import turn
from .motion_log import TIP, hands

STEP = 4                                   # 사진에서 이만큼 건너뛰며 점을 뽑는다.
GRAIN = 5.0                                # 합친 점들의 간격
FAR = 650                                  # 이보다 먼 깊이는 오차가 커서 쓰지 않는다. 모드 2의 스캔과 같다.
SAME = 15                                  # 새 사진과 이만큼 안에서 같으면 같은 면으로 본다.
LOW, HIGH = np.array([-150, -680, -30]), np.array([950, 330, 480])      # 책상 둘레만 그린다.
POINT = np.dtype([('spot', '<i2', 3), ('color', 'u1', 3)])              # 앱에 보내는 점 하나
HOME = [0, 0, 90, 0, 90, 0]
Shot = namedtuple('Shot', 'at points colors depth lens camera')         # 사진 한 장에서 얻은 것


def camera_pose(joints, guess):
    """관절 각도와 손목에서 본 카메라 위치(capture.yaml의 camera_guess)에서 카메라 자세를 구한다."""
    wrist = hands(joints)[0]
    wrist[:3, 3] -= wrist[:3, 2] * TIP
    angle, mount = np.radians(guess['turn']), np.eye(4)
    if np.linalg.norm(angle) > 1e-9:
        mount[:3, :3] = turn(angle, np.linalg.norm(angle))
    mount[:3, 3] = guess['position']
    return wrist, wrist @ mount


def steady(depths):
    """여러 장의 깊이를 듬성듬성 뽑아 하나로 합친다. 앞뒤 물건이 섞인 가장자리는 0으로 지운다."""
    rows, columns = (slice(1, size - 1, STEP) for size in depths.shape[1:])
    few = depths[:, rows, columns].astype(np.float32)
    seen = (few > 0).sum(0)
    few[few == 0] = np.nan
    middle = np.zeros(few.shape[1:], np.float32)
    good = seen > len(depths) / 2
    middle[good] = np.nanmedian(few[:, good], 0)
    around = np.stack([depths[-1, 1 + down:depths.shape[1] - 1 + down:STEP, 1 + right:depths.shape[2] - 1 + right:STEP]
                       for down, right in ((0, 0), (-1, 0), (1, 0), (0, -1), (0, 1))]).astype(np.float32)
    middle[around.max(0) - around.min(0) > 0.02 * middle] = 0
    return middle


def shoot(at, depths, image, lens, joints, guess, far=FAR):
    """사진 한 장을 Shot으로 바꾼다. image는 RGB, lens는 (fx, fy, cx, cy)다. 로봇 자신의 손은 뺀다."""
    depth = steady(np.asarray(depths))
    depth[depth > far] = 0
    wrist, camera = camera_pose(joints, guess)
    v, u = (np.indices(depth.shape) * STEP + 1)[:, depth > 0]
    z = depth[depth > 0]
    points = np.stack([(u - lens[2]) / lens[0] * z, (v - lens[3]) / lens[1] * z, z], 1) @ camera[:3, :3].T + camera[:3, 3]
    local = (points - wrist[:3, 3]) @ wrist[:3, :3]
    keep = (points > LOW).all(1) & (points < HIGH).all(1) & ~((np.hypot(local[:, 0], local[:, 1]) < 130) & (local[:, 2] < 260))
    return Shot(at, points[keep], image[v[keep], u[keep]], depth, lens, camera)


def still_there(points, newer):
    """옛 점들 가운데 새 사진에 가려 보이지 않던 점만 True다. 비었거나 새 점이 있는 곳은 False다."""
    local = (points - newer.camera[:3, 3]) @ newer.camera[:3, :3]
    z = np.maximum(local[:, 2], 1e-6)
    column = np.round((local[:, 0] / z * newer.lens[0] + newer.lens[2] - 1) / STEP)
    row = np.round((local[:, 1] / z * newer.lens[1] + newer.lens[3] - 1) / STEP)
    height, width = newer.depth.shape
    inside = (local[:, 2] > 0) & (column >= 0) & (column < width) & (row >= 0) & (row < height)
    seen = np.zeros(len(points), np.float32)
    seen[inside] = newer.depth[row[inside].astype(int), column[inside].astype(int)]
    return (seen == 0) | (local[:, 2] > seen + SAME)


def merge(shots, taken=()):
    """사진들을 시간순으로 합쳐 (점, 색)을 반환한다. taken은 (집어 간 때, 물건이 있던 자세, 크기)의 목록이다."""
    points, colors = np.zeros((0, 3)), np.zeros((0, 3), np.uint8)
    for kind, one in sorted([(0, shot) for shot in shots] + [(1, one) for one in taken], key=lambda row: row[1][0]):
        keep = ~inside_box(points, *one[1:]) if kind else still_there(points, one)
        points, colors = points[keep], colors[keep]
        if not kind:
            points, colors = np.concatenate([points, one.points]), np.concatenate([colors, one.colors])
    _, keep = np.unique((points[::-1] // GRAIN).astype(int), axis=0, return_index=True)
    return points[::-1][keep], colors[::-1][keep]


def inside_box(points, pose, size):
    """물건이 있던 상자(조금 넉넉하게) 안의 점이면 True다. 물건 아래의 바닥은 남긴다."""
    local = (points - pose[:3, 3]) @ pose[:3, :3]
    half = np.array(size, float) / 2
    return (np.abs(local) < half + 10).all(1) & (points[:, 2] > pose[2, 3] - np.abs(pose[2, :3]) @ half + 3)


def pack(points, colors):
    """점들을 앱에 보낼 바이트로 바꾼다."""
    result = np.zeros(len(points), POINT)
    result['spot'], result['color'] = np.round(points), colors
    return result.tobytes()
