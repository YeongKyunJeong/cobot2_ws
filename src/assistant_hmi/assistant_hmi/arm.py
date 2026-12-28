"""M0609의 관절 각도와 끝점(TCP) 위치를 서로 바꾸는 계산이다.

입력과 출력은 라디안과 미터이며 로봇에는 접근하지 않는다. 관절 사이 거리는 두산 공개 모델
(dsr_description2)의 값이고, 홈 관절값을 넣으면 로봇 담당이 실제로 잰 홈 끝점과 1mm 안에서 같다.
"""
import numpy as np

JOINTS = ('J1', 'J2', 'J3', 'J4', 'J5', 'J6')
TCP = ('X', 'Y', 'Z', 'RX', 'RY', 'RZ')
TOOL = 0.2092                                            # 손목 끝에서 TCP(GripperDA_v1)까지의 거리
LIMITS = np.radians([360, 360, 150, 360, 360, 360])      # 관절 한계(±)
# 앞 관절에서 본 각 관절의 (회전, 위치). 모든 관절은 자신의 z축으로 돈다.
LINKS = (((0, 0, 0), (0, 0, 0.1345)), ((0, -np.pi / 2, -np.pi / 2), (0, 0.0062, 0)),
         ((0, 0, np.pi / 2), (0.411, 0, 0)), ((np.pi / 2, 0, 0), (0, -0.368, 0)),
         ((-np.pi / 2, 0, 0), (0, 0, 0)), ((np.pi / 2, 0, 0), (0, -0.121, 0)))


class Unreachable(ValueError):
    """팔이 닿지 않거나 관절 한계를 넘는 위치일 때 낸다."""


def turn(axis, angle):
    """axis를 중심으로 angle만큼 도는 3×3 회전을 반환한다."""
    x, y, z = np.asarray(axis, float) / np.linalg.norm(axis)
    cross = np.array([[0, -z, y], [z, 0, -x], [-y, x, 0]])
    return np.eye(3) + np.sin(angle) * cross + (1 - np.cos(angle)) * cross @ cross


def pose(place=(0, 0, 0), rotation=None):
    """위치와 회전을 묶은 4×4 자세를 반환한다."""
    matrix = np.eye(4)
    matrix[:3, 3] = place
    if rotation is not None:
        matrix[:3, :3] = rotation
    return matrix


def rpy(roll, pitch, yaw):
    """모델 파일의 (roll, pitch, yaw)를 3×3 회전으로 바꾼다."""
    return turn((0, 0, 1), yaw) @ turn((0, 1, 0), pitch) @ turn((1, 0, 0), roll)


FIXED = [pose(place, rpy(*angles)) for angles, place in LINKS]


def frames(joints):
    """관절 여섯 개와 TCP의 자세를 차례로 담은 목록을 반환한다."""
    current, result = np.eye(4), []
    for fixed, angle in zip(FIXED, joints):
        current = current @ fixed @ pose(rotation=turn((0, 0, 1), angle))
        result.append(current)
    return [*result, current @ pose((0, 0, TOOL))]


def rotation_between(start, goal):
    """start에서 goal로 가는 회전을 (축 × 각도) 벡터로 반환한다."""
    delta = goal @ start.T
    angle = np.arccos(np.clip((np.trace(delta) - 1) / 2, -1, 1))
    if angle < 1e-9:
        return np.zeros(3)
    if np.pi - angle < 1e-5:
        values, vectors = np.linalg.eigh((delta + delta.T) / 2)
        return vectors[:, np.argmax(values)] * angle
    axis = np.array([delta[2, 1] - delta[1, 2], delta[0, 2] - delta[2, 0], delta[1, 0] - delta[0, 1]])
    return axis * angle / (2 * np.sin(angle))


def solve(goal, near, rounds=60):
    """TCP가 goal 자세가 되는 관절 각도를 near에서 출발해 찾는다. 못 찾으면 Unreachable을 낸다."""
    joints = np.array(near, float)
    for _ in range(rounds):
        *links, tip = frames(joints)
        error = np.r_[goal[:3, 3] - tip[:3, 3], rotation_between(tip[:3, :3], goal[:3, :3])]
        if np.abs(error).max() < 1e-6:
            if (np.abs(joints) > LIMITS).any():
                break
            return joints
        moves = np.array([np.r_[np.cross(link[:3, 2], tip[:3, 3] - link[:3, 3]), link[:3, 2]]
                          for link in links]).T
        step = moves.T @ np.linalg.solve(moves @ moves.T + 1e-6 * np.eye(6), error)
        joints = joints + step * min(1, 0.5 / np.abs(step).max())
    raise Unreachable('팔이 닿지 않는 위치입니다')


def solve_far(goal, near):
    """멀리 떨어진 goal의 관절 각도를 찾는다. 홈처럼 팔꿈치가 위에 있는 자세 중 가장 가까운 것을 고른다."""
    x, y = goal[:2, 3]
    front = np.radians([[np.degrees(np.arctan2(y, x)), tilt, 90, 0, wrist, roll]
                        for tilt in (0, 30) for wrist in (90, 45) for roll in (0, 90, -90)])
    found = []
    for start in (near, *front):
        try:
            joints = solve(goal, start)
        except Unreachable:
            continue
        joints = near + (joints - near + np.pi) % (2 * np.pi) - np.pi
        if 0 < joints[2] < LIMITS[2] and 0 < joints[4] and (np.abs(joints) <= LIMITS).all():
            found.append(joints)
    if not found:
        raise Unreachable('팔이 닿지 않는 위치입니다')
    return min(found, key=lambda joints: np.abs(joints - near).max())


def reading(joints):
    """관절(도)과 TCP(mm, 두산과 같은 Z-Y-Z 각도)를 JOINTS, TCP 순서의 값 12개로 반환한다."""
    tip = frames(joints)[-1]
    turned = tip[:3, :3]
    ry = np.arccos(np.clip(turned[2, 2], -1, 1))
    if np.sin(ry) > 1e-4:
        rx, rz = np.arctan2(turned[1, 2], turned[0, 2]), np.arctan2(turned[2, 1], -turned[2, 0])
    else:   # 똑바로 아래나 위를 볼 때는 두 각도를 나눌 수 없어 한쪽에 모은다.
        rx, rz = 0, np.arctan2(turned[1, 0], turned[1, 1])
    return [float(value) for value in
            (*np.degrees(joints), *tip[:3, 3] * 1000, *np.degrees([rx, ry, rz]))]
