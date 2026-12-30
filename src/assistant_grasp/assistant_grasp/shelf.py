"""책장에 꽂힌 책의 책등과, 양옆에서 손가락이 들어갈 틈을 사진에서 잰다. 책이 어느 자리에 꽂혀 있어도 된다.

틈은 카메라에서 나간 광선이 지나간 곳만 비었다고 본다(공간 파내기). 광선이 닿지 않은 곳은 막힌 것으로 본다.
길이는 mm이며 여러 사진을 함께 쓸 수 있다.
"""
from dataclasses import dataclass

import numpy as np

from .locate import cloud, steady

CELL = 2.0                 # 틈을 재는 칸
DEEP = 56.0                # 책등에서 이만큼 안쪽까지 비어 있어야 손가락이 들어갈 수 있다.
SHADOW = 14.0              # 물건 바로 옆에서 깊이가 비는 폭. 두 적외선 카메라 중 하나만 보이는 곳이다.
SIDE = 110.0               # 책 가운데에서 이만큼 옆까지 살핀다.


@dataclass
class Spine:
    """책등. center는 책등 면의 가운데, into는 책장 안쪽, up은 책등의 길이 방향, side는 책등을 볼 때 오른쪽이다."""

    center: np.ndarray
    into: np.ndarray
    up: np.ndarray
    side: np.ndarray
    length: float
    left: float = 0.0            # 왼쪽과 오른쪽에 비어 있는 폭
    right: float = 0.0
    cover: bool = False          # 책등 면이 아니라 표지의 앞 모서리로 잰 것인지

    @property
    def lean(self):
        """수직에서 기운 각도(도)."""
        return float(np.degrees(np.arccos(np.clip(self.up[2], -1, 1))))


def big_plane(points, tolerance=3.0, tries=500, seed=0, standing=False):
    """점이 가장 많이 놓인 평면의 (법선, 맞는 점들)을 RANSAC으로 찾는다. standing이면 위를 보는 면은 뺀다."""
    random, best = np.random.default_rng(seed), None
    sample = points[random.choice(len(points), min(len(points), 4000), replace=False)]
    for _ in range(tries):
        a, b, c = sample[random.choice(len(sample), 3, replace=False)]
        normal = np.cross(b - a, c - a)
        size = np.linalg.norm(normal)
        if size < 30 or standing and abs(normal[2]) > .7 * size:
            continue
        near = np.abs((sample - a) @ normal / size) < tolerance
        if best is None or near.sum() > best.sum():
            best = near
    if best is None:
        raise ValueError('책이 서 있지 않습니다')
    chosen = sample[best]
    normal = np.linalg.svd(chosen - chosen.mean(0), full_matrices=False)[2][2]
    return normal, points[np.abs((points - chosen.mean(0)) @ normal) < tolerance]


def find_spine(points, mask, size=(300, 220, 10)):
    """책 영역의 점에서 책등을 찾는다. 책등이 보이면 책등으로, 비스듬해서 표지가 보이면 표지의 앞 모서리로 정한다.

    size는 등록된 책의 (길이, 너비, 두께)다.
    """
    own = points[np.asarray(mask, bool)]
    own = own[np.isfinite(own).all(1)]
    if len(own) < 300:
        raise ValueError('책에서 깊이가 있는 점이 부족합니다')
    normal, face = big_plane(own, standing=True)                     # 윗부분이 벌어지면 종이 윗면이 책등보다 넓게 보인다.
    if len(face) < 300 or abs(normal[2]) > .7:
        raise ValueError('책이 서 있지 않습니다')
    middle = face.mean(0)
    spread = np.quantile(np.abs((face - middle) @ np.cross(normal, [0, 0, 1])), .95) * 2
    if spread < 4 * size[2]:                                        # 폭이 좁으면 책등이다.
        into = normal * np.sign(normal[0])
        flat = (face - middle) - np.outer((face - middle) @ into, into)
        up = np.linalg.svd(flat, full_matrices=False)[2][0]
        up *= np.sign(up[2])
        side = np.cross(into, up)
        a, b = np.quantile(flat @ side, [.05, .95]), np.quantile(flat @ up, [.01, .99])
        center = middle + side * a.mean() + up * b.mean()
    else:                                                           # 표지다. 앞쪽 모서리가 책등이다.
        edge = face[face[:, 0] < np.quantile(face[:, 0], .01) + 40]
        bins = np.floor(edge[:, 2] / 6)
        front = np.array([edge[bins == k][np.argmin(edge[bins == k][:, 0])] for k in np.unique(bins)
                          if (bins == k).sum() > 5])
        up = np.linalg.svd(front - np.median(front, 0), full_matrices=False)[2][0]
        for _ in range(3):                                          # 모서리에서 벗어난 점을 빼고 다시 맞춘다.
            off = np.linalg.norm(np.cross(front - np.median(front, 0), up), axis=1)
            front = front[off <= np.median(off) * 2.5 + 1]
            up = np.linalg.svd(front - front.mean(0), full_matrices=False)[2][0]
        up *= np.sign(up[2])
        out = normal * np.sign(normal @ np.array([0, 1.0, 0]))      # 왼쪽(+y)을 보는 법선
        into = np.cross(up, out)
        into *= np.sign(into[0])
        seen_left = (np.zeros(3) - middle) @ out > 0                # 로봇 쪽에서 왼쪽 면을 봤는지
        side = np.cross(into, up)
        b = np.quantile((front - front.mean(0)) @ up, [0, 1])
        center = front.mean(0) + up * b.mean() + side * (size[2] / 2 if seen_left else -size[2] / 2)
    return Spine(center, into, up, side, float(np.ptp(b)), cover=bool(spread >= 4 * size[2]))


def carve(spine, views, thickness, band=30):
    """여러 사진의 광선으로 책등 양옆이 비었는지 살펴 spine의 left, right를 채운다. 못 본 쪽은 0이다.

    사진마다 따로 잰다. 무언가에 막힌 폭이 있으면 그중 가장 좁은 값을, 없으면 비었다고 본 가장 넓은 값을 쓴다.

    views는 (점 배열, 책 영역, 카메라 위치)의 목록이다. 책등 가운데에서 위아래 band 안만 본다.
    """
    both = [carve_one(spine, view, thickness, band) for view in views]
    result = []
    for side in range(2):
        stopped = [one[side][0] for one in both if one[side][1]]
        result.append(min(stopped) if stopped else max((one[side][0] for one in both), default=0.0))
    spine.left, spine.right = result
    return spine


def carve_one(spine, view, thickness, band):
    """사진 한 장에서 왼쪽과 오른쪽의 (빈 폭, 무언가에 막혀서 끝났는지)를 잰다. 가려져서 끝났으면 거짓이다."""
    wide, deep = int(2 * SIDE / CELL), int(DEEP / CELL)
    free, full = np.zeros((wide, deep), int), np.zeros((wide, deep), int)
    frame = np.c_[spine.side, spine.into, spine.up]
    points, mask, eye = view
    start = (eye - spine.center) @ frame
    ends = (points[np.isfinite(points).all(-1) & ~np.asarray(mask, bool)] - spine.center) @ frame
    ray = ends - start
    ray, ends = ray[ray[:, 1] > 1], ends[ray[:, 1] > 1]
    for column in range(deep):
        level = (column + .5) * CELL
        part = (level - start[1]) / ray[:, 1]
        spot = start + ray * part[:, None]
        index = np.floor((spot[:, 0] + SIDE) / CELL).astype(int)
        good = (np.abs(spot[:, 2]) < band) & (index >= 0) & (index < wide)
        passed = good & (ends[:, 1] > level + 4)
        stopped = good & (np.abs(ends[:, 1] - level) <= CELL)
        free[:, column] += np.bincount(index[passed], minlength=wide)
        full[:, column] += np.bincount(index[stopped], minlength=wide)
    empty = ((free >= 3) & (free > 4 * full)).mean(1) > .9          # 안쪽까지 거의 모두 광선이 지나갔다.
    middle = int(SIDE / CELL)
    skip = int(np.ceil((thickness / 2 + 3) / CELL))                 # 책 가장자리는 깊이가 섞여 건너뛴다.

    def width(cells, hits):
        """책에서 바깥으로 이어서 빈 폭을 센다. 책 바로 옆의 깊이 그림자는 부딪힌 점이 없을 때만 건너뛴다."""
        first = np.flatnonzero(cells)
        near = int(SHADOW / CELL)
        if hits[:first[0] if len(first) else near].any():
            return 0.0, True
        if not len(first) or first[0] > near:
            return 0.0, False
        stop = np.flatnonzero(~cells[first[0]:])
        count = first[0] + (stop[0] if len(stop) else len(cells) - first[0])
        return float((count + skip) * CELL - thickness / 2), bool(hits[count:count + near].any())
    hit = (full >= 3).any(1)
    return (width(empty[:middle - skip][::-1], hit[:middle - skip][::-1]),
            width(empty[middle + skip:], hit[middle + skip:]))


def seen_shelf(shots, finder, boxes):
    """책장 둘레를 찍은 사진들에서 옮길 책을 뺀 점들(베이스 기준, mm). 책을 넣을 빈 곳을 찾을 때 쓴다."""
    kept, middle = [], boxes['virgil']['center'][0]
    for image, depths, lens, _, camera in shots:
        points = cloud(steady(depths), lens, camera)
        mask = np.isfinite(points).all(-1) & (np.abs(points[..., 0] - middle) < 260) & (points[..., 1] > -270) & (points[..., 1] < 60)
        if mask.sum() < 3000:
            continue
        for one in finder(image):
            if one.name == 'math_book':
                mask &= ~np.asarray(one.mask, bool)
        kept.append(points[mask])
    if not kept:
        return None
    points = np.concatenate(kept)
    points = points[(points[:, 2] > 5) & (points[:, 2] < 340)]
    return points[np.random.default_rng(0).permutation(len(points))[:60000]].astype(np.float32)


def closest(points, pose, size, back=120):
    """꽂을 자세의 책 앞표지 방향으로, 점들까지의 거리(+는 앞표지 쪽)와 그 점의 책 위 높이(mm). 들어오는 길 back(mm)도 함께 본다."""
    local = (points - pose[:3, 3]) @ pose[:3, :3]
    near = (np.abs(local[:, 0]) < size[0] / 2 - 3) & (local[:, 1] > -size[1] / 2) & (local[:, 1] < size[1] / 2 + back)
    return local[near, 2], local[near, 0] + size[0] / 2


def openings(points, place, size, room=8):
    """책을 기대어 세울 수 있는 자세들. 책이 놓일 폭(가운데에서 양쪽 room)이 비어 있고, 기운 쪽에 90mm보다 높은 받침이 있어야 한다.

    옆 책이 기울거나 튀어나와 원래 자리가 막혔을 때 쓴다. 밑면은 바닥에 닿지 않고 매트 끝에 얹혀도 된다. 놓고 나면 옆 책에 더 누우므로 10도쯤 기운 것부터 준다.
    """
    found = []
    for lean in (10, 8, 12):
        for way in (1, -1):
            c, s = np.cos(np.radians(lean * way)), np.sin(np.radians(lean * way))
            tilt = np.array([[1, 0, 0], [0, c, -s], [0, s, c]])      # 양수면 윗변이 오른쪽(-y)으로 기운다.
            for lift in (1, 13, 25):
                for y in range(-250, 0, 3):
                    pose = np.eye(4)
                    pose[:3, :3] = tilt @ place[:3, :3]
                    pose[:3, 3] = [place[0, 3], y, lift] + pose[:3, 0] * size[0] / 2
                    gap, height = closest(points, pose, size)
                    toward = -np.sign(pose[2, 2]) if abs(pose[2, 2]) > 1e-6 else 1
                    below = gap * toward > 0                         # 책이 기댈 아래쪽 면에 있는 점들
                    if len(gap) < 50 or below.sum() < 20 or np.partition(np.abs(gap), 5)[5] < room:
                        continue
                    rest = np.partition(np.abs(gap[below]), 5)[5]
                    if rest < room + 6 and height[below & (np.abs(gap) < rest + 4)].max() > 90:
                        found.append((abs(lean - 10), lift, rest, y, pose))
    found.sort(key=lambda one: one[:3])
    chosen = []
    for *_, y, pose in found:
        if all(abs(y - other) > 9 or abs(pose[2, 2] - one[2, 2]) > .06 for other, one in chosen):
            chosen.append((y, pose))
    return [pose for _, pose in chosen[:6]]


def standing(points, boxes, tall=(125, 290), need=20):
    """두 철판 사이에 서 있는 옆 책(버질)의 (오른쪽 끝 y, 왼쪽 끝 y, 기운 각도)를 잰다. 없으면 None이다.

    points는 옮길 책을 뺀 점들(베이스 기준)이다. 옆 책의 앞면(책등) 깊이에서, 철판보다 높은 곳만 본다. 기울어 있으면 높이마다
    잰 끝 가운데 가장 튀어나온 값이다. 어느 철판에 붙어 있는지 미리 정해 두지 않는다.
    """
    left, right, book = boxes['slot_left'], boxes['slot_right'], boxes['virgil']
    front = book['center'][0] - book['size'][0] / 2
    inside = points[(np.abs(points[:, 0] - front) < 15) & (points[:, 1] < left['center'][1] + 5)
                    & (points[:, 1] > right['center'][1] - 5) & (points[:, 2] > tall[0]) & (points[:, 2] < tall[1])]
    ends = []
    for low in range(tall[0], tall[1], 15):
        row = inside[(inside[:, 2] >= low) & (inside[:, 2] < low + 15), 1]
        if len(row) >= need:
            ends.append((low + 7.5, *np.quantile(row, [.03, .97])))
    if len(ends) < 3:
        return None
    height, low, high = np.array(ends).T
    return float(low.min()), float(high.max()), float(np.degrees(np.arctan(np.polyfit(height, (low + high) / 2, 1)[0])))
