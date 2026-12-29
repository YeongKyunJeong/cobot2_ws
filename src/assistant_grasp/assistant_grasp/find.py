"""합친 사진에서 네 물건의 자세를 정한다. 믿을 수 없으면 이유를 담은 ValueError를 낸다. 로봇에는 접근하지 않는다.

물건이 설정에 적힌 자리에 있다고 가정하지 않는다. 설정은 어느 바닥에 놓였는지와, 앞뒤를 구별할 수 없을 때의 방향에만 쓴다.
"""
import numpy as np

from .choose import between, pose_at, without
from .locate import cloud, steady
from .scan import boxes
from .shelf import find_spine, standing

NEAR = 200                       # 예상한 자리에서 이보다 멀면 다른 곳에 있는 같은 이름의 물건으로 본다(mm).


def pick_one(scan, name, expected):
    """이름이 같은 것 가운데 예상한 자리에 가까운 하나를 고른다. 비슷하게 많이 보인 것이 둘이면 고르지 않는다."""
    near = [one for one in scan.items if one.name == name and np.linalg.norm(one.center[:2] - expected[:2, 3]) < NEAR]
    near = [one for one in near if one.views >= max(two.views for two in near)]
    if not near:
        raise ValueError(f'예상한 자리 근처에서 찾지 못했습니다. 이유: {[why for _, what, why in scan.skipped if what == name] or "안 보임"}')
    if len(near) > 1:
        raise ValueError(f'{len(near)}곳에서 보입니다. 하나만 두세요')
    return near[0]


def trust(one, limit):
    """여러 장에서 같은 자리로 보였는지 확인한다."""
    if one.views < 2:
        raise ValueError('한 장에서만 보여 위치를 믿을 수 없습니다')
    if one.spread > limit:
        raise ValueError(f'사진마다 잰 위치가 {one.spread:.0f} mm씩 다릅니다. 물건이나 카메라가 움직였는지 보세요')


def lying(scan, name, expected, thing, limit):
    """바닥에 누운 물건의 자세. 높이는 바닥 높이를 아는 expected의 값을 쓰고, 긴 변의 앞뒤는 expected에 가까운 쪽으로 정한다."""
    one, size = pick_one(scan, name, expected), np.array(thing['size'], float)
    trust(one, limit)
    if np.abs(one.size[:2] - size[:2]).max() > 14:
        raise ValueError(f'크기가 {one.size[:2].round().tolist()}로 {size[:2].tolist()}과 다릅니다. 일부가 가려졌는지 보세요')
    top = one.center[2] + one.size[2] / 2 - (expected[2, 3] + size[2] / 2)
    if abs(top) > 9:
        raise ValueError(f'윗면이 예상보다 {top:+.0f} mm 다릅니다. 다른 것 위에 놓여 있는지 보세요')
    yaw = one.yaw if np.cos(one.yaw - np.arctan2(expected[1, 0], expected[0, 0])) >= 0 else one.yaw + np.pi
    return pose_at([*one.center[:2], expected[2, 3]], [np.degrees(yaw), 0, 0])


def standing_pen(scan, expected, thing, cup, limit):
    """컵에 기대 선 펜의 자세. 윗끝과 기운 방향을 재고, 가려진 아래 끝은 펜 길이로 계산한다."""
    pens = [one for one in scan.items if one.name == 'pen' and one.axis is not None
            and np.linalg.norm(one.axis[1][:2] - cup[:2]) < 90]
    if not pens:
        raise ValueError('컵에서 펜을 찾지 못했습니다')
    one = max(pens, key=lambda pen: pen.views)
    trust(one, limit)
    low, high = one.axis
    along = (high - low) / np.linalg.norm(high - low)
    return between(high - along * thing['size'][0], high)


def shelved_book(shots, finder, thing, limit):
    """책장에 꽂힌 책의 자세. 사진마다 책등을 찾아 가운데 값을 쓴다."""
    spines, why = [], []
    for image, depths, lens, _, camera in shots:
        points = cloud(steady(depths), lens, camera)
        for one in finder(image):
            if one.name != 'math_book':
                continue
            try:
                spines.append(find_spine(points, one.mask, thing['size']))
            except ValueError as error:
                why.append(str(error))
    spines = [one for one in spines if one.lean < 25 and abs(one.length - thing['size'][0]) < 45]
    if len(spines) < 2:
        raise ValueError(f'책등을 두 장 이상에서 재지 못했습니다. {why or ""}')
    centers = np.array([one.center for one in spines])
    middle = np.median(centers, 0)
    if np.linalg.norm(centers - middle, axis=1).max() > 2 * limit:
        raise ValueError(f'사진마다 잰 책등이 {np.linalg.norm(centers - middle, axis=1).max():.0f} mm씩 다릅니다')
    up, into = np.median([one.up for one in spines], 0), np.median([one.into for one in spines], 0)
    pose, up = np.eye(4), up / np.linalg.norm(up)
    out = -into + up * (into @ up)
    out /= np.linalg.norm(out)
    pose[:3, :3], pose[:3, 3] = np.c_[up, out, np.cross(up, out)], middle - out * thing['size'][1] / 2
    pose[2, 3] = thing['size'][0] / 2 * up[2] + thing['size'][2] / 2 * abs(pose[2, 2]) + 1.5      # 책은 책상 바닥에 서 있다.
    return pose


def neighbour(shots, finder, boxes_known, book=None):
    """책장의 옆 책(버질)이 두 철판 사이 어디에 있는지 재서 shelf.standing의 값을 반환한다. 옮길 책 자신의 점은 뺀다.

    book은 꽂혀 있는 옮길 책의 (자세, 크기)다. 인식한 영역이 가장자리를 놓쳐도 그 둘레의 점까지 뺀다.
    """
    kept = []
    for image, depths, lens, _, camera in shots:
        points = cloud(steady(depths), lens, camera)
        mask = np.isfinite(points).all(-1)
        for one in finder(image):
            if one.name == 'math_book':
                mask &= ~np.asarray(one.mask, bool)
        kept.append(points[mask])
    points = np.concatenate(kept)
    if book is not None:
        pose, size = book
        points = points[np.abs((points - pose[:3, 3]) @ pose[:3, 2]) > size[2] / 2 + 4]
    return standing(points, boxes_known)


def strangers(scan, scene, known_items):
    """배치 설정에 없는 높은 것들을 충돌 상자로 반환한다. known_items는 (가운데, 반지름)의 목록이고 그 둘레는 뺀다."""
    known, extra = without(scene), {}
    for label, spec in boxes(scan.height).items():
        place = np.array([*spec['center'][:2], spec['size'][2]], float)
        if np.hypot(*place[:2]) < 260:                               # 로봇 자신의 몸통이다.
            continue
        if known.gap(place[None], np.zeros(1)).min() > 30 and all(np.linalg.norm(place[:2] - spot[:2]) > far for spot, far in known_items):
            extra[label] = spec
    return extra
