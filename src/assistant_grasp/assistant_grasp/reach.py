"""M0609의 관절 각도를 공식으로 풀고, 팔과 그리퍼가 주변에 닿는지 많은 자세를 한 번에 검사한다.

길이는 mm, 각도는 라디안이다. 로봇에는 접근하지 않는다. 손 자세(hand)는 다 닫은 두 손끝 사이의 가운데가
원점이고, z는 손끝이 나아가는 방향, x는 손가락이 벌어지는 방향이다.
"""
import numpy as np

from assistant_hmi.arm import FIXED

BASE, SIDE, UPPER, FORE, WRIST = 134.5, 6.2, 411.0, 368.0, 121.0     # 두산 공개 모델의 길이
TIP = 237.2                      # 손목 끝에서 다 닫은 손끝까지. TCP 209.2 + 자로 잰 28
# 실기 Robot Limits 화면에서 확인한 각도 한계(ws_cobot2_pjt의 joint_limits.py)와, 계획에서 남길 여유
ANGLE = np.radians([360, 95, 135, 360, 135, 360])
SPARE = np.radians(5)
SPEED = np.radians([150, 150, 180, 225, 225, 225])


def turn_z(angle):
    """z축 회전 행렬을 (…, 3, 3)으로 반환한다."""
    c, s, o, i = np.cos(angle), np.sin(angle), np.zeros_like(angle), np.ones_like(angle)
    return np.stack([c, -s, o, s, c, o, o, o, i], -1).reshape(*np.shape(angle), 3, 3)


def links(joints):
    """관절 각도 (N, 6)에서 여섯 관절의 자세 (N, 6, 4, 4)를 반환한다."""
    joints = np.atleast_2d(joints)
    now, result = np.broadcast_to(np.eye(4), (len(joints), 4, 4)), []
    for number, fixed in enumerate(FIXED):
        fixed = fixed.copy()
        fixed[:3, 3] *= 1000
        step = np.broadcast_to(np.eye(4), (len(joints), 4, 4)).copy()
        step[:, :3, :3] = turn_z(joints[:, number])
        now = now @ fixed @ step
        result.append(now)
    return np.stack(result, 1)


def hand_of(joints):
    """관절 각도 (N, 6)에서 손 자세 (N, 4, 4)를 반환한다."""
    hand = links(joints)[:, 5].copy()
    hand[:, :3, 3] += hand[:, :3, 2] * TIP
    return hand


def solve_all(hands):
    """손 자세 (N, 4, 4)마다 가능한 관절 각도를 모두 푼다. (N, 8, 6)이며 닿지 않으면 NaN이다."""
    hands = np.asarray(hands, float).reshape(-1, 4, 4)
    turn = hands[:, :3, :3]
    x, y, z = (hands[:, :3, 3] - turn[:, :, 2] * (TIP + WRIST)).T
    out = np.full((len(hands), 8, 6), np.nan)
    with np.errstate(invalid='ignore'):
        flat = np.sqrt(x ** 2 + y ** 2 - SIDE ** 2)
        for a, reach in enumerate((flat, -flat)):                  # 어깨가 앞을 보는 답과 뒤를 보는 답
            q1 = np.arctan2(y, x) - np.arctan2(SIDE, reach)
            up = z - BASE
            q3 = np.arccos((reach ** 2 + up ** 2 - UPPER ** 2 - FORE ** 2) / (2 * UPPER * FORE))
            for b, elbow in enumerate((q3, -q3)):
                q2 = np.arctan2(reach, up) - np.arctan2(FORE * np.sin(elbow), UPPER + FORE * np.cos(elbow))
                first = np.stack([q1, q2, elbow, *[np.zeros_like(q1)] * 3], -1)
                bad = ~np.isfinite(first).all(1)
                first[bad] = 0
                fore = links(first)[:, 2, :3, :3] @ FIXED[3][:3, :3]
                rest = np.swapaxes(fore, 1, 2) @ turn              # Rz(q4) Ry(q5) Rz(q6)
                q5 = np.arctan2(np.hypot(rest[:, 0, 2], rest[:, 1, 2]), rest[:, 2, 2])
                for c, sign in enumerate((1, -1)):
                    straight = np.abs(np.sin(q5)) < 1e-6
                    q4 = np.where(straight, 0, np.arctan2(sign * rest[:, 1, 2], sign * rest[:, 0, 2]))
                    q6 = np.where(straight, np.arctan2(rest[:, 1, 0], rest[:, 0, 0]),
                                  np.arctan2(sign * rest[:, 2, 1], -sign * rest[:, 2, 0]))
                    found = np.stack([q1, q2, elbow, q4, sign * q5, q6], -1)
                    found[bad] = np.nan
                    out[:, 4 * a + 2 * b + c] = (found + np.pi) % (2 * np.pi) - np.pi
    return out


def room(joints):
    """관절마다 한계까지 남은 비율 중 가장 작은 값을 반환한다. 1이면 가운데, 0이면 여유를 뺀 한계다."""
    return (1 - np.abs(joints) / (ANGLE - SPARE)).min(-1)


def near_turns(joints, start):
    """한 바퀴 돌려도 같은 자세인 관절(1, 4, 6번)을 start에서 가장 가까운 각도로 바꾼다."""
    joints = np.array(joints, float)
    for number in (0, 3, 5):
        turned = joints[..., number] - 2 * np.pi * np.round((joints[..., number] - start[number]) / (2 * np.pi))
        joints[..., number] = np.where(np.abs(turned) <= ANGLE[number] - SPARE, turned, joints[..., number])
    return joints


class Scene:
    """주변 물건을 상자로 둔 배치. 상자는 (가운데, 반 크기, 방향 yaw)다."""

    def __init__(self, boxes):
        """{이름: {center, size, yaw(도)}}를 받는다. 길이는 mm다."""
        self.names = list(boxes)
        self.center = np.array([boxes[name]['center'] for name in boxes], float)
        self.half = np.array([boxes[name]['size'] for name in boxes], float) / 2
        self.turn = turn_z(np.radians([boxes[name].get('yaw', 0) for name in boxes]))

    @classmethod
    def single(cls, name, pose, size):
        """어느 쪽으로든 기운 물건 하나만 있는 배치를 만든다. pose는 4×4 자세다."""
        one = cls({name: {'center': pose[:3, 3], 'size': size}})
        one.turn = pose[None, :3, :3]
        return one

    def gap(self, points, radius, skip=()):
        """공 모양 점들 (…, 3)이 상자에서 떨어진 거리 (…, 상자 수)를 반환한다. 음수면 파고들었다."""
        local = np.einsum('...bi,bij->...bj', points[..., None, :] - self.center, self.turn)
        over = np.abs(local) - self.half
        result = np.linalg.norm(np.maximum(over, 0), axis=-1) + np.minimum(over.max(-1), 0) - np.asarray(radius)[..., None]
        for name in skip:
            result[..., self.names.index(name)] = np.inf
        return result


def line(start, end, count):
    """두 점 사이의 점 count개를 반환한다."""
    return start[..., None, :] + (end - start)[..., None, :] * np.linspace(0, 1, count)[:, None]


def hand_balls(width):
    """손 기준으로 손가락 두 개와 몸통을 덮는 공의 (가운데, 반지름, 손끝인지)를 반환한다."""
    from .gripper import fingertip
    drop = fingertip(min(max(width, 0), 100))                       # 열면 손끝이 뒤로 물러난다.
    balls, size, tips = [], [], []
    for side in (1, -1):
        for y in (-5, 5):                                           # 손끝 패드: 폭 20, 두께 15, 길이 40
            for z in np.linspace(-7.5, -35, 5):
                balls.append([side * (width / 2 + 7.5), y, z + drop])
                size.append(7.5)
                tips.append(True)
        knee = np.array([side * (width / 2 + 14), 0, drop - 48])
        root = np.array([side * 20, 0, -103])
        for t in np.linspace(0, 1, 4):                              # 손가락 막대
            balls.append(knee * (1 - t) + root * t)
            size.append(14 if t == 0 else 18)                       # 안쪽 막대가 겹치는 곳은 더 굵다.
            tips.append(False)
    for z in np.linspace(-120, -TIP + 10, 5):                       # 몸통
        balls.append([0, 0, z])
        size.append(46)
        tips.append(False)
    return np.array(balls, float), np.array(size, float), np.array(tips)


CAMERA = np.array([[-20, 77, 28 - TIP], [32, 77, 28 - TIP], [80, 77, 28 - TIP], [32, 50, 15 - TIP]], float)   # 카메라와 브래킷


def body_balls(joints, width):
    """관절 각도 (N, 6)에서 팔, 카메라, 그리퍼를 덮는 공의 가운데 (N, M, 3), 반지름 (M,), 손끝인지 (M,)를 반환한다.

    팔의 공은 모델 파일에서 만들었다(arm_shape). M0609는 위팔과 아래팔이 관절을 이은 선에서 옆으로 크게 나와 있다.
    """
    from .arm_shape import balls as arm_balls
    frames, hand = links(joints), hand_of(joints)
    own, size, tips = hand_balls(width)
    own, size, tips = np.r_[own, CAMERA], np.r_[size, np.full(len(CAMERA), 18)], np.r_[tips, np.zeros(len(CAMERA), bool)]
    centers, sizes = [], []
    for number, part in arm_balls():
        centers.append(np.einsum('nij,mj->nmi', frames[:, number, :3, :3], part[:, :3]) + frames[:, number, None, :3, 3])
        sizes.append(part[:, 3])
    grip = np.einsum('nij,mj->nmi', hand[:, :3, :3], own) + hand[:, None, :3, 3]
    sizes = np.concatenate(sizes)
    return np.concatenate([*centers, grip], 1), np.r_[sizes, size], np.r_[np.zeros(len(sizes), bool), tips]


def clearance(joints, width, scene, touch=(), held=None):
    """자세마다 주변까지의 가장 가까운 거리 (N,)를 반환한다.

    touch의 물건은 손끝이 다가가도 되는 것이라 손끝 검사에서 뺀다. held는 (손 기준 점 (K, 3), 반지름)으로 쥔 물건이다.
    """
    balls, size, tips = body_balls(joints, width)
    gaps = scene.gap(balls, size)
    for name in touch:
        gaps[:, tips, scene.names.index(name)] = np.inf
    result = gaps.reshape(len(balls), -1).min(1)
    if held is not None:
        hand = hand_of(joints)
        carried = np.einsum('nij,mj->nmi', hand[:, :3, :3], held[0]) + hand[:, None, :3, 3]
        gaps = scene.gap(carried, np.full(len(held[0]), held[1]))
        for name in touch:
            gaps[..., scene.names.index(name)] = np.inf
        result = np.minimum(result, gaps.reshape(len(balls), -1).min(1))
    return result
