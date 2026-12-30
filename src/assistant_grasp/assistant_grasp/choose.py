"""물건을 어디서 어떻게 잡을지 고른다. 집을 때와 놓을 때를 함께 검사해 가장 약한 조건이 가장 좋은 후보를 뽑는다.

1. 마주 보는 두 면을 손가락이 누르는 후보를 빠짐없이 만든다(antipodal grasp).
2. 후보마다 집는 자세와 놓는 자세에서 관절 각도를 모두 풀고, 관절 여유와 주변까지의 거리를 잰다.
   팔은 HOME과 같은 모양(어깨는 앞, 팔꿈치는 위)만 쓴다. 뒤집히는 길에는 멈추기 쉬운 특이점이 있다.
3. 조건마다 "필요한 만큼의 몇 배인지"를 구해 가장 작은 값을 점수로 삼는다(max-min). 한 조건이 나쁘면 다른
   조건이 좋아도 뽑히지 않는다.
"""
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import yaml

from .gripper import fingertip
from .reach import Scene, clearance, near_turns, room, solve_all
from .trace import note, watched

CONFIG = Path(__file__).parents[1] / 'config' / 'scene.yaml'
ON_DESK = ('student_desk', 'post_near', 'post_far', 'rail', 'left_near', 'left_far', 'left_rail', 'desk_book')      # 학생 책상과 함께 움직이는 상자
PAD = np.array([20.0, 40.0])          # 손끝 패드의 폭과 길이
GRAVITY = 9.81
DEEPEST = 55                          # 손가락을 넣을 수 있는 깊이
DEEP = 8                              # 둥근 막대는 손끝이 가운데 줄을 이만큼 지나야 튼튼하다. 2mm로는 Gazebo에서 20번 중 17번 놓쳤다.
SHIFT = 5                             # 막대가 길이 방향으로 이만큼 어긋나 있어도 패드가 다 닿아야 한다(위치 오차의 2배).
BACK = 60                             # 다가가고 물러나는 직선의 길이
FULL = {'간격': 15, '벌림': 7.5, '관절': .15, '이동': .3, '미끄러짐': 1, '돌아감': 1, '꺾임': 1, '접촉': .35}   # 이만큼이면 충분하다고 보는 값


def load_scene():
    """배치 설정을 읽는다. 학생 책상과 그 위의 것들은 책상이 옮겨진 만큼(desk_moved) 함께 옮긴다."""
    scene = yaml.safe_load(CONFIG.read_text(encoding='utf-8'))
    shift = scene.get('desk_moved', [0, 0])
    for spot in [scene['boxes'][name]['center'] for name in ON_DESK] + [
            place['at'] for place in scene['places'].values() if place['floor'] == 'student_desk']:
        spot[0], spot[1] = spot[0] + shift[0], spot[1] + shift[1]
    return scene


def pose_at(at, turn):
    """위치와 (yaw, pitch, roll) 도에서 4×4 자세를 만든다. turn이 3×3이면 물건의 세 축으로 쓴다."""
    if np.ndim(turn) == 2:
        pose = np.eye(4)
        pose[:3, :3], pose[:3, 3] = np.array(turn, float).T, at
        return pose
    yaw, pitch, roll = np.radians(turn)
    cy, sy, cp, sp, cr, sr = np.cos(yaw), np.sin(yaw), np.cos(pitch), np.sin(pitch), np.cos(roll), np.sin(roll)
    pose = np.eye(4)
    pose[:3, :3] = (np.array([[cy, -sy, 0], [sy, cy, 0], [0, 0, 1]]) @ np.array([[cp, 0, sp], [0, 1, 0], [-sp, 0, cp]])
                    @ np.array([[1, 0, 0], [0, cr, -sr], [0, sr, cr]]))
    pose[:3, 3] = at
    return pose


@dataclass
class Grasps:
    """잡는 후보들. hand는 물건 기준 손 자세 (N, 4, 4)이고 나머지는 후보마다의 값이다."""

    hand: np.ndarray
    width: np.ndarray        # 쥔 폭
    patch: np.ndarray        # 패드 가운데 물건에 닿는 비율
    arm: np.ndarray          # 물건의 무게중심에서 쥔 곳까지의 벡터 (N, 3), 물건 기준
    span: np.ndarray         # 닿은 곳의 길이 (N, 2): 손끝이 나아가는 쪽과 그 옆쪽(mm)


def candidates(size, hand, barrel=False, centered=False, turns=10):
    """상자 모양 물건을 마주 보는 면에서 잡는 모든 후보를 만든다. barrel이면 둥근 막대라 둘레 어느 쪽에서나 잡고, centered면 긴 변의
    가운데만 잡는다. turns는 손을 돌려 보는 간격(도)이다."""
    size, found = np.array(size, float), []
    half = size / 2
    for close in range(3):
        if size[close] > hand['opening'] - 2 * hand['spare']:
            continue
        one, two = [axis for axis in range(3) if axis != close]
        # 손끝이 갈 수 있는 곳을 면 위에 격자로 둔다. 면을 조금 지나쳐도 패드가 닿아 있으면 된다.
        # 얇은 쪽은 손끝이 몇 mm만 어긋나도 바닥에 닿거나 헛잡으므로 촘촘하게 둔다.
        lines = [np.linspace(-half[k] - 5, half[k] + 5, int((size[k] + 10) / (1.5 if size[k] < 15 else 3 if size[k] < 40 else 10)) + 1)
                 for k in (one, two)]
        if centered and one == 0:
            lines[0] = np.zeros(1)
        tips = np.zeros((len(lines[0]) * len(lines[1]), 3))
        tips[:, one], tips[:, two] = (part.ravel() for part in np.meshgrid(*lines))
        for angle in np.radians(np.arange(0, 360, turns)):
            into = np.zeros(3)                                       # 손끝이 나아가는 방향
            into[one], into[two] = np.cos(angle), np.sin(angle)
            along = np.zeros(3)
            along[one], along[two] = -np.sin(angle), np.cos(angle)
            # 패드가 덮은 곳 가운데 실제로 물건이 있는 비율
            u, v = np.meshgrid(np.linspace(-.5, .5, 7) * PAD[0], np.linspace(0, 1, 9) * PAD[1])
            spots = tips[:, None] + (along * u.reshape(-1, 1) - into * v.reshape(-1, 1))
            on = (np.abs(spots[..., [one, two]]) <= half[[one, two]] + 1e-6).all(2)
            # 손끝에서 거꾸로 나와 물건 밖까지의 거리. 이보다 깊으면 손가락의 굵은 마디가 물건에 닿는다.
            with np.errstate(divide='ignore', invalid='ignore'):
                out = np.where(into[[one, two]] != 0, (tips[:, [one, two]] + np.sign(into[[one, two]]) * half[[one, two]])
                               / into[[one, two]], np.inf).min(1)
            use = (on.mean(1) >= .05) & (out <= DEEPEST)
            share, spots, on = on.mean(1)[use], spots[use], on[use]
            middle = (spots * on[..., None]).sum(1) / on.sum(1)[:, None]
            # 닿은 곳이 두 방향으로 얼마나 긴지. 길수록 꺾이는 힘을 잘 버틴다.
            span = np.stack([(np.where(on, line.ravel(), -np.inf).max(1) - np.where(on, line.ravel(), np.inf).min(1))
                             for line in (v, u)], 1)
            if barrel:
                # 둥근 막대는 가운데 줄에서만 패드에 닿는다. 그 줄이 패드 안에 든 길이와, 손끝까지 남은 깊이를 본다.
                share, middle = line_touch(tips[use], into, along, one, half)
            for side in (1, -1):                                     # 180도 돌린 손도 다른 후보다.
                x = np.zeros(3)
                x[close] = side
                pose = np.broadcast_to(np.eye(4), (len(share), 4, 4)).copy()
                pose[:, :3, :3] = np.c_[x, np.cross(into, x), into]
                pose[:, :3, 3] = tips[use] - into * fingertip(size[close])   # 벌어진 만큼 물러난 손끝을 되돌린다.
                found.append((pose, np.full(len(share), size[close]), share, middle, span))
    if not found:
        raise ValueError('그리퍼로 잡을 수 있는 면이 없습니다')
    result = Grasps(*(np.concatenate(part) for part in zip(*found)))
    if not barrel:
        return result
    keep, parts = np.abs(result.hand[:, 1, 0]) > .5, []               # y축으로 잡는 후보를 긴 축(x) 둘레로 돌린다.
    for angle in np.radians(np.arange(0, 180, 15)):
        turn = np.eye(4)
        turn[1:3, 1:3] = [[np.cos(angle), -np.sin(angle)], [np.sin(angle), np.cos(angle)]]
        parts.append((turn @ result.hand[keep], result.width[keep], result.patch[keep], result.arm[keep] @ turn[:3, :3].T,
                      result.span[keep]))
    return Grasps(*(np.concatenate(part) for part in zip(*parts)))


def line_touch(tips, into, along, axis, half):
    """막대의 가운데 줄(axis)이 패드에 닿는 (정도 0~1에 접촉 기준을 곱한 값, 닿은 곳의 가운데)를 반환한다.

    막대가 길이 방향으로 SHIFT만큼 어긋나 있어도 닿는 길이를 쓴다. 깊이는 힘이 걸리는 두 줄(가운데에서 5mm) 가운데
    얕은 쪽이다. 한 모서리만 걸친 것은 닿은 것으로 보지 않는다.
    """
    place = np.linspace(-half[axis] - SHIFT, half[axis] + SHIFT, 81)
    line = np.zeros((81, 3))
    line[:, axis] = place
    from_tip = line - tips[:, None]
    depth, wide = -(from_tip @ into), from_tip @ along
    on = (depth >= 0) & (depth <= PAD[1]) & (np.abs(wide) <= PAD[0] / 2)
    real = on & (np.abs(place) <= half[axis])
    middle = np.where(real.any(1)[:, None], (line * real[..., None]).sum(1) / np.maximum(real.sum(1), 1)[:, None], tips)
    length = np.min([(on & (np.abs(place + move) <= half[axis])).sum(1) for move in (-SHIFT, 0, SHIFT)], 0) * (place[1] - place[0])
    slope, near = along[axis], []
    for side in (-5, 5):                                             # 두 줄에서 막대가 손끝보다 얼마나 안쪽에 있는지
        if abs(slope) < .3:                                          # 막대가 손끝 방향으로 누워 있으면 두 줄에 닿지 않는다.
            return np.zeros(len(tips)), middle
        spot = tips[:, axis] + (side + tips @ along - tips[:, axis] * slope) / slope
        point = np.zeros((len(tips), 3))
        point[:, axis] = spot
        inside = np.where(np.abs(spot) <= half[axis], -((point - tips) @ into), 0)
        near.append(np.where(inside <= PAD[1], inside, 0))
    deep = np.maximum(np.min(near, 0), 0)
    return FULL['접촉'] * np.minimum(length / PAD[0], 1) * np.minimum(deep / DEEP, 1), middle


def hold(grasps, thing, hand, up):
    """쥔 물건이 미끄러지거나, 돌거나, 꺾이지 않을 여유를 차례로 반환한다. 1이면 필요한 만큼이다.

    마찰력은 양쪽 패드의 합이고, 돌아감은 닿은 넓이의 마찰이 버티는 비틀림이다. 물건 옆면에 닿은 길이가
    버티는 힘은 세지 않아 실제보다 작게 나온다. up은 물건 기준의 위쪽이다.
    """
    weight = thing['mass'] * GRAVITY * hand['safety']
    grip = 2 * hand['friction'] * thing['force']
    close = grasps.hand[:, :3, 0]
    moment = np.cross(grasps.arm, up)                                # 무게가 만드는 비틀림의 축과 팔 길이(mm)
    twist = np.abs((moment * close).sum(1))
    radius = np.sqrt(grasps.patch * PAD.prod() / np.pi) * 2 / 3
    # 꺾임은 누르는 힘이 닿은 곳의 한쪽 끝으로 몰리면서 버틴다. 최대는 힘 × 닿은 길이의 절반이다.
    bend = np.abs(np.stack([(moment * grasps.hand[:, :3, 1]).sum(1), (moment * grasps.hand[:, :3, 2]).sum(1)], 1))
    # 옮기다 보면 물건이 기운다. 20도 기울어도 1.5배의 여유로 버텨야 한다.
    turned = np.einsum('nij,ni->nj', grasps.hand[:, :3, :3], grasps.arm)
    bend = np.maximum(bend, np.abs(turned[:, [2, 1]]) * np.sin(np.radians(20)) * 1.5 / hand['safety'])
    firm = (thing['force'] * grasps.span / 2 / np.maximum(weight * bend, 1e-6)).min(1)
    return np.full(len(twist), grip / weight), grip * radius / np.maximum(weight * twist, 1e-6), firm


def swing_limit(patch, span, thing, hand):
    """옮기는 동안 무게중심이 벗어나도 되는 거리(mm)를 (돌아감, 꺾임 두 방향)으로 반환한다."""
    grip = 2 * hand['friction'] * thing['force'] * np.sqrt(patch * PAD.prod() / np.pi) * 2 / 3
    weight = thing['mass'] * GRAVITY * min(1.5, hand['safety'])
    return np.array([grip / weight, *(thing['force'] * span / 2 / weight)])


def openings(thing_width, hand):
    """다가갈 때 벌려 볼 폭들. 좁으면 물건을, 넓으면 옆 물건을 치기 쉬워 둘이 균형을 이루는 폭을 고른다."""
    return [width for width in thing_width + 2 * np.array([4, 6, 8, 11, 15, 20]) if width <= hand['opening']]


class Side:
    """물건이 한 자세로 있을 때의 후보들. 싼 계산(관절, 쥐는 힘)은 한꺼번에, 비싼 충돌 계산은 필요한 것만 한다."""

    def __init__(self, grasps, thing, pose, scene, config, floor, start, keep, leave=None, rests=False, pivots=False):
        """후보마다 관절 각도 두 가지(손목을 뒤집은 것)를 풀고, 충돌을 뺀 점수의 윗값 bound를 구한다."""
        self.grasps, self.scene, self.floor, self.hand = grasps, scene, floor, config['hand']
        self.leave = leave                                           # 물러나는 방향(mm). 없으면 손끝이 온 길로 되돌아간다.
        count = len(grasps.width)
        self.goals = pose @ grasps.hand
        slip, twist, bend = hold(grasps, thing, self.hand, pose[..., 2, :3])      # 물건 기준의 위쪽
        if pivots:                                                   # 손안에서 돌아도 된다.
            twist = np.full(count, np.inf)
        if rests:                                                    # 반대쪽 끝이 바닥에 얹혀 있으면 꺾이지 않는다.
            bend = np.full(count, np.inf)
        self.score = {'미끄러짐': slip, '돌아감': twist, '꺾임': bend, '접촉': grasps.patch}
        # 다 쥔 손끝이 바닥보다 floor만큼 위에 있어야 한다. 기울면 패드 모서리가 더 내려간다. 바닥이 없으면 충돌만 본다.
        self.lean, self.height = np.abs(self.goals[:, 2, 0]), np.full(count, np.inf)
        if floor:
            index = scene.names.index(floor)
            drop = np.array([fingertip(width) for width in grasps.width])
            tip = self.goals[:, 2, 3] + self.goals[:, 2, 2] * drop
            self.height = (tip - scene.center[index, 2] - scene.half[index, 2] - self.hand['floor']
                           - np.abs(self.goals[:, 2, 1]) * PAD[0] / 2)
        good = np.flatnonzero(keep & (grasps.patch >= .04) & (slip >= 1) & (twist >= 1) & (bend >= 1) & (self.height >= self.lean * (openings(0, self.hand)[0] / 2 + 15)))
        self.joints, self.room = np.full((count, 2, 6), np.nan), np.full((count, 2), -1.0)
        if len(good):
            answers = near_turns(solve_all(self.goals[good])[:, :2], start[good].T[..., None])
            solved = np.isfinite(answers).all(2)
            self.joints[good] = answers
            self.room[good] = np.where(solved, room(np.nan_to_num(answers)), -1)
        fixed = np.minimum.reduce([value / FULL[name] for name, value in self.score.items()])
        self.bound = np.minimum(np.minimum(self.room / FULL['관절'], fixed[:, None]), 1)
        self.gap, self.opened = np.full((count, 2), np.nan), np.zeros((count, 2))

    def measure(self, which, rank):
        """후보들의 충돌 여유와 벌릴 폭을 계산해 둔다. 물러난 자리와 그 중간에서도 잰다."""
        todo = np.unique(np.stack([which, rank], 1)[np.isnan(self.gap[which, rank])], axis=0)
        for width in np.unique(self.grasps.width[todo[:, 0]]):
            mine, turn = todo[self.grasps.width[todo[:, 0]] == width].T
            now, path, bad = self.joints[mine, turn], [], np.zeros(len(mine), bool)
            for part in (0, 1 / 3, 1) if self.leave is None else np.linspace(0, 1, 5):
                moved = self.goals[mine].copy()
                moved[:, :3, 3] += (moved[:, :3, 2] * -BACK if self.leave is None else np.array(self.leave, float)) * part
                away = follow(moved, np.nan_to_num(path[-1])) if part else now
                bad |= ~np.isfinite(away).all(1) | (room(np.nan_to_num(away)) <= 0)
                path.append(np.nan_to_num(away))
            best, gaps, opens = np.full(len(mine), -1.0), np.full(len(mine), -1.0), np.zeros(len(mine))
            for opened in openings(width, self.hand):
                fits = np.flatnonzero(~bad & (self.lean[mine] * (opened / 2 + 15) <= self.height[mine]))
                if not len(fits):
                    continue
                gap = np.min([clearance(away[fits], opened, self.scene, touch=[self.floor] if self.floor else []) for away in path], 0)
                bad[fits[gap <= 0]] = True                           # 좁게 벌려도 닿으면 넓게 벌려 볼 필요가 없다.
                value = np.minimum(gap / FULL['간격'], (opened - width) / 2 / FULL['벌림'])
                better = value > best[fits]
                best[fits[better]], gaps[fits[better]], opens[fits[better]] = value[better], gap[better], opened
            self.gap[mine, turn], self.opened[mine, turn] = gaps, opens


def follow(hands, start):
    """손 자세마다 start 관절 각도에서 가장 가까운 답을 반환한다. 팔이 갑자기 뒤집히는 답은 NaN이다."""
    answers = solve_all(hands)
    turned = answers - start[:, None]
    turned = (turned + np.pi) % (2 * np.pi) - np.pi
    far = np.nan_to_num(np.abs(turned).max(2), nan=9)
    best = far.argmin(1)
    rows = np.arange(len(hands))
    result = start + turned[rows, best]
    result[(far[rows, best] > 1.0) | (np.abs(result) > np.radians([360, 95, 135, 360, 135, 360])).any(1)] = np.nan
    return result


@dataclass
class Choice:
    """고른 방법. 관절 각도는 라디안, 점수는 조건마다 (집을 때, 놓을 때)의 작은 쪽이다."""

    score: float
    grasp: np.ndarray        # 물건 기준 손 자세
    width: float
    opened: tuple            # (집기 전에 벌릴 폭, 놓을 때 벌릴 폭)
    pick: np.ndarray
    place: np.ndarray
    detail: dict
    load: tuple              # (쥔 곳에서 무게중심까지, 벗어나도 되는 거리 셋, 쥔 곳). 손 기준이다.
    weakest: str
    tried: int
    usable: int


def choose(thing, pick_pose, place_poses, pick_floor, place_floor, scene, config, start=np.radians([0, 0, 90, 0, 90, 0]),
           count=1, leave=None, rests=False, allow=None, pivots=False):
    """집는 자세와 놓아도 되는 자세들에서 가장 좋은 방법 count개를 점수 순서로 반환한다.

    충돌을 뺀 점수의 윗값이 큰 것부터 충돌을 계산한다. 남은 것의 윗값이 이미 찾은 점수보다 낮으면 더 볼 필요가 없다
    (가지치기). 그래서 결과는 모두 계산했을 때와 같다.
    leave는 놓은 뒤 물러나는 방향(mm)이고, 없으면 손끝이 온 길로 되돌아간다.
    놓을 자세는 후보들을 받아 후보마다의 자세 (N, 4, 4)를 돌려주는 함수여도 된다. pivots면 놓을 때 물건이 손안에서 돌아도 된다.
    rests가 True면 놓을 때, 'both'면 집을 때 물건의 반대쪽 끝이 바닥에 얹혀 있어 꺾이지 않는다. allow는 후보들을 받아 써도 되는 것을 True로 돌려주는 함수다.
    """
    grasps = candidates(thing['size'], config['hand'], thing.get('round', False), thing.get('above', False), thing.get('turns', 10))
    grasps.arm = grasps.arm - np.array(thing.get('com', [0, 0, 0]), float)      # 무게중심이 가운데가 아닌 물건
    total = len(grasps.width)
    if thing.get('above') and allow is None:
        allow = straight_down
    first = Side(grasps, thing, pick_pose, scene, config, pick_floor, np.broadcast_to(start, (total, 6)),
                 np.ones(total, bool) if allow is None else allow(grasps), rests=rests == 'both')
    first.room = np.minimum(first.room, 1)
    travel = 1 - np.abs(first.joints - start).max(2) / np.pi
    first.bound = np.minimum(first.bound, np.nan_to_num(travel, nan=-1) / FULL['이동'])
    able = (first.bound > 0).any(1)
    sides, pairs = [], []
    lead = np.where(np.isfinite(first.joints[:, :1]), first.joints[:, :1], first.joints[:, 1:])[:, 0]
    for number, pose in enumerate(place_poses):
        second = Side(grasps, thing, pose(grasps) if callable(pose) else pose, scene, config, place_floor, np.nan_to_num(lead), able, leave, rests is True, pivots)
        sides.append(second)
        for one in range(2):
            for two in range(2):
                moved = 1 - np.abs(second.joints[:, two] - first.joints[:, one]).max(1) / np.pi
                bound = np.minimum.reduce([first.bound[:, one], second.bound[:, two],
                                           np.nan_to_num(moved, nan=-1) / FULL['이동']])
                good = np.flatnonzero(bound > 0)
                pairs.append(np.stack([bound[good], good, np.full(len(good), number), np.full(len(good), one),
                                       np.full(len(good), two), moved[good]], 1))
    pairs = np.concatenate(pairs)
    pairs, found = pairs[np.argsort(-pairs[:, 0], kind='stable')], []
    for at in range(0, len(pairs), 200):
        if len(found) >= count and sorted((-one[0] for one in found))[count - 1] <= -pairs[at, 0]:
            break
        batch = pairs[at:at + 200]
        which, number, one, two = batch[:, 1:5].astype(int).T
        first.measure(which, one)
        good = first.gap[which, one] > 0
        for k in np.unique(number[good]):
            mine = good & (number == k)
            sides[k].measure(which[mine], two[mine])
        for row in np.flatnonzero(good):
            index, a, b, second = which[row], one[row], two[row], sides[number[row]]
            if second.gap[index, b] <= 0:
                continue
            values = {'간격': min(first.gap[index, a], second.gap[index, b]),
                      '벌림': (min(first.opened[index, a], second.opened[index, b]) - grasps.width[index]) / 2,
                      '관절': min(first.room[index, a], second.room[index, b]),
                      '이동': min(batch[row, 5], travel[index, a]),
                      **{name: min(first.score[name][index], second.score[name][index]) for name in first.score}}
            parts = {name: min(values[name] / FULL[name], 1) for name in FULL}
            # 가장 약한 조건이 같으면 나머지의 평균이 큰 쪽을 고른다.
            found.append((min(parts.values()), np.mean(list(parts.values())), row + at, Choice(
                float(min(parts.values())), grasps.hand[index], float(grasps.width[index]),
                (float(first.opened[index, a]), float(second.opened[index, b])), first.joints[index, a],
                second.joints[index, b], {name: round(float(value), 2) for name, value in values.items()},
                (grasps.hand[index, :3, :3].T @ -grasps.arm[index],
                 swing_limit(grasps.patch[index], grasps.span[index], thing, config['hand']),
                 grasps.hand[index, :3, :3].T @ (grasps.arm[index] + np.array(thing.get('com', [0, 0, 0]), float) - grasps.hand[index, :3, 3])),
                min(parts, key=parts.get), total, 0)))
    if watched():
        show_grasps(grasps, thing, pick_pose, scene, first, sides, pairs, found)
    if not found:
        raise ValueError(f'후보 {total}개 가운데 집고 놓을 수 있는 것이 없습니다')
    result = [one[3] for one in sorted(found, key=lambda one: (-one[0], -one[1], one[2]))[:count]]
    for one in result:
        one.usable = len(found)
    return result


def straight_down(grasps):
    """똑바로 내려와 긴 옆면의 가운데를 쥐는 후보만 True다."""
    return (grasps.hand[:, 2, 2] < -.999) & (np.abs(grasps.hand[:, 1, 0]) > .999) & (np.abs(grasps.hand[:, 0, 3]) <= 6)


def show_grasps(grasps, thing, pose, scene, first, sides, pairs, found):
    """후보마다 어떻게 됐는지를 계산 과정 창에 보낸다. 0 팔이 안 닿거나 힘이 모자람, 1 부딪힘, 2 더 볼 필요가 없어 건너뜀, 3 가능."""
    state = np.zeros(len(grasps.width), int)
    state[np.unique(pairs[:, 1].astype(int))] = 2
    for side in (first, *sides):
        tried = ~np.isnan(side.gap)
        state[(tried.any(1)) & ~(side.gap > 0).any(1) & (state == 2)] = 1
    ways = [int(pairs[one[2], 1]) for one in found]
    state[ways] = 3
    drop = np.array([fingertip(width) for width in grasps.width])
    hands = pose @ grasps.hand
    order = sorted(found, key=lambda one: (-one[0], -one[1], one[2]))
    best = order[0][3] if order else None
    some = np.unique(np.r_[np.linspace(0, len(pairs) - 1, min(len(pairs), 6000)).astype(int), [one[2] for one in found]]).astype(int)
    which, number, one, two = pairs[some, 1:5].astype(int).T
    ends = np.array([sides[k].joints[index, b] for k, index, b in zip(number, which, two)]).reshape(-1, 6)
    gaps = np.array([sides[k].gap[index, b] for k, index, b in zip(number, which, two)])
    values = {one[2]: one[0] for one in found}
    kinds = np.where(np.isin(some, [one[2] for one in found]), 3, np.where((first.gap[which, one] <= 0) | (gaps <= 0), 1, 2))
    note('grasps', pose=pose, size=thing['size'], boxes=(scene.names, scene.center, scene.half, scene.turn), state=state,
         tips=hands[:, :3, 3] + hands[:, :3, 2] * drop[:, None], into=hands[:, :3, 2],
         sides=hands[:, :3, 0], widths=grasps.width, moves=(first.joints[which, one], ends, kinds, which, np.array([values.get(row, 0.0) for row in some]), len(pairs)),
         best=None if best is None else (pose @ best.grasp, best.width, best.score, best.weakest))


def wide_side(size):
    """물건의 가장 긴 변이 몇 번째 축인지 반환한다."""
    return int(np.argmax(size))


def place_family(place):
    """놓아도 되는 자세들. flip이면 긴 변이 반대로 놓여도 되고, spin이면 어느 쪽으로 돌아도 된다."""
    if 'ends' in place:
        return [between(*place['ends'])]
    pose = pose_at(place['at'], place['turn'])
    room = place.get('room', [0, 0])                                 # 이만큼 옮겨 놓아도 되는 거리(x, y)
    if any(room):
        shifts = [(x, y) for x in {-room[0], 0, room[0]} for y in {-room[1], 0, room[1]}]
        alone = {key: value for key, value in place.items() if key != 'room'}
        return [move for x, y in shifts for move in place_family({**alone, 'at': np.add(place['at'], [x, y, 0])})]
    turns = range(0, 360, 30) if place.get('spin') else [0, 180] if place.get('flip') else [0]
    result = []
    for angle in np.radians(list(turns)):
        c, s = np.cos(angle), np.sin(angle)
        spun = pose.copy()
        spun[:3, :3] = np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]]) @ pose[:3, :3]
        result.append(spun)
        if place.get('spin') and place.get('flip'):                   # 위아래가 바뀌어도 된다.
            result.append(spun @ np.diag([-1.0, -1, 1, 1]))
    return result


def between(low, high):
    """아래 끝과 위 끝 사이에 놓인 막대의 자세를 만든다. 긴 변(x축)이 위 끝을 향한다."""
    low, high = np.array(low, float), np.array(high, float)
    x = (high - low) / np.linalg.norm(high - low)
    side = np.cross([0, 0, 1.0], x)
    y = side / np.linalg.norm(side) if np.linalg.norm(side) > 1e-6 else np.array([0, 1.0, 0])
    return pose_at((low + high) / 2, np.array([x, y, np.cross(x, y)]))


def without(config, *names):
    """이름을 뺀 배치를 Scene으로 만든다."""
    return Scene({name: spec for name, spec in config['boxes'].items() if name not in names})
