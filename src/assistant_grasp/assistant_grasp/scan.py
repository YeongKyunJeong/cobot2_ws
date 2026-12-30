"""책상을 여러 자세에서 찍은 사진을 하나로 합친다. 물건이 늘 같은 자리에 있다고 가정하지 않기 위한 첫 단계다.

1. 어디서 찍을지: 갈 수 있는 자세 가운데 아직 못 본 곳을 가장 많이 보는 자세를 차례로 고른다(최대 덮기).
2. 물건: 사진마다 잰 위치를 같은 물건끼리 묶고, 믿을 수 있는 값들의 중앙값을 쓴다.
3. 장애물: 모든 점을 칸마다의 높이로 모아, 충돌 검사에 쓸 상자로 바꾼다. 못 본 칸은 따로 알린다.

길이는 mm이며 로봇에는 접근하지 않는다.
"""
from dataclasses import dataclass, field

import cv2
import numpy as np

from .locate import cloud, locate, steady, stick
from .trace import note

CELL = 10                                           # 장애물 지도의 칸
AREA = np.array([[-100, 920], [-630, 320]])         # 살필 범위(x, y). 두 책상을 덮는다.
SAME = 40                                           # 이 거리 안이면 같은 물건으로 본다.
FAR = 650                                           # 이보다 먼 깊이는 오차가 커서 쓰지 않는다.


@dataclass
class Item:
    """합친 물건 하나. spread는 사진마다 잰 위치가 흩어진 정도, views는 쓴 사진 수다."""

    name: str
    center: np.ndarray
    yaw: float
    size: np.ndarray
    floor: float
    spread: float
    views: int
    axis: np.ndarray = None      # 세워진 막대일 때 (아래 끝, 위 끝)


@dataclass
class Scan:
    """합친 결과. height는 칸마다의 높이이고 못 본 칸은 NaN이다."""

    items: list
    height: np.ndarray
    skipped: list = field(default_factory=list)


def cells(points):
    """점이 들어가는 칸 번호와, 범위 안인지를 반환한다."""
    index = np.floor((points[:, :2] - AREA[:, 0]) / CELL).astype(int)
    shape = ((AREA[:, 1] - AREA[:, 0]) / CELL).astype(int)
    return index, ((index >= 0) & (index < shape)).all(1), shape


def own_body(points, hand):
    """로봇 자신의 그리퍼가 찍힌 점인지 반환한다. hand는 손목 끝(link_6) 자세다."""
    local = (points - hand[:3, 3]) @ hand[:3, :3]
    return (np.hypot(local[:, 0], local[:, 1]) < 130) & (local[:, 2] < 260)


def merge(shots, finder):
    """사진들을 합쳐 Scan을 반환한다.

    shots는 (사진, 깊이들, 렌즈, 손목 자세, 카메라 자세)의 목록이고, finder는 사진에서 물건 영역을 찾는 함수다.
    """
    return combine([look(shot, finder) for shot in shots])


def look(shot, finder):
    """사진 한 장에서 ([(물건 이름, 잰 값)], [(못 잰 물건 이름, 이유)], 칸마다의 높이)를 구한다. 다른 사진 없이 계산할 수 있다."""
    image, depths, lens, hand, camera = shot
    seen, skipped, shape = [], [], cells(np.zeros((1, 3)))[2]
    depth = steady(depths)
    depth[depth > FAR] = 0
    points, found = cloud(depth, lens, camera), finder(image)
    note('cloud', points=points[::3, ::3].astype(np.float32), colors=image[::3, ::3])
    every = np.zeros(depth.shape, bool)
    for one in found:
        every |= np.asarray(one.mask, bool)
    for one in found:
        try:
            seen.append((one.name, measure(points, one, every)))
        except ValueError as error:
            skipped.append((one.name, str(error)))
    grow = cv2.dilate(every.astype(np.uint8), np.ones((9, 9), np.uint8)) > 0
    rest = points[np.isfinite(points).all(-1) & ~grow]               # 찾은 물건은 장애물 지도에서 뺀다.
    rest = rest[~own_body(rest, hand)]
    index, good, _ = cells(rest)
    layer = np.full(shape, np.nan)
    order = np.argsort(rest[good][:, 2])
    rows = index[good][order]
    flat, count = np.unique(rows[:, 0] * shape[1] + rows[:, 1], return_counts=True)
    # 칸마다 높은 쪽 5%를 버려 튀는 점 하나가 장애물이 되지 않게 한다.
    group = np.argsort(rows[:, 0] * shape[1] + rows[:, 1], kind='stable')
    heights, starts = rest[good][order][group][:, 2], np.r_[0, np.cumsum(count)[:-1]]
    enough = count >= 8
    layer.flat[flat[enough]] = heights[starts[enough] + (count[enough] * .95).astype(int)]
    return seen, skipped, layer


def combine(looks):
    """사진마다 구한 look의 결과들을 합쳐 Scan을 만든다."""
    seen = [(name, number, *item) for number, (items, _, _) in enumerate(looks) for name, item in items]
    skipped = [(number, *one) for number, (_, missed, _) in enumerate(looks) for one in missed]
    stack = np.stack([layer for _, _, layer in looks])
    height = np.full(stack.shape[1:], np.nan)
    known = np.isfinite(stack).any(0)
    height[known] = np.nanmedian(stack[:, known], 0)
    # 한 사진에서만 높게 보인 칸은 두 번째로 높은 값을 써서 움직인 물건이나 튀는 점을 줄인다.
    twice = np.isfinite(stack).sum(0) >= 2
    if twice.any():
        height[twice] = np.sort(np.where(np.isfinite(stack), stack, -np.inf), 0)[-2][twice]
    return Scan(join(seen), height, skipped)


def measure(points, one, every):
    """한 사진의 물건 하나를 재서 (가운데, 방향, 크기, 바닥, 막대의 양 끝)을 반환한다. 믿을 수 없으면 ValueError다."""
    if one.name == 'pen':
        line = stick(points, one.mask)
        if line.share < .6:
            raise ValueError('막대에 맞는 점이 적습니다')
        if line.direction[2] > .5:                                   # 컵에 세워져 있다.
            x, y = line.direction[:2]
            return (line.low + line.high) / 2, float(np.arctan2(y, x)), np.zeros(3), 0.0, np.array([line.low, line.high])
    thing = locate(points, one.mask, every)
    if thing.reason:
        raise ValueError(thing.reason)
    return thing.center, thing.yaw, thing.size, thing.floor, None


def join(seen):
    """같은 이름이고 가까이 있는 측정값을 묶어 Item 목록으로 만든다. 가장 많이 모인 곳부터 묶는다."""
    items = []
    for name in dict.fromkeys(one[0] for one in seen):
        mine = [one for one in seen if one[0] == name]
        # 세워진 막대는 사진마다 보이는 아래 끝이 다르므로 윗끝으로 비교한다.
        spots = np.array([one[6][1] if one[6] is not None else one[2] for one in mine])
        left = np.ones(len(mine), bool)
        while left.any():
            near = (np.linalg.norm(spots[:, None] - spots[None], axis=2) < SAME) & left & left[:, None]
            group = near[near.sum(1).argmax()]
            left &= ~group
            ones, middle = [mine[k] for k in np.flatnonzero(group)], np.median(spots[group], 0)
            turn = np.array([one[3] for one in ones]) * 2             # 180도 돌아도 같은 방향이다.
            yaw = float(np.arctan2(np.median(np.sin(turn)), np.median(np.cos(turn))) / 2)
            axis = None if ones[0][6] is None else np.median([one[6] for one in ones if one[6] is not None], 0)
            items.append(Item(name, np.median([one[2] for one in ones], 0), yaw, np.median([one[4] for one in ones], 0),
                              float(np.median([one[5] for one in ones])),
                              float(np.median(np.linalg.norm(spots[group] - middle, axis=1)) * 1.48), len(ones), axis))
    return items


def boxes(height, floor=25, step=20, block=4):
    """높이 지도를 충돌 검사용 상자로 바꾼다. floor보다 높은 칸을 비슷한 높이끼리 직사각형으로 묶는다."""
    level = np.where(np.nan_to_num(height, nan=-1) > floor, np.ceil(np.nan_to_num(height) / step), 0).astype(int)
    result, left = {}, level > 0
    while left.any():
        i, j = np.argwhere(left)[0]
        same = left & (np.abs(level - level[i, j]) <= 1)
        wide = 1
        while j + wide < level.shape[1] and same[i, j + wide]:
            wide += 1
        tall = 1
        while i + tall < level.shape[0] and same[i + tall, j:j + wide].all():
            tall += 1
        part = level[i:i + tall, j:j + wide]
        top = part.max() * step
        low = AREA[:, 0] + np.array([i, j]) * CELL
        size = np.array([tall, wide]) * CELL
        left[i:i + tall, j:j + wide] = False
        result[f'seen_{len(result)}'] = {'center': [*(low + size / 2), top / 2], 'size': [*size, top]}
    return result


def choose_views(shown, need=.97, most=6):
    """칸을 볼 수 있는지의 표 (자세, 칸)에서 적은 자세로 많이 보는 조합을 욕심쟁이로 고른다. 고른 번호를 반환한다."""
    chosen, covered = [], np.zeros(shown.shape[1], bool)
    reachable = shown.any(0).sum()
    while len(chosen) < most and covered.sum() < need * reachable:
        best = int((shown & ~covered).sum(1).argmax())
        if not (shown[best] & ~covered).any():
            break
        chosen.append(best)
        covered |= shown[best]
    return chosen
