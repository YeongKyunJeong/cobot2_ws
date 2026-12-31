#!/usr/bin/env python3
"""[실험] 책상 전체를 보는 자세에서 시작해, 주변을 피해 가는 길을 계산하며 지우개를 갖다준다.

사용법: .venv/bin/python scripts/eraser_route.py look    책상 전체 자세로 가서 한 장 찍고, 찾은 것과 계산한 길만 보여 준다. 집지 않는다
        .venv/bin/python scripts/eraser_route.py hover   지우개 위까지 피해 가서 가까이 재 보고 돌아온다. 집지 않는다
        .venv/bin/python scripts/eraser_route.py cycle   지우개를 집어 갖다주고 책상 전체 자세로 돌아온다
        .venv/bin/python scripts/eraser_route.py home    책상 전체 자세에서 HOME으로 돌아간다. 다른 명령은 HOME에서 시작한다

HOME이나 책상 전체 자세(view_poses.yaml의 desk_all)에서 시작한다. Enter를 기다리지 않고 이어서 움직이고, --ask면 움직이기 전마다 기다린다.
eraser_vision.py와 같은 속도로 움직인다. --slow를 붙이면 천천히 움직인다.

순서: 책상 전체 자세에서 한 장(대략의 위치와 주변) -> 피해 가는 길로 지우개 위 -> 가까이서 한 장(정확한 위치)
      -> 저장한 방식 그대로 집기 -> 피해 가는 길로 저장한 놓는 곳 -> 책상 전체 자세
잡는 모양과 놓는 곳은 eraser_vision.py와 같고, 길 찾기는 팀의 assistant_grasp(route.py)를 그대로 쓴다.

주의: 사진을 찍은 뒤에 들어온 손이나 물건은 피하지 못한다. 투명하거나 번쩍이는 물건은 깊이가 안 잡혀 모를 수 있다.
"""
import argparse
import fcntl
import sys
import time

import numpy as np
import yaml

import eraser_vision as ev
import moved_grasp
import pen_pick
from board_erase import Tee
from capture_photos import CAMERA

ROOT, CONFIG = ev.ROOT, ev.CONFIG
sys.path.insert(0, str(ROOT/'src/assistant_hmi'))   # 길 찾기가 쓰는 팔 모형이 여기 있다.
PHOTOS = ROOT/'datasets/eraser_route'
ask = pen_pick.common.ask

SLOW = dict(joint_speed_deg_s=20., joint_acc_deg_s2=30.)   # 처음 시험할 때의 속도
AWAY_MM = 10.          # 옮기는 동안 주변과 두는 거리. 상자에도 여유(GROW_MM)가 있다.
BODY_MM = 60.          # 집게와 카메라가 로봇 자신의 팔과 두는 거리
LEG_AWAY_MM = 8.       # 곧게 내려가고 올라올 때 새로 찾은 물건과 두는 거리
TRIES = 4              # 돌아가는 길은 뽑기로 찾으므로 여러 번 찾아 가장 짧은 것을 쓴다.
TURN_EMPTY, TURN_HELD = 200., 110.   # 한 번에 가는 길에서 관절 하나가 도는 한도(도). 손목(J6)은 보지 않는다
CUP_PEN = dict(center=[319, -97, 75], size=[74, 95, 150])  # 꽂힌 펜까지 넣은 연필꽂이. 펜 끝은 약 141 mm다.
SPECK = 300, 20        # 이 화소 수보다 작고 둘레와 이만큼(mm) 넘게 끊긴 깊이 조각은 물체로 보지 않는다.
CELL_MM = 20           # 장애물을 모으는 칸
LOW_MM = 40.           # 이보다 낮은 것(지우개, 펼친 책)은 옮기는 높이보다 한참 아래라 장애물로 세지 않는다.
LYING_MM = 60.          # 찾은 물건이 이보다 낮으면 눕혀 놓은 것이므로 장애물로 세지 않는다.
HIGH_MM = 600.
GROW_MM = 10.          # 찾은 물건을 이만큼 더 높게 본다.
KNOWN_MM = 25.         # 이미 아는 물건에서 이 안에 있는 점은 새 물건이 아니다. 멀리서 잰 깊이의 오차다.
LEAST = 12             # 칸 하나에 점이 이만큼은 있어야 물건으로 본다.
BEHIND_MM = 40.        # 잰 곳보다 이만큼 뒤면 가려진 곳이다.
OWN_MM = 300.          # 카메라에서 이보다 가까운 점은 로봇의 집게로 본다.
DESK_ERROR_MM = 15.    # 책상 높이가 이보다 틀리게 나오면 카메라 위치 값을 믿지 않는다.
FINGER_LOW_MM = 22.    # 벌린 손끝은 책상에서 약 45 mm 위다. 여기에 8 mm를 더한 높이까지의 물건(매트 11.5, 판서 보드 21)은 닿지 않는다.
PLACE_HALF_MM = (45., 25.)   # 놓을 곳이 비었는지 보는 크기의 절반


# ---- 사진에서 주변 알아내기 (로봇을 움직이지 않는다) ----

def fixed_boxes():
    """움직이지 않는 물건들(팀 scene.yaml)의 상자. 연필꽂이는 꽂힌 펜까지 넣은 것으로 바꾼다."""
    from assistant_grasp.choose import load_scene
    return {**load_scene()['boxes'], 'cup': CUP_PEN}


def rough_spot(color, lens, camera, finder, near, floor):
    """책상 전체 사진에서 지우개의 대략 위치 (X, Y)를 찾는다. 없으면 None. near에 가장 가까운 것을 고른다.

    지우개가 작게 보이므로 크기는 재지 않고, 테두리 가운데로 선을 그어 지우개 윗면 높이와 만나는 곳을 구한다.
    """
    spots = []
    for one in finder(color):
        mask = np.asarray(one.mask, bool)
        if one.name != 'eraser' or not mask.any():
            continue
        v, u = np.argwhere(mask).mean(axis=0)
        ray = camera[:3, :3]@[(u-lens[0, 2])/lens[0, 0], (v-lens[1, 2])/lens[1, 1], 1.]
        spots.append((camera[:3, 3]+ray*(floor+20-camera[2, 3])/ray[2])[:2])
    return min(spots, key=lambda xy: np.linalg.norm(xy-np.asarray(near)[:2])) if spots else None


def heights(points, area):
    """점들을 칸마다의 높이로 모은다. 점이 적은 칸은 0이다. 튀는 점을 빼려고 높은 쪽 2%는 버린다."""
    shape = ((area[:, 1]-area[:, 0])/CELL_MM).astype(int)
    result = np.zeros(shape)
    index = np.floor((points[:, :2]-area[:, 0])/CELL_MM).astype(int)
    good = ((index >= 0) & (index < shape)).all(axis=1)
    flat, z = index[good][:, 0]*shape[1]+index[good][:, 1], points[good][:, 2]
    order = np.lexsort((z, flat))
    cells, start, count = np.unique(flat[order], return_index=True, return_counts=True)
    keep = count >= LEAST
    result.flat[cells[keep]] = z[order][start[keep]+(count[keep]*.98).astype(int)]+GROW_MM
    return result


def to_boxes(height, area, label):
    """칸마다의 높이를 충돌 검사에 쓸 상자들로 바꾼다. 높이는 40 mm 단위로 올리고 이웃한 같은 높이는 합친다."""
    level, result = np.ceil(height/40).astype(int), {}
    for i, j in np.argwhere(level > 0):
        value = level[i, j]
        if not value:                      # 앞에서 합쳐졌다.
            continue
        wide = tall = 1
        while j+wide < level.shape[1] and level[i, j+wide] == value:
            wide += 1
        while i+tall < level.shape[0] and (level[i+tall, j:j+wide] == value).all():
            tall += 1
        top = float(height[i:i+tall, j:j+wide].max())
        level[i:i+tall, j:j+wide] = 0
        middle = area[:, 0]+(np.array([i, j])+np.array([tall, wide])/2)*CELL_MM
        result[f'{label}({middle[0]:.0f}, {middle[1]:.0f})'] = dict(center=[*map(float, middle), top/2], size=[tall*CELL_MM, wide*CELL_MM, top])
    return result


def around(depths, lens, camera, tcp, fixed, found=()):
    """책상 전체 사진의 깊이에서 dict(new 새 물건 상자들, hidden 가려진 곳 상자들, points)를 구한다.

    이미 아는 물건(fixed)과 로봇의 집게는 뺀다. found(사진에서 찾은 펜, 지우개 등)도 눕혀 놓은 높이면 뺀다.
    책상 높이가 틀리게 나오면 ValueError.
    """
    import cv2
    from assistant_grasp.locate import cloud, steady
    from assistant_grasp.reach import Scene
    from assistant_grasp.scan import AREA, own_body
    area = np.asarray(AREA, float)
    depth = steady(np.asarray(depths))
    # 책 틈처럼 헷갈리는 곳에서 깊이가 작은 조각으로 튄다(21:50 실물: 책 사이가 98 cm 대신 67 cm). 둘레와 끊긴 작은 조각은 버린다.
    kept = np.nan_to_num(depth).clip(0, 30000).astype(np.int16)
    cv2.filterSpeckles(kept, 0, SPECK[0], SPECK[1])
    depth[kept == 0] = 0
    depth[depth < OWN_MM] = 0
    points = cloud(depth, lens, camera)
    ours = np.zeros(depth.shape, np.uint8)
    for one in found:
        ours |= np.asarray(one.mask, np.uint8)
    ours = (cv2.dilate(ours, np.ones((15, 15), np.uint8)) > 0) & (np.nan_to_num(points[..., 2], nan=0.) < LYING_MM)
    flat = np.where(ours[..., None], np.nan, points)[::2, ::2].reshape(-1, 3)
    flat = flat[np.isfinite(flat).all(axis=1)]
    # 집게와 연필꽂이, 매트가 없는 나무 책상의 빈 곳에서 높이를 확인한다.
    bare = flat[(flat[:, 0] > 380) & (flat[:, 0] < 700) & (flat[:, 1] > -300) & (flat[:, 1] < -150) & (abs(flat[:, 2]) < 60), 2]
    if len(bare) < 500:
        raise ValueError(f'책상이 거의 안 보임(점 {len(bare)}개). 카메라 앞이 가렸는지 보세요')
    off = float(np.median(bare))-1
    if abs(off) > DESK_ERROR_MM:
        raise ValueError(f'책상 높이가 {off:+.0f} mm 틀리게 나옴. 카메라가 밀렸는지 보세요')
    known, wrist = Scene(fixed), ev.matrix(tcp)
    wrist[:3, 3] -= wrist[:3, 2]*209.2                          # TCP에서 손목 끝까지
    high = flat[(flat[:, 2] > LOW_MM) & (flat[:, 2] < HIGH_MM) & (np.hypot(flat[:, 0], flat[:, 1]) > 180)]
    high = high[~own_body(high, wrist)]
    high = high[(known.gap(high, np.zeros(len(high))) > KNOWN_MM).all(axis=1)] if len(high) else high
    new = heights(high, area)
    # 가려진 곳: 칸마다 높이를 바꿔 가며 카메라에서 봤을 때 잰 곳보다 뒤에 있는지 본다.
    shape, levels = new.shape, np.arange(50, 330, 20.)
    grid = np.stack(np.meshgrid(*[area[k, 0]+(np.arange(shape[k])+.5)*CELL_MM for k in (0, 1)], levels, indexing='ij'), -1)
    local = (grid-camera[:3, 3])@camera[:3, :3]
    with np.errstate(divide='ignore', invalid='ignore'):
        u, v = (local[..., k]/local[..., 2]*lens[k, k]+lens[k, 2] for k in (0, 1))
    inside = (local[..., 2] > 0) & (u >= 0) & (u < depth.shape[1]-1) & (v >= 0) & (v < depth.shape[0]-1)
    seen = np.zeros(inside.shape)
    seen[inside] = depth[v[inside].astype(int), u[inside].astype(int)]
    dark = inside & (seen > 0) & (local[..., 2] > seen+BEHIND_MM)
    dark &= (known.gap(grid.reshape(-1, 3), np.zeros(grid[..., 0].size)) > KNOWN_MM).all(axis=1).reshape(dark.shape)
    dark &= np.hypot(grid[..., 0], grid[..., 1]) > 180
    hidden = np.where(dark, levels+10, 0).max(axis=2)
    hidden[hidden <= new] = 0
    return dict(new=to_boxes(new, area, '새 물건'), hidden=to_boxes(hidden, area, '안 보이는 곳'), points=points, off=off)


def place_state(points, lens, shape, camera, place, half=PLACE_HALF_MM):
    """놓을 곳이 비었으면 'empty', 물건이 있으면 'full', 사진에 다 안 들어오거나 안 보이면 'unseen'."""
    half = np.array(half)
    corners = np.array([[place[0]+a*half[0], place[1]+b*half[1], 1] for a in (-1, 1) for b in (-1, 1)])
    local = (corners-camera[:3, 3])@camera[:3, :3]
    pixel = local[:, :2]/local[:, 2:]*lens[[0, 1], [0, 1]]+lens[:2, 2]
    if (local[:, 2] <= 0).any() or (pixel < 3).any() or (pixel > np.array(shape[1::-1])-4).any():
        return 'unseen'
    flat = points[np.isfinite(points).all(axis=-1)]
    z = flat[(abs(flat[:, :2]-np.asarray(place)[:2]) < half).all(axis=1), 2]
    if len(z) < 300:
        return 'unseen'
    return 'full' if (z > 14).mean() > .15 else 'empty'


# ---- 길 계산 (로봇을 움직이지 않는다) ----

def self_gap(joints, width):
    """집게와 카메라가 로봇 자신의 어깨와 위팔에서 떨어진 거리(mm). 팀의 길 찾기는 이것을 보지 않는다."""
    from assistant_grasp.arm_shape import balls
    from assistant_grasp.reach import CAMERA as CASE, hand_balls, hand_of, links
    joints = np.atleast_2d(joints)
    own, size, _ = hand_balls(width)
    own, size = np.r_[own, CASE], np.r_[size, np.full(len(CASE), 18)]
    frames, hand = links(joints), hand_of(joints)
    grip = np.einsum('nij,mj->nmi', hand[:, :3, :3], own)+hand[:, None, :3, 3]
    # 받침대는 반지름 90, 높이 140 mm의 기둥으로 본다.
    gap = (np.maximum(np.hypot(grip[..., 0], grip[..., 1])-90, grip[..., 2]-140)-size).min(axis=1)
    for number, part in balls():
        if number > 2:
            continue
        body = np.einsum('nij,mj->nmi', frames[:, number, :3, :3], part[:, :3])+frames[:, number, None, :3, 3]
        far = np.linalg.norm(grip[:, :, None]-body[:, None], axis=-1)-size[None, :, None]-part[None, None, :, 3]
        gap = np.minimum(gap, far.min(axis=(1, 2)))
    return gap


def make_route(boxes, width, held=None, away=AWAY_MM, seed=0):
    """boxes를 피하고 자기 몸에도 닿지 않는 길을 찾는 Route를 만든다."""
    from assistant_grasp.reach import Scene
    from assistant_grasp.route import Route

    class Safe(Route):
        def clear(self, joints):
            return super().clear(joints) & (self_gap(joints, self.width) >= BODY_MM)
    return Safe(Scene(boxes), width, held, away=away, seed=seed)


def travel(arm, boxes, start, end, width, held=None, most=None):
    """start에서 end((TCP, 관절 도))까지 피해 가는 길의 [(TCP, 관절)]을 반환한다. 첫 자리는 빼고 끝은 end 그대로다. most는 관절 하나가 돌아도 되는 한도(도)다."""
    from dsr_msgs2 import srv
    def turned(path, joints=6):
        return abs(np.diff(path, axis=0)).sum(axis=0)[:joints].max()
    ways, reason = [], None
    for seed in range(TRIES):
        try:
            ways.append(np.degrees(make_route(boxes, width, held, seed=seed).plan(np.radians(start[1]), np.radians(end[1]), 600)))
        except ValueError as error:
            reason = error
            if '너무 가깝' in str(error):       # 출발이나 도착 자리가 막혔으면 다시 해도 같다.
                break
            continue
        if len(ways[-1]) == 2:                # 바로 갈 수 있다.
            break
    if not ways:
        raise reason
    path = min(ways, key=turned)
    turn, limit = turned(path, 5), most or (TURN_EMPTY if held is None else TURN_HELD)
    if turn > limit:
        raise ValueError(f'돌아가는 길에서 관절이 {turn:.0f}도나 돎(한도 {limit:.0f}도). 길을 막은 물건을 치워 주세요')
    middle = [(np.array(arm.call('motion/fkin', srv.Fkin, pos=[float(v) for v in q], ref=0).conv_posx, float), q) for q in path[1:-1]]
    return [*middle, end]


def held_points(grasp, now):
    """쥔 지우개의 겉면 점들을 손 기준으로 구한다. grasp는 잡는 자리의 (TCP, 관절)이다."""
    from assistant_grasp.choose import pose_at
    from assistant_grasp.reach import hand_of
    from assistant_grasp.route import box_points
    size = np.array([76., 28., 21.])
    thing = pose_at([*now['xy'], now['floor']+size[2]/2], [now['yaw'], 0, 0])
    return box_points(np.linalg.inv(thing)@hand_of(np.radians(grasp[1]))[0], size)


# 곧게 움직이는 구간. 저장한 방식 그대로이며 길 찾기를 쓰지 않는다.
LEGS = (
    ('S', 'lift', 'grasp', False, '지우개로 내려갑니다'),
    ('S', 'grasp', 'lift', True, '지우개를 들어 올립니다'),
    ('S', 'carry', 'place', True, '놓을 곳으로 내려갑니다'),
    ('L', 'place', 'carry', False, '위로 빠집니다'),
)


def check_legs(points, new):
    """곧게 내려가는 두 곳에서 팔과 집게가 새로 찾은 물건에 닿는지 본다. 닿으면 ValueError."""
    from assistant_grasp.route import slide
    if not new:
        return
    route = make_route(new, ev.OPEN_MM, away=LEG_AWAY_MM)
    for high, low, name in (('lift', 'grasp', '지우개'), ('carry', 'place', '놓을 곳')):
        down = slide(np.radians(points[high][1]), points[low][0][:3]-points[high][0][:3])
        if not route.free(down).all():
            raise ValueError(f'{name}(으)로 내려가는 길이 {route.nearest(down)}에 막힘')


def chain(points, steps, start, end, path, held, text):
    """길을 이름 붙은 자리들로 바꿔 points에 넣고, 차례로 가는 J 단계를 steps에 더한다."""
    here = start
    for i, spot in enumerate(path):
        name = end if i == len(path)-1 else f'{start}_{end}_{i+1}'
        points[name] = spot
        steps.append(('J', here, name, held, text if len(path) == 1 else f'{text} (피해 가는 길 {i+1}/{len(path)})'))
        here = name


def plan_all(arm, home, poses, at, now, start, base, fixed, seen):
    """start(이름, (TCP, 관절))에서 지우개를 집어 갖다주고 base로 돌아오는 (자리들, 순서)를 만든다. 이동 명령은 없다.

    손목을 180도 돌려 집는 쪽도 계산해서 관절이 덜 도는 쪽을 고른다.
    """
    boxes = {**fixed, **seen['new'], **seen['hidden']}
    changed, good, reasons = moved_grasp.moved(poses, 'eraser_grasp', 'eraser_lift', at), [], []
    for option in (changed, ev.flipped(changed)):
        try:
            with ev.log_only():
                points = pen_pick.plan(arm, home, option, ev.NAMES, LEGS, 'eraser_')
            moved_grasp.check_holder(arm, poses, points, LEGS, 'eraser_', ('grasp', 'lift'))
            check_legs(points, seen['new'])
            name, spot = start
            points.update({name: spot, 'base': base})
            steps = [('open', name, name, False, '그리퍼를 96 mm로 엽니다')]
            go = travel(arm, boxes, spot, points['lift'], ev.OPEN_MM)
            give = travel(arm, boxes, points['lift'], points['carry'], ev.CLOSE_MM, held_points(points['grasp'], now))
            back = travel(arm, boxes, points['carry'], base, ev.OPEN_MM)
            chain(points, steps, name, 'lift', go, False, '지우개 위로 갑니다. 가는 길에 사람이 없어야 합니다')
            steps += [LEGS[0], ('close', 'grasp', 'grasp', False, ev.GRIP), LEGS[1]]
            chain(points, steps, 'lift', 'carry', give, True, '놓을 곳 위로 옮깁니다')
            steps += [LEGS[2], ('open', 'place', 'place', True, '그리퍼를 96 mm로 열어 지우개를 놓습니다'), LEGS[3]]
            chain(points, steps, 'carry', 'base', back, False, '책상 전체 자세로 돌아갑니다')
            turn = sum(abs(points[s[2]][1]-points[s[1]][1]).max() for s in steps if s[0] == 'J')
            good.append((turn, points, steps))
        except ValueError as error:
            reasons.append(str(error))
    if not good:
        raise ValueError('갈 수 있는 길이 없음: '+' / '.join(reasons))
    _, points, steps = min(good, key=lambda one: one[0])
    return points, steps


def tell(points, steps):
    """계산한 길을 알기 쉽게 적는다."""
    detour = [s for s in steps if '_' in s[2]]
    print(f'길 계산 끝: 돌아가는 자리 {len(detour)}곳'+('. 막힌 것이 없어 바로 갑니다' if not detour else ''), flush=True)
    with ev.log_only():
        for s in steps:
            if s[1] != s[2]:
                print(f'  {s[1]} -> {s[2]} {np.round(points[s[2]][0][:3]).tolist()} 최대 회전 {abs(points[s[2]][1]-points[s[1]][1]).max():.0f}도')


# ---- 그림 ----

def draw(color, lens, camera, found, seen, spot, place, route=()):
    """찾은 것과 장애물, 집게가 지나갈 길을 그려 datasets/eraser_route/last_look.png로 저장한다. 글자는 영어만 나온다."""
    import cv2
    image = color.copy()

    def pixel(xyz):
        local = (np.asarray(xyz, float)-camera[:3, 3])@camera[:3, :3]
        return None if local[2] < 50 else tuple(int(np.clip(v, -5000, 5000)) for v in local[:2]/local[2]*lens[[0, 1], [0, 1]]+lens[:2, 2])

    def box(one, paint):
        c, h = np.array(one['center'], float), np.array(one['size'], float)/2
        corner = [pixel(c+h*[a, b, t]) for t in (-1, 1) for a, b in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
        for a, b in [(i, (i+1) % 4) for i in range(4)]+[(i+4, (i+1) % 4+4) for i in range(4)]+[(i, i+4) for i in range(4)]:
            if corner[a] and corner[b]:
                cv2.line(image, corner[a], corner[b], paint, 1)
    for one in seen['hidden'].values():
        box(one, (150, 150, 150))
    for one in seen['new'].values():
        box(one, (0, 0, 255))
    for one in found:
        lines = cv2.findContours(np.asarray(one.mask, np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0]
        cv2.drawContours(image, lines, -1, (0, 255, 0), 2)
        cv2.putText(image, f'{one.name} {one.score:.2f}', (int(one.box[0]), max(int(one.box[1])-6, 14)), 0, .55, (0, 255, 0), 2)
    for xyz, name, paint in ((spot, 'eraser', (0, 255, 255)), (place, 'place', (255, 200, 0))):
        at = None if xyz is None else pixel([*xyz[:2], 20])
        if at:
            cv2.drawMarker(image, at, paint, cv2.MARKER_CROSS, 24, 2)
            cv2.putText(image, name, (at[0]+12, at[1]+20), 0, .55, paint, 2)
    line = [pixel(p) for p in route]
    for a, b in zip(line, line[1:]):
        if a and b:
            cv2.line(image, a, b, (255, 0, 255), 2)
    PHOTOS.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(PHOTOS/'last_look.png'), image)


# ---- 로봇을 움직이는 부분 ----

def move(arm, start, path, text):
    """start에 서 있을 때만 path를 차례로 간다. 자리마다 멈춰서 위치를 확인한다."""
    here = start
    for i, spot in enumerate(path):
        ask(text if len(path) == 1 else f'{text} (피해 가는 길 {i+1}/{len(path)})')
        arm.ready(arm.cfg['tcp'])
        arm.check_joints(here[1])
        arm.joint(spot[1], spot[0])
        here = spot


def where(arm, home, base):
    """지금 서 있는 자리의 이름 'home'이나 'base'. 둘 다 아니면 ValueError."""
    for name, joints in (('home', np.array(home['home_joints_deg'], float)), ('base', base[1])):
        try:
            arm.check_joints(joints)
            return name
        except ValueError:
            pass
    raise ValueError('HOME도 책상 전체 자세도 아님. 로봇을 HOME으로 보낸 뒤 다시 하세요')


def overview(arm, eye, finder, camera, fixed, taught, place, floor):
    """책상 전체 자세에서 한 장 찍어 주변과 지우개의 대략 위치를 구한다. 반환: dict(new, hidden, spot, state, 그림에 쓸 값)."""
    color, depths, lens, tcp = eye.shoot(arm)
    ev.keep(color, depths, lens, tcp, folder=PHOTOS)
    view = ev.matrix(tcp)@camera
    found = finder(color)
    seen = around(depths, lens, view, tcp, fixed, found)
    spot = rough_spot(color, lens, view, lambda _: found, taught, floor)
    state = place_state(seen['points'], lens, color.shape, view, place)
    print(f'보인 물건: {[(one.name, round(float(one.score), 2)) for one in found]}, 책상 높이 오차 {seen["off"]:+.1f} mm')
    print(f'새 물건 상자 {len(seen["new"])}개, 가려진 곳 상자 {len(seen["hidden"])}개')
    for name, one in sorted(seen['new'].items(), key=lambda item: -item[1]['size'][2])[:6]:
        print(f'  {name}: 크기 {one["size"][0]:.0f} x {one["size"][1]:.0f}, 높이 {one["size"][2]:.0f} mm')
    print('지우개 대략 위치: '+('못 찾음. 저장한 자리를 가까이서 봅니다' if spot is None else f'X {spot[0]:.0f}, Y {spot[1]:.0f} mm'))
    print('놓을 곳: '+dict(empty='비어 있음', full='물건이 있음', unseen='사진에 다 안 보임. 눈으로 확인하세요')[state], flush=True)
    if spot is not None and np.linalg.norm(spot-taught[:2]) > ev.MAX_SHIFT_MM:
        seen['far'] = f'지우개가 제자리에서 {np.linalg.norm(spot-taught[:2]):.0f} mm 떨어져 있음. {ev.MAX_SHIFT_MM:.0f} mm 안에 두세요'
    return dict(seen, spot=spot, state=state, draw=(color, lens, view, found))


def close_look(arm, eye, finder, camera):
    """지우개 위에서 정확히 잰다. 반환: (잰 값, 깊이로 잰 점들)."""
    from assistant_grasp.locate import cloud, steady
    color, depths, lens, tcp = eye.shoot(arm)
    ev.keep(color, depths, lens, tcp, folder=PHOTOS)
    view = ev.matrix(tcp)@camera
    return ev.measure(color, depths, lens, view, finder), cloud(steady(np.asarray(depths)), lens, view)


def approach(arm, home, eye, finder, camera, boxes, taught, spot, base):
    """피해 가는 길로 지우개 위에 가서 잰다. 가운데에서 멀면 한 번 더 옮겨 잰다. 반환: (잰 값, 점들, 서 있는 자리)."""
    here, middle = base, np.array([*(taught[:2] if spot is None else spot), 10.])
    try:
        for turn in range(2):
            for part in (1, .7, .4, 0):      # 멀어서 팔이 닿지 않으면 저장한 자리 쪽으로 물러난 곳을 본다.
                try:
                    look = np.r_[taught[:2]+part*(middle[:2]-taught[:2]), 10.]
                    target = ev.view_target(arm, home, look, camera, here)
                    path = travel(arm, boxes, here, target, ev.OPEN_MM)
                    break
                except ValueError:
                    if not part:
                        raise
            move(arm, here, path, '지우개를 가까이서 보러 갑니다. 가는 길에 사람이 없어야 합니다' if not turn else '지우개가 화면 가운데 오는 자리로 옮깁니다')
            here = target
            now, points = close_look(arm, eye, finder, camera)
            if turn or np.linalg.norm(np.subtract(now['xy'], look[:2])) <= ev.ONCE_MM:
                return now, points, here
            middle[:2] = now['xy']
    except ValueError:
        retreat(arm, boxes, here, base)
        raise


def retreat(arm, boxes, here, base):
    """높은 자리 here에서 피해 가는 길로 책상 전체 자세에 돌아온다. 이미 거기면 움직이지 않는다."""
    if here is not base:
        move(arm, here, travel(arm, boxes, here, base, ev.OPEN_MM), '책상 전체 자세로 돌아갑니다')


def main():
    parser = argparse.ArgumentParser(formatter_class=argparse.RawDescriptionHelpFormatter, description=__doc__)
    parser.add_argument('stage', choices=('look', 'hover', 'cycle', 'home'))
    pen_pick.common.add_auto(parser)
    parser.add_argument('--slow', dest='fast', action='store_false', help='천천히 움직인다')
    parser.add_argument('--fast', action='store_true', default=True, help='안 붙여도 같다')
    parser.add_argument('--camera', default=CAMERA, help='카메라 이름')
    args = parser.parse_args()
    if not ev.env_ready():
        parser.error('이 터미널에 로봇 설정이 없음. 먼저 이 줄을 실행하세요: cd ~/cobot2_ws && source scripts/pen_env.bash')
    try:
        from assistant_grasp.segment import MODEL, Segmenter
        finder = Segmenter().find if MODEL.exists() else parser.error(f'모델 파일이 없음: {MODEL}')
    except ModuleNotFoundError as error:
        parser.error(f'{error.name}이 없음. python3 대신 .venv/bin/python으로 실행하세요')
    pen_pick.common.AUTO = args.auto
    if (ROOT/'log').is_dir():
        sys.stdout = Tee(sys.stdout, ROOT/'log/eraser_route.log')
    print('실행: eraser_route '+' '.join(sys.argv[1:]))
    import rclpy
    from rclpy.signals import SignalHandlerOptions
    from dsr_msgs2 import srv
    from assistant_robot.pen_path import require
    from assistant_robot.pen_real import RG2, Arm
    cfg = dict(yaml.safe_load((CONFIG/'pen_real.yaml').read_text()), open_mm=ev.OPEN_MM, close_mm=ev.CLOSE_MM,
               force_n=ev.FORCE_N, held_mm=None, **(ev.FAST if args.fast else SLOW))
    home = yaml.safe_load((CONFIG/'m0609_home.yaml').read_text())
    poses = yaml.safe_load((CONFIG/'taught_poses.yaml').read_text())
    saved = yaml.safe_load((CONFIG/'view_poses.yaml').read_text())
    ref = yaml.safe_load(ev.REF.read_text())
    with (ROOT/'build/pen_real.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        rclpy.init(args=[], signal_handler_options=SignalHandlerOptions.NO)
        node, hand = rclpy.create_node('eraser_route'), None
        try:
            require(saved['tcp_name'] == cfg['tcp'] and all(poses['eraser_'+k]['tcp_name'] == cfg['tcp'] for k in ev.NAMES), '저장한 자세의 TCP가 다름')
            arm, camera = Arm(node, cfg), ev.camera_in_tcp(cfg['tcp'])
            arm.ready(cfg['tcp'])
            require(arm.call('system/get_robot_mode', srv.GetRobotMode).robot_mode == 1, '자동 모드가 아님')
            hand = RG2(node, cfg)
            width = hand.read()[2]
            require(width > 90, f'집게가 {width} mm로 닫혀 있음. 잡은 것을 받치고 gripper.py open으로 먼저 여세요')
            session(args.stage, arm, hand, cfg, home, poses, saved, ref, ev.Eye(node, args.camera), finder, camera, args.auto)
        except (KeyboardInterrupt, EOFError):
            print('작업자가 멈춤')
            raise SystemExit(1) from None
        except (ValueError, RuntimeError, OSError) as error:
            print(f'중단: {error}')
            raise SystemExit(1) from None
        finally:
            if hand:
                hand.client.close()
            node.destroy_node()
            rclpy.shutdown()


def session(stage, arm, hand, cfg, home, poses, saved, ref, eye, finder, camera, auto=False):
    """한 명령을 처음부터 끝까지 한다."""
    from dsr_msgs2 import srv
    taught, place = (np.array(poses['eraser_'+k]['tcp_base_mm_deg'], float) for k in ('grasp', 'place'))
    if not np.allclose(ref['grasp_xy'], taught[:2], atol=.01):
        raise ValueError('기준을 만든 뒤 eraser_grasp가 바뀜. eraser_vision.py ref를 다시 하세요')
    joints = np.array(saved['desk_all']['joints_deg'], float)
    base = np.array(arm.call('motion/fkin', srv.Fkin, pos=joints.tolist(), ref=0).conv_posx, float), joints
    if np.linalg.norm(base[0][:3]-saved['desk_all']['tcp_base_mm_deg'][:3]) > 1:
        raise ValueError('책상 전체 자세의 저장한 위치와 관절값이 서로 다름')
    start = np.array(home['home_tcp_base_mm_deg'], float), np.array(home['home_joints_deg'], float)
    fixed, at = fixed_boxes(), where(arm, home, base)
    if stage == 'home' and at == 'home':
        print('이미 HOME입니다')
        return
    if at == 'home':
        print('아직 사진이 없어 고정된 물건만 피합니다. 책상 위로 손이나 높은 물건이 없는지 보세요')
        move(arm, start, travel(arm, fixed, start, base, ev.OPEN_MM), '책상 전체를 보는 자세로 갑니다')
    began = time.monotonic()
    seen = overview(arm, eye, finder, camera, fixed, taught, place, ref['floor'])
    boxes = {**fixed, **seen['new'], **seen['hidden']}
    if stage == 'home':
        move(arm, base, travel(arm, boxes, base, start, ev.OPEN_MM), 'HOME으로 돌아갑니다')
        print('HOME 도착')
        return
    spot = seen['spot']
    if stage == 'look':
        # 저장한 방향으로 놓여 있다고 보고 전체 길을 미리 계산해 본다.
        line, problem = [], seen.get('far')
        if not problem:
            rough = dict(ref, xy=[float(v) for v in (ref['xy'] if spot is None else spot)])
            try:
                points, steps = plan_all(arm, home, poses, ev.new_grasp(taught, ref, rough), rough, ('base', base), base, fixed, seen)
                tell(points, steps)
                line = trail(arm, points, steps)
            except ValueError as error:
                problem = str(error)
        draw(*seen['draw'], seen, spot, place, line)
        print('그림: datasets/eraser_route/last_look.png (초록 찾은 물건, 빨강 새 물건, 회색 안 보이는 곳, 보라 집게가 지나갈 길)')
        print(f'길을 만들지 못함: {problem}' if problem else '여기서 멈춰 있습니다. HOME으로 가려면 eraser_route.py home')
        return
    draw(*seen['draw'], seen, spot, place)
    if seen.get('far'):
        raise ValueError(seen['far'])
    if stage == 'cycle' and seen['state'] == 'full':
        raise ValueError('놓을 곳에 물건이 있음. 치운 뒤 다시 하세요')
    now, points3d, here = approach(arm, home, eye, finder, camera, boxes, taught, spot, base)
    try:
        grasp = ev.new_grasp(taught, ref, now)
        points, steps = plan_all(arm, home, poses, grasp, now, ('view', here), base, fixed, seen)
        from desk_vision import check_fingers
        check_fingers(points3d, points['grasp'][0], now['floor']+FINGER_LOW_MM)
        ev.check_fingers(points['grasp'][0], points3d, now)      # 닫히면서 내려오는 손가락이 화이트보드에 닿지 않는지
        tell(points, steps)
    except ValueError:
        retreat(arm, boxes, here, base)
        raise
    if stage == 'hover':
        lift = [s for s in steps if s[0] == 'J'][:[s[2] for s in steps if s[0] == 'J'].index('lift')+1]
        move(arm, here, [points[s[2]] for s in lift], '지우개 위로 갑니다. 집지 않습니다')
        print('두 손가락의 가운데가 지우개 가운데 위에 있고, 방향이 맞는지 보세요', flush=True)
        time.sleep(3)
        retreat(arm, boxes, points['lift'], base)
        print('책상 전체 자세 도착')
        return
    if any('_' in s[2] for s in steps):     # 피해 가는 길에서는 모서리를 자르지 않고 자리마다 멈춘다.
        cfg.pop('blend_mm', None)
    try:
        pen_pick.run(arm, hand, cfg, points, 0, steps, least=0., watch=ev.rise_watch(arm, eye, finder, camera, now))
    except pen_pick.EmptyHand as error:
        print(f'{error}. 집게를 열고 책상 전체 자세로 돌아갑니다')
        ask('그리퍼를 엽니다')
        hand.verify_idle()
        hand.command(False)
        retreat(arm, boxes, points[error.at], base)
        raise RuntimeError('지우개를 못 잡았음') from None
    print(f'한 사이클 끝. 책상 전체 자세 도착. 사진 찍을 때부터 {time.monotonic()-began:.0f}초')


def trail(arm, points, steps):
    """그림에 그릴, 집게가 지나갈 점들."""
    from dsr_msgs2 import srv
    return [arm.call('motion/fkin', srv.Fkin, pos=[float(v) for v in q], ref=0).conv_posx[:3]
            for s in steps if s[1] != s[2] for q in np.linspace(points[s[1]][1], points[s[2]][1], 9)]


if __name__ == '__main__':
    main()
