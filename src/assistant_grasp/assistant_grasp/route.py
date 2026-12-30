"""관절 공간에서 물건에 닿지 않고 가는 길을 찾는다(RRT-Connect). 로봇에는 접근하지 않는다.

곧장 갈 수 있으면 그대로 가고, 막히면 양쪽 끝에서 나무를 뻗어 잇는다. 찾은 길은 지름길로 줄인다. 시간은
실기의 속도, 가속도, 저크 한계를 지키며 부드럽게 출발하고 멈추도록 매긴다.
"""
import numpy as np
from scipy.interpolate import CubicSpline
from scipy.spatial.transform import Rotation

from .choose import follow
from .reach import ANGLE, SPARE, SPEED, Scene, body_balls, clearance, hand_of, near_turns, solve_all
from .trace import note

STEP = np.radians(4)          # 이 간격마다 부딪히는지 검사한다.
BESIDE = 2.5                  # 잡으려는 물건과 두는 최소 거리(mm)
AWAY = 10.0                   # 옮기는 동안 주변과 두는 최소 거리(mm)
ACCEL = np.radians(800)       # 실기 한계의 80%
JERK = np.array([160, 120, 160, 240, 240, 240])
HAND_ACCEL = 1.5              # 손의 최대 가속도(m/s²). 중력의 15%라 쥔 물건이 거의 흔들리지 않는다.
PACE = 0.25                   # 관절 최고 속도 가운데 쓰는 비율


def box_points(grasp, size, step=25):
    """쥔 상자의 겉면 점들을 손 기준으로 반환한다. grasp는 물건 기준 손 자세다."""
    half = np.array(size, float) / 2
    lines = [np.linspace(-h, h, max(2, int(np.ceil(2 * h / step)) + 1)) for h in half]
    grid = np.stack(np.meshgrid(*lines, indexing='ij'), -1).reshape(-1, 3)
    grid = grid[(np.abs(np.abs(grid) - half) < 1e-6).any(1)]
    back = np.linalg.inv(grasp)
    return grid @ back[:3, :3].T + back[:3, 3]


class Route:
    """한 번의 이동에 쓰는 검사 조건을 묶는다."""

    def __init__(self, scene, width, held=None, touch=(), away=AWAY, seed=0, load=None, target=None, loose=False, upright=None):
        """주변, 벌린 폭, 쥔 물건의 점들, 닿아도 되는 물건을 받는다. load는 (쥔 곳에서 무게중심까지, 벗어나도 되는 거리)다.

        target은 잡으려거나 막 놓은 물건의 (자세, 크기)다. 손끝이 바로 앞까지 가야 하므로 BESIDE만 떨어지면 된다.
        loose면 쥔 물건이 손안에서 돌아 무게대로 매달린 모양도 함께 검사한다(load가 있어야 한다). 'only'면 매달린 모양만 본다.
        upright(손 기준 방향)를 주면 길을 뻗을 때마다 그 방향이 위를 보게 손을 바로잡는다.
        """
        self.load, self.loose, self.upright = load, loose, upright
        self.target = None if target is None else Scene.single('잡을 물건', *target)
        self.scene, self.width, self.touch, self.away = scene, width, touch, away
        self.held = None if held is None else (held, 0.0)
        self.random, self.checked = np.random.default_rng(seed), 0
        self.missed = []                                             # 부딪혀서 버린 가지들. 계산 과정을 그릴 때만 쓴다.

    def free(self, joints):
        """자세 (N, 6)이 관절 한계 안이고 주변에서 떨어져 있는지 반환한다."""
        joints = np.atleast_2d(joints)
        self.checked += len(joints)
        if self.load is not None:                                    # 무게중심이 옆으로 벗어나면 손가락 사이에서 돈다.
            return (self.swing(hand_of(joints)[:, :3, :3]) <= 1) & self.clear(joints)
        return self.clear(joints)

    def swing(self, hand):
        """무게중심이 벗어난 거리 셋을 허용 거리로 나눈 가장 큰 값. 1을 넘으면 물건이 돌거나 꺾인다."""
        moment = np.abs(np.einsum('nji,nj->ni', hand, np.cross(hand @ self.load[0], [0, 0, 1.0])))
        return (moment[:, [0, 1, 2]] / self.load[1]).max(1)

    def clear(self, joints):
        """관절 한계 안이고 주변에서 떨어져 있는지 반환한다."""
        return (np.abs(joints) <= ANGLE - SPARE / 2).all(1) \
            & (clearance(joints, self.width, self.scene, self.touch, None if self.loose == 'only' else self.held) >= self.away) \
            & (self.target is None or clearance(joints, self.width, self.target) >= BESIDE) \
            & (not self.loose or self.hung(joints) >= self.away)

    def hung(self, joints):
        """쥔 곳을 축으로 돌아 무게중심이 가장 아래로 간 물건이 주변에서 떨어진 거리 (N,)."""
        hand = hand_of(joints)
        center = self.load[0]                                        # 쥔 곳에서 무게중심까지(손 기준). 손가락이 미는 축은 x다.
        grip = self.load[2]
        down = -hand[:, 2, 1:3]
        angle = np.arctan2(down[:, 1], down[:, 0]) - np.arctan2(center[2], center[1])
        angle = np.where(np.linalg.norm(down, axis=1) > .3, angle, 0)
        c, s, own = np.cos(angle)[:, None], np.sin(angle)[:, None], self.held[0] - grip
        spun = np.stack([np.broadcast_to(own[:, 0], (len(hand), len(own))), c * own[:, 1] - s * own[:, 2], s * own[:, 1] + c * own[:, 2]], -1) + grip
        points = np.einsum('nij,nmj->nmi', hand[:, :3, :3], spun) + hand[:, None, :3, 3]
        return self.scene.gap(points, np.zeros(points.shape[1])).reshape(len(hand), -1).min(1)

    def nearest(self, joints):
        """자세 (N, 6)에서 가장 가까이 있는 주변 물건의 이름을 반환한다. 한계를 넘었으면 그렇게 알린다."""
        if self.load is not None and (self.swing(hand_of(joints)[:, :3, :3]) > 1).any():
            return '물건이 도는 자세'
        if (np.abs(joints) > ANGLE - SPARE / 2).any():
            return '관절 한계'
        if self.target is not None and (clearance(joints, self.width, self.target) < BESIDE).any():
            return '잡을 물건'
        if self.loose and (self.hung(joints) < self.away).any():
            return '매달린 물건이 주변'
        balls, size, tips = body_balls(joints, self.width)
        gaps = self.scene.gap(balls, size)
        if self.held is not None:
            hand = hand_of(joints)
            carried = np.einsum('nij,mj->nmi', hand[:, :3, :3], self.held[0]) + hand[:, None, :3, 3]
            gaps = np.concatenate([gaps, self.scene.gap(carried, np.zeros(len(self.held[0])))], 1)
            tips = np.r_[tips, np.ones(len(self.held[0]), bool)]
        for name in self.touch:
            gaps[:, tips, self.scene.names.index(name)] = np.inf
        return self.scene.names[int(gaps.min((0, 1)).argmin())]

    def straight(self, start, goal):
        """start에서 goal까지 곧장 갈 수 있으면 True다."""
        count = int(np.ceil(np.abs(goal - start).max() / STEP)) + 1
        return bool(self.free(np.linspace(start, goal, count + 1)).all())

    def plan(self, start, goal, limit=1500):
        """start에서 goal까지 지나갈 자세들을 반환한다. 못 찾으면 ValueError를 낸다."""
        start, goal = np.array(start, float), np.array(goal, float)
        for name, joints in (('출발', start), ('도착', goal)):
            if not self.free(joints[None])[0]:
                raise ValueError(f'{name} 자세가 {self.nearest(joints[None])}에 너무 가깝습니다')
        if self.straight(start, goal):
            note('route', trees=[], path=np.array([start, goal]), found=True)
            return np.array([start, goal])
        trees, self.missed = [([start], [-1]), ([goal], [-1])], []
        low, high = np.minimum(start, goal) - np.radians(60), np.maximum(start, goal) + np.radians(60)
        low, high = np.maximum(low, SPARE - ANGLE), np.minimum(high, ANGLE - SPARE)
        for turn in range(limit):
            mine, other = trees[turn % 2], trees[1 - turn % 2]
            aim = self.random.uniform(low, high) if self.random.random() > .2 else other[0][0]
            new = self.grow(mine, aim, np.radians(15))
            if new is None:
                continue
            nearest = int(np.abs(np.array(other[0]) - mine[0][new]).max(1).argmin())
            if self.straight(mine[0][new], other[0][nearest]):
                parts = self.trace(mine, new), self.trace(other, nearest)
                path = parts[0][::-1] + parts[1]
                path = np.array(path if turn % 2 == 0 else path[::-1])
                short = self.shorten(path)
                note('route', trees=[(np.array(nodes), parents) for nodes, parents in trees], path=short, found=True, missed=self.missed, checked=self.checked)
                return short
        note('route', trees=[(np.array(nodes), parents) for nodes, parents in trees], path=None, found=False, missed=self.missed, checked=self.checked)
        raise ValueError('부딪히지 않는 길을 찾지 못했습니다')

    def grow(self, tree, aim, reach):
        """나무에서 aim에 가장 가까운 마디를 reach만큼 뻗고, 새 마디의 번호를 반환한다."""
        nodes, parents = tree
        near = int(np.abs(np.array(nodes) - aim).max(1).argmin())
        far = np.abs(aim - nodes[near]).max()
        point = nodes[near] + (aim - nodes[near]) * min(1, reach / max(far, 1e-9))
        if self.upright is not None:
            point = self.level(point)
            if point is None or np.abs(point - nodes[near]).max() < np.radians(1):
                return None
        if not self.straight(nodes[near], point):
            self.missed.append((nodes[near], point))
            return None
        nodes.append(point)
        parents.append(near)
        return len(nodes) - 1

    def level(self, joints):
        """쥔 물건이 기울었으면 upright가 위를 보게 손만 돌린 관절 각도. 팔이 닿지 않으면 None이다."""
        hand = hand_of(joints)[0]
        if self.swing(hand[None, :3, :3])[0] <= .8:
            return joints
        up = hand[:3, :3] @ self.upright
        axis, angle = np.cross(up, [0, 0, 1.0]), np.arccos(np.clip(up[2], -1, 1))
        if angle > np.radians(60):
            return None
        hand[:3, :3] = Rotation.from_rotvec(axis / max(np.linalg.norm(axis), 1e-9) * angle).as_matrix() @ hand[:3, :3]
        answers = near_turns(solve_all(hand[None])[0, :2], joints)
        far = np.where(np.isfinite(answers).all(1), np.abs(np.nan_to_num(answers) - joints).max(1), np.inf)
        return answers[far.argmin()] if far.min() < np.radians(60) else None

    @staticmethod
    def trace(tree, index):
        """마디에서 뿌리까지의 자세들을 반환한다."""
        path = []
        while index >= 0:
            path.append(tree[0][index])
            index = tree[1][index]
        return path

    def shorten(self, path, tries=80):
        """길 위의 두 곳을 골라 곧장 갈 수 있으면 사이를 없앤다."""
        path = list(path)
        for _ in range(tries):
            if len(path) < 3:
                break
            a, b = sorted(self.random.choice(len(path), 2, replace=False))
            if b - a > 1 and self.straight(path[a], path[b]):
                path[a + 1:b] = []
        return np.array(path)


def slide(joints, move, count=None):
    """손의 방향을 지키며 베이스 기준 move(mm)만큼 곧게 가는 관절 각도들을 반환한다."""
    hand = hand_of(joints)[0]
    move = np.array(move, float)
    count = count or max(2, int(np.linalg.norm(move) / 5) + 1)
    path = [np.array(joints, float)]
    for part in np.linspace(0, 1, count + 1)[1:]:
        goal = hand.copy()
        goal[:3, 3] += move * part
        answer = follow(goal[None], path[-1][None])[0]
        if not np.isfinite(answer).all() or np.abs(answer - path[-1]).max() > np.radians(25):
            raise ValueError('곧게 움직이는 동안 팔이 닿지 않거나 관절이 갑자기 돕니다')
        path.append(answer)
    return np.array(path)


def corners(path):
    """이어 가던 방향이 30도 넘게 꺾이는 점의 번호들을 반환한다."""
    move = np.diff(path, axis=0)
    size = np.linalg.norm(move, axis=1)
    keep = np.flatnonzero(size > 1e-9)
    turn = [(move[a] @ move[b]) / (size[a] * size[b]) for a, b in zip(keep, keep[1:])]
    return [int(b) for b, value in zip(keep[1:], turn) if value < np.cos(np.radians(30))]


def timed(path, pace=PACE, smooth=False, step=.001):
    """길을 step초 간격의 관절 각도로 바꾼다. 각 구간은 멈춘 상태에서 출발해 멈춘다(5차 다항식).

    smooth면 구간을 나누지 않고 지나가되, 방향이 꺾이는 점에서는 멈춘다. 구간 시간은 식으로 어림한 뒤 실제로 나온
    속도, 가속도, 저크와 손의 가속도를 재서, 한계를 넘으면 그만큼 늘린다.
    """
    path = np.asarray(path, float)
    stops = [0, *corners(path), len(path) - 1] if smooth else range(len(path))
    result = [path[:1]]
    for first, last in zip(stops, stops[1:]):
        part = path[first:last + 1]
        far = np.maximum(np.abs(np.diff(part, axis=0)).sum(0), 1e-9)
        time = max((1.875 * far / (SPEED * pace)).max(), np.sqrt(5.774 * far / (ACCEL * pace)).max(),
                   np.cbrt(60 * far / JERK).max(), .05)
        curve = CubicSpline(np.linspace(0, 1, len(part)), part) if len(part) > 2 else None
        for _ in range(6):
            count = max(int(np.ceil(time / step)), 40)
            t = np.arange(1, count + 1) / count
            s = t ** 3 * (10 - 15 * t + 6 * t ** 2)
            points = curve(s) if curve else part[0] + (part[1] - part[0]) * s[:, None]
            over = excess(np.concatenate([part[:1], points]), pace, step)
            if over <= 1.001:
                break
            time = count * step * over * 1.01
        result.append(points)
    return np.concatenate(result)


def excess(points, pace, step):
    """step초 간격의 관절 각도가 한계를 지키려면 시간을 몇 배로 늘려야 하는지 반환한다. 1 이하면 지키고 있다."""
    every = 5                                                        # 5ms마다 잰다. 더 촘촘하면 반올림 오차가 커진다.
    points, gap = np.concatenate([points[:1]] * (3 * every) + [points] + [points[-1:]] * (3 * every))[::every], step * every
    speed = np.diff(points, axis=0) / gap
    force = np.diff(speed, axis=0) / gap
    shake = np.diff(force, axis=0) / gap
    hand = np.diff(hand_of(points)[:, :3, 3], n=2, axis=0) / gap ** 2 / 1000
    return max((np.abs(speed).max(0) / (SPEED * pace)).max(), np.sqrt((np.abs(force).max(0) / (ACCEL * pace)).max()),
               np.cbrt((np.abs(shake).max(0) / JERK).max()), np.sqrt(np.linalg.norm(hand, axis=1).max() / HAND_ACCEL))
