#!/usr/bin/env python3
"""펼친 책을 카메라로 찾아, 문제가 있는 단마다 맨 위에서 맨 아래까지 훑으며 사진을 찍는다. 읽는 일은 비전(AI)이 한다.

사용법: .venv/bin/python scripts/page_scan.py find     책과 단을 찾아 훑을 길만 계산하고 HOME. 책으로 내려가지 않는다
        .venv/bin/python scripts/page_scan.py hover    5 cm 더 높은 곳에서 훑는 시늉을 하고 HOME. 찍지 않는다
        .venv/bin/python scripts/page_scan.py scan     종이 앞 210 mm(좁으면 220까지)에서 훑으며 찍고 HOME
        --page left 또는 right   한 쪽만 훑는다. 못 읽은 쪽을 다시 훑을 때 쓴다
        --shots 20               단마다 찍을 장수. 안 적으면 30(한 쪽에 60장)

모두 HOME에서 시작하며 로봇이 움직인다. Enter를 기다리지 않고 이어서 움직이고, --ask면 움직이기 전마다 기다린다.
책은 어느 각도로 놓여 있어도 된다. 돌아간 만큼 카메라를 돌려 다시 보고, 글씨로 위아래를 정한다(upside_down).
왼쪽과 오른쪽은 글씨를 바로 읽는 방향 기준이다. 책을 똑바로 놓으면 왼쪽 쪽은 X가 작은 쪽, 쪽의 위는 Y가 큰 쪽이다.
두 쪽 모두 왼쪽 단의 맨 위에서 시작해 오른쪽 단의 맨 아래에서 끝난다. 단마다 위에서 아래로 훑으며, 사진 번호도 위가 01이다.
단 사이는 HOME을 거치지 않고 바로 옮긴다. 단마다 가운데를 화면 가운데에 두고 종이를 정면으로 본다.
책등 옆처럼 많이 휜 단은 세로로 두 줄(a, b)로 나눠, 줄마다 깊이로 잰 각도에 맞춰 절반씩 찍는다.
찍을 때는 글씨가 번지지 않게 멈춘다. 사진은 바로 읽을 수 있게 세워 쪽마다 다른 폴더(PHOTOS/left/scan_id, PHOTOS/right/scan_id)에 left_1_01.png처럼 남긴다. 나눈 단은 left_2a_01.png, left_2b_01.png다.
집게는 96 mm로 연 채 훑는다. RG2는 닫을수록 손끝이 내려와, 닫으면 손끝이 종이에서 2 mm까지 가까워진다.

비전에 보내는 신호: TOPIC에 std_msgs/String으로 JSON을 보낸다. 예) {"event": "start", "page": "left", "column": 1, ...}
  나눠 찍는 단은 part가 "a"와 "b"로 두 번 온다. 나누지 않으면 part는 ""다. a는 왼쪽, b는 오른쪽이 잘 보인다.
  event는 start(단을 훑기 직전), end(그 단을 다 찍음), abort(훑다가 멈춤). end에는 저장한 사진 경로가 photos로 들어 있다.
  test가 true면 hover이므로 읽지 않는다. 카메라 토픽의 영상은 image_rotation_deg(180 또는 0)만큼 돌아가 있다. 저장한 사진은 바로 서 있다.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import fcntl
import json
import sys
import time

import numpy as np
import yaml

import desk_vision as dv
import eraser_vision as ev
from board_erase import Tee
from capture_photos import CAMERA, to_array

ROOT, CONFIG = ev.ROOT, ev.CONFIG
sys.path.append(str(ROOT/'src/assistant_hmi'))  # 팀 reach.py가 쓴다.
ask = ev.common.common.ask
TOPIC = '/assistant/robot/page_scan'
PHOTOS = ROOT/'datasets/page_scan'
BOOK_XY = (395., -385.)       # 펼친 책의 가운데를 놓을 곳. 2.5 cm까지 어긋나도 된다(계산값). X가 크면 오른쪽 2단에 팔이 안 닿고, Y가 크면 연필꽂이와 가깝다.
SPREAD_MM = (440., 300.)      # 펼친 책의 가로, 세로. 팀 book.yaml의 책 한쪽 220 x 300
SIZE_ERROR_MM = (45., 30.)
WRIST_MAX = 230.              # 손목(6축)을 HOME에서 돌리는 한도(도). 책이 -60도쯤 돌아가 있으면 203도까지 쓴다(계산값).
SAME_VIEW = (5., 3.)          # 카메라가 이만큼(mm, 도)도 안 바뀌면 같은 사진만 찍게 된다.
SLANT = 10.                   # 카메라와 책의 방향이 이보다 다르면(도) 화면 끝에 가까운 책은 잘린 것으로 본다.
SURE = .15                    # 글씨로 본 위아래를 믿는 정도. 2026-12-30의 실제 사진 14장(다섯 곳)은 모두 .3을 넘었다.
TILT_MAX = 30.                # 종이가 이보다 기울어 있으면(도) 책을 눌러 펴야 한다. 실제 책의 왼쪽 쪽 책등 옆 단은 19도였다. 집게와 종이의 거리는 CLEAR_MM으로 따로 본다.
LOOK_MM, LOOK_Z = 480., 20.   # 책 전체를 볼 때 카메라 거리와 종이의 대략 높이
NEAR_MM, HIGHER_MM = 210., 50.    # 훑을 때 종이까지의 거리, 훑기 전후와 hover에서 더 높이는 거리
DISTANCES_MM = (NEAR_MM, 215., 220.)  # 집게가 종이와 가까우면 비전이 요청한 200~220 mm 안에서 이 순서로 띄운다.
EDGE_MM = 10.                 # 쪽의 위와 아래가 화면 안으로 들어올 여유
RAISES_MM = (0., 40., 80., 120.)  # HOME으로 갈 때 먼저 위로 빼 볼 높이
CLEAR_MM = 20.                # 집게와 카메라가 책, 연필꽂이에서 떨어져 있어야 하는 거리
PAGE_SHOTS = dict(left=30, right=30)  # 단마다의 기본 장수. 맨 위와 맨 아래 문제가 2~3장에만 찍혀 두 쪽 모두 늘렸다(2026-12-30).
SHOTS = (2, 40)               # 받아들이는 단마다의 장수
SETTLE_S = .25                # 멈춘 뒤 이만큼 지나 들어온 사진만 쓴다.
STEP = dict(line_speed_mm_s=60., line_acc_mm_s2=200.)   # 찍는 자리 사이(약 11 mm)를 옮기는 속도. 멈춰서 찍으므로 글씨가 번지지 않는다.
MOVE = dict(joint_speed_deg_s=60., joint_acc_deg_s2=80.)  # 큰 이동. 펜, 지우개 작업과 같다.
KEEP_SCANS = 20               # 훑은 사진은 쪽마다 최근 것만 이만큼 남긴다. 한 번에 55 MB쯤이다.
LAST = PHOTOS/'last_book.json'  # 지난번 책 자리. 다음에는 여기부터 봐서 한 번에 찾는다.
PAGES = dict(left='왼쪽', right='오른쪽')


class NotSeen(ValueError):
    """화면에 책이 없음. 다른 곳을 볼 수 있다."""


class WrongSize(ValueError):
    """잰 크기가 펼친 책과 다름."""


def column_name(key):
    """(쪽, 단, 줄)을 읽기 좋은 이름으로 바꾼다."""
    return f'{PAGES[key[0]]} 쪽 {key[1]}단'+(f' {key[2]}줄' if key[2] else '')


FLAT = 3                      # 책을 편 사진에서 1 mm의 픽셀 수
# 책 가운데에서 잰 단의 (가운데, 너비) mm. 2026-12-30 이 문제집 92, 93쪽 사진에서 쟀다. 한 쪽에 문제가 2단으로 있다.
BIN_MM = 8.                   # 종이의 각도를 재는 간격
SPLIT_DEG = 40.               # 한 단 안에서 종이 각도가 이보다 많이 바뀌면 두 줄로 나눠 찍는다.
LEAN_MAX = 30.                # 줄로 나눈 단에서 카메라를 기울이는 한도(도). 더 기울이면 집게가 책과 가까워진다.
GUTTER_MM = 6.
PART = .03                    # 책이 화면의 이만큼만 보여도 그쪽으로 옮겨 다시 본다.
FLOOR_MM = 80.                # 책의 가운데 높이와 이보다 다르면 책이 아니다. 펼친 책은 가장 높은 곳도 45 mm쯤이다.
WHOLE = .15                   # 책이 다 보이면 화면의 이만큼은 넘는다.
NEAR_EDGE = 15                # 크기가 안 맞을 때, 책이 화면 끝에서 이 픽셀 안이면 잘린 것으로 본다.
LAST_MM = 250.                # 지난번 책 자리가 BOOK_XY에서 이보다 멀면 쓰지 않는다.
LOOK_PULLS_MM = (range(0, 161, 20), (0, 15, 30, 45))  # 책 가운데로 갈 수 없을 때 BOOK_XY 쪽으로 당겨 볼 거리(X, Y)
LOOKS = 4                     # 책을 찾으러 옮겨 다니며 보는 최대 횟수
MORE_SPOTS = ((230., -430.),)  # 지난 자리와 BOOK_XY에서 안 보이면 볼 곳
COLUMNS = dict(left=((-118., 82.), (-33., 74.)), right=((60., 83.), (153., 85.)))


def camera_pose(spot, across, normal, distance, camera):
    """종이의 spot을 normal 방향 distance(mm)에서 똑바로 보는 TCP 자세를 구한다.

    across는 화면의 왼쪽이 될 방향이다. 똑바로 놓인 책은 왼쪽에서 오른쪽 방향을 주어 화면에 거꾸로 보이게 한다. 이래야 팔이 먼 쪽까지 닿는다.
    """
    from scipy.spatial.transform import Rotation
    z = -np.asarray(normal, float)/np.linalg.norm(normal)
    x = -np.asarray(across, float)
    x = x-z*(x@z)
    x /= np.linalg.norm(x)
    eye = np.eye(4)
    eye[:3, :3], eye[:3, 3] = np.stack([x, np.cross(z, x), z], 1), np.asarray(spot, float)-distance*z
    tcp = eye@np.linalg.inv(camera)
    return np.r_[tcp[:3, 3], Rotation.from_matrix(tcp[:3, :3]).as_euler('ZYZ', degrees=True)]


def pick_book(found, shape):
    """찾은 것 가운데 가장 크게 보이는 책의 영역을 반환한다. 일부만 보여도 된다."""
    masks = [np.asarray(one.mask, bool) for one in found if one.name == 'math_book']
    mask = max(masks, key=np.sum, default=None)
    if mask is None or mask.sum() < PART*shape[0]*shape[1]:
        raise NotSeen('펼친 책이 안 보임. 책이 정한 자리에 펼쳐져 있는지 보세요')
    return mask


def drop_floor(points, mask):
    """책 높이와 많이 다른 곳을 책의 영역에서 뺀다. 책상 끝 너머 바닥까지 책으로 본 적이 있다(2026-12-30). 깊이가 빈 곳은 남긴다."""
    import cv2
    z = points[..., 2]
    if not np.isfinite(z[mask]).any():
        return mask
    kept = mask & ~(abs(z-np.nanmedian(z[mask])) > FLOOR_MM)
    _, parts, info, _ = cv2.connectedComponentsWithStats(kept.astype(np.uint8))
    return parts == 1+int(np.argmax(info[1:, cv2.CC_STAT_AREA]))


def touches(mask, edge=4):
    """책이 화면 끝에 걸려 잘렸는지 본다."""
    return bool(mask[:edge].any() or mask[-edge:].any() or mask[:, :edge].any() or mask[:, -edge:].any())


def unit(turn):
    """turn(도) 방향의 단위 벡터와, 그 왼쪽으로 90도 돌린 벡터를 구한다."""
    c, s = np.cos(np.radians(turn)), np.sin(np.radians(turn))
    return np.array([c, s]), np.array([-s, c])


def guess_place(points, mask):
    """잘려 보인 책의 (가운데, 긴 변의 방향(도))을 어림한다. 어느 각도로 놓여 있어도 된다. 카메라는 바로 아래를 보고 있어야 한다.

    방향은 화면 끝에 잘린 변을 뺀 나머지 변으로 정한다. 가운데는 잘린 변의 반대쪽 변에서 책 크기의 절반만큼 간 곳이다.
    """
    import cv2
    v, u = np.nonzero(mask & np.isfinite(points).all(2))
    if len(v) < 100:
        raise ValueError('책에서 깊이가 거의 안 잡힘. 빛이 반사되는지 보세요')
    grid = np.stack([u, v, np.ones(len(u))], 1).astype(float)
    to_base = np.linalg.lstsq(grid[::7], points[v, u, :2][::7], rcond=None)[0]   # 픽셀을 베이스 X, Y로 바꾼다.
    outline = max(cv2.findContours(mask.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0], key=cv2.contourArea)
    hull = cv2.approxPolyDP(cv2.convexHull(outline), 3, True)[:, 0].astype(float)
    tall, wide = mask.shape

    def sides(pixels):
        """점마다 화면의 네 끝에 닿았는지."""
        return np.stack([pixels[:, 0] < NEAR_EDGE, pixels[:, 0] >= wide-NEAR_EDGE,
                         pixels[:, 1] < NEAR_EDGE, pixels[:, 1] >= tall-NEAR_EDGE], 1)
    after = np.roll(hull, -1, 0)
    real = ~(sides(hull) & sides(after)).any(1)        # 두 끝이 화면의 같은 끝에 있으면 책의 변이 아니라 잘린 자리다.
    ways = (after-hull)@to_base[:2]
    long, angle = np.hypot(*ways.T)*real, np.degrees(np.arctan2(ways[:, 1], ways[:, 0]))
    if not long.any():
        raise ValueError('책이 화면을 가득 채워 방향을 알 수 없음')

    def off(turn):
        return (angle-turn+45) % 90-45
    turn = max(np.arange(0, 90, 1.), key=lambda t: long[abs(off(t)) < 5].sum())
    near = abs(off(turn)) < 5
    turn += np.average(off(turn)[near], weights=long[near])
    # 긴 변이 어느 쪽인지: 다 보이는 방향은 길이가 책과 같아야 하고, 잘린 방향은 책보다 길 수 없다.
    flat, border, answers = grid@to_base, sides(np.stack([u, v], 1)).any(1), []
    for way in (turn, turn+90):
        middle, wrong, seen = np.zeros(2), 0., []
        for axis, size in zip(unit(way), SPREAD_MM):
            at = flat@axis
            low, high = np.quantile(at, (.001, .999))
            cut = [border[at < low+5].mean() > .5, border[at > high-5].mean() > .5]
            wrong += max(high-low-size, 0) if any(cut) else abs(high-low-size)
            middle += axis*((low+high)/2 if cut[0] == cut[1] else high-size/2 if cut[0] else low+size/2)
            seen.append(high-low)
        answers.append((round(wrong/20), seen[1]-seen[0], tuple(middle), float((way+90) % 180-90)))
    _, _, middle, turn = min(answers)
    return np.array(middle), turn


def page_plane(flat, middle, across, down, half):
    """한 쪽 종이의 평면을 잰다. (가운데 높이, 가로 기울기, 세로 기울기, 휜 정도 mm)를 반환한다. 기울기는 1 mm당 높이 변화다."""
    side, along = (flat[:, :2]-middle)@across, (flat[:, :2]-middle)@down
    inside = (abs(side) < half[0]-25) & (abs(along) < half[1]-20)
    if inside.sum() < 500:
        raise ValueError(f'종이에서 깊이가 {inside.sum()}점만 잡힘. 빛이 반사되는지 보세요')
    grid, z = np.stack([np.ones(inside.sum()), side[inside], along[inside]], 1), flat[inside, 2]
    use = np.ones(len(z), bool)
    for _ in range(3):  # 글씨 가장자리처럼 튀는 점을 빼고 다시 맞춘다.
        fit = np.linalg.lstsq(grid[use], z[use], rcond=None)[0]
        off = abs(z-grid@fit)
        use = off < max(3*np.median(off), 2)
    return (*fit, float(np.quantile(off, .95)))


def edge_turn(flat, middle, yaw):
    """책의 위아래 변에 직선을 맞춰 방향(도)을 다시 잰다. 감싸는 사각형만으로는 같은 책도 0.8~3.0도로 흔들렸다(2026-12-30)."""
    c, s = np.cos(np.radians(yaw)), np.sin(np.radians(yaw))
    side, along = (flat[:, :2]-middle)@[c, s], (flat[:, :2]-middle)@[-s, c]
    places, turns = np.arange(-170, 171, 10), []
    for sign in (1, -1):
        edge = [sign*np.quantile(sign*along[abs(side-x) < 5], .995) for x in places]
        turns.append(np.degrees(np.arctan(np.polyfit(places, edge, 1)[0])))
    return float(yaw+np.mean(turns))


def measure_book(points, mask, flipped=False):
    """펼친 책의 위치와 방향, 두 쪽의 높이와 기울기를 잰다. points는 베이스 기준 점(세로 x 가로 x 3)이다.

    방향은 앉은 사람 쪽에서 바로 읽히는 쪽(-90~90도)으로 본다. flipped면 글씨가 거꾸로 놓인 책으로 본다.
    """
    from assistant_grasp.locate import smallest_box
    flat = points[mask]
    flat = flat[np.isfinite(flat).all(1)]
    if len(flat) < .5*mask.sum():
        raise ValueError(f'책에서 깊이가 {len(flat)/max(mask.sum(), 1):.0%}만 잡힘. 빛이 반사되는지 보세요')
    middle, turn, long, short = smallest_box(flat[::max(1, len(flat)//20000), :2])
    yaw = (np.degrees(turn)+90) % 180-90
    book = dict(xy=np.asarray(middle, float), yaw=float(yaw), size=(float(long), float(short)))
    if any(abs(a-b) > c for a, b, c in zip(book['size'], SPREAD_MM, SIZE_ERROR_MM)):
        raise WrongSize(f'잰 크기 {long:.0f} x {short:.0f} mm가 펼친 책({SPREAD_MM[0]:.0f} x {SPREAD_MM[1]:.0f})과 다름. '
                         '책이 다 펼쳐졌는지, 위에 물건이 없는지 보세요')
    yaw = book['yaw'] = edge_turn(flat, book['xy'], yaw+180*flipped)
    c, s = np.cos(np.radians(yaw)), np.sin(np.radians(yaw))
    across, down = np.array([c, s]), np.array([s, -c])
    book.update(across=across, down=down, pages={})
    for name, sign in (('left', -1), ('right', 1)):
        center = book['xy']+sign*across*long/4
        z, side, along, bend = page_plane(flat, center, across, down, (long/4, short/2))
        normal = np.r_[-side*across-along*down, 1]
        book['pages'][name] = dict(center=np.r_[center, z], normal=normal/np.linalg.norm(normal), slope=along, bend=bend,
                                   tilt=(float(np.degrees(np.arctan(side))), float(np.degrees(np.arctan(along)))))
    return book


def describe(book):
    """잰 결과를 보기 쉽게 출력한다."""
    print(f'책: 가운데 X {book["xy"][0]:.0f}, Y {book["xy"][1]:.0f}, {book["yaw"]:+.1f}도 돌아감, {book["size"][0]:.0f} x {book["size"][1]:.0f} mm')
    for name, page in book['pages'].items():
        side, along = page['tilt']
        print(f'  {PAGES[name]} 쪽: 종이 높이 {page["center"][2]:.0f} mm, 기울기 좌우 {side:+.1f}도 위아래 {along:+.1f}도, 휨 {page["bend"]:.0f} mm')
        if page['bend'] > 10:
            print('  ⚠ 종이가 많이 휘어 있음. 책을 눌러 펴면 더 잘 읽힙니다')


def flatten(color, points, mask, book, lens, eye):
    """책을 바로 위에서 본 사진으로 편다. 1 mm가 FLAT 픽셀이고, 왼쪽 위가 책의 왼쪽 위다. 볼록한 높이도 반영한다."""
    import cv2
    wide, tall = book['size']
    v, u = np.indices((int(tall*FLAT), int(wide*FLAT)))
    side, along = u/FLAT-wide/2, v/FLAT-tall/2
    flat = points[mask]
    flat = flat[np.isfinite(flat).all(1)]
    where = (flat[:, :2]-book['xy'])@book['across']
    places = np.arange(-wide/2+10, wide/2-9, 5)
    height = [np.median(flat[abs(where-x) < 5, 2]) if (abs(where-x) < 5).any() else np.median(flat[:, 2]) for x in places]
    spots = np.concatenate([book['xy']+side[..., None]*book['across']+along[..., None]*book['down'],
                            np.interp(side, places, height)[..., None], np.ones((*side.shape, 1))], -1)@np.linalg.inv(eye).T
    x, y = (lens[k, k]*spots[..., k]/spots[..., 2]+lens[k, 2] for k in (0, 1))
    return cv2.remap(color, x.astype(np.float32), y.astype(np.float32), cv2.INTER_CUBIC)


def ink_of(flat):
    """편 사진에서 둘레보다 어두운 글씨만 고른다."""
    import cv2
    gray = cv2.cvtColor(flat, cv2.COLOR_BGR2GRAY).astype(np.float32)
    return cv2.GaussianBlur(gray, (0, 0), 12)-cv2.GaussianBlur(gray, (0, 0), 1) > 9


def upside_down(flat):
    """편 사진의 글씨가 거꾸로인지 본다. (거꾸로인지, 확실한 정도 0~1)을 반환한다.

    글은 줄이 시작하는 왼쪽이 가지런하고 끝나는 오른쪽은 들쭉날쭉하다. 거꾸로면 오른쪽이 가지런하다.
    """
    import cv2
    ink, scores = ink_of(flat).astype(np.uint8), []
    for join in (5, 8):                            # 한 줄의 글자를 이어 붙일 간격(mm)
        lines = cv2.morphologyEx(ink, cv2.MORPH_CLOSE, np.ones((3, join*FLAT | 1), np.uint8))
        x, y, wide, tall = cv2.connectedComponentsWithStats(lines)[2][1:, :4].T/FLAT
        inside = (x > 8) & (x+wide < ink.shape[1]/FLAT-8) & (y > 8) & (y+tall < ink.shape[0]/FLAT-8)
        use = inside & (wide > 4) & (wide < 95) & (tall > 1.3) & (tall < 8)
        starts, ends = (int((abs(e[:, None]-e[None]) < 1.2).sum())-len(e) for e in (x[use], (x+wide)[use]))
        scores.append((starts-ends)/(starts+ends+20))
    return bool(np.mean(scores) < 0), float(abs(np.mean(scores)))


def set_upright(book, seen):
    """글씨로 책의 위아래를 정해 (책, 바로 편 사진)을 반환한다. 거꾸로면 왼쪽과 오른쪽 쪽도 바꾼다."""
    def flat(one):
        return flatten(seen['color'], seen['points'], seen['mask'], one, seen['lens'], seen['eye'])
    picture = flat(book)
    wrong, sure = upside_down(picture)
    if sure < SURE:
        print(f'  ⚠ 글씨로 책의 위아래를 알 수 없음({sure:.2f}). 앉은 사람 쪽에서 바로 읽히게 놓인 것으로 봅니다')
    elif wrong:
        book = measure_book(seen['points'], seen['mask'], True)
        picture = flat(book)
    # 화면의 오른쪽이 책의 왼쪽이면 1(사진이 거꾸로 찍힘), 같은 쪽이면 -1
    book['view'] = 1 if seen['eye'][:2, 0]@book['across'] < 0 else -1
    return book, picture


def find_columns(flat):
    """편 사진에서 글씨가 있는 곳으로 문제의 단을 찾는다. {쪽: [(가운데, 너비), (가운데, 너비)]}를 책 가운데 기준 mm로 반환한다.

    단 사이의 빈 세로 띠를 찾아 나눈다. 너비가 이상하면 이 문제집에서 잰 COLUMNS를 쓴다.
    """
    ink = ink_of(flat)
    edge = 20*FLAT
    amount = ink[edge:-edge].sum(0).astype(float)
    amount = amount[:len(amount)//FLAT*FLAT].reshape(-1, FLAT).sum(1)    # 1 mm마다 글씨의 양
    smooth = np.convolve(amount, np.ones(5)/5, 'same')
    at, result = np.arange(len(amount))-len(amount)/2+.5, {}
    inner = [COLUMNS['left'][1][0]+COLUMNS['left'][1][1]/2, COLUMNS['right'][0][0]-COLUMNS['right'][0][1]/2]
    between = sum(inner)/2  # 옆 쪽의 글씨를 넘겨보지 않게 두 쪽 사이에서 자른다.
    for name, known in COLUMNS.items():
        (first, wide1), (second, wide2) = known
        low, high = first-wide1/2-12, second+wide2/2+12
        low, high = (low, min(high, between)) if name == 'left' else (max(low, between), high)
        near = (at > (first+wide1/2+second-wide2/2)/2-15) & (at < (first+wide1/2+second-wide2/2)/2+15)
        middle = at[near][smooth[near] <= smooth[near].min()+1e-6].mean()
        columns = []
        for a, b in ((low, middle), (middle, high)):
            part = (at >= a) & (at <= b)
            spots = at[part][np.cumsum(amount[part]) >= .02*amount[part].sum()] if amount[part].sum() else at[:0]
            ends = at[part][np.cumsum(amount[part]) <= .98*amount[part].sum()] if amount[part].sum() else at[:0]
            columns.append(((spots[0]+ends[-1])/2, ends[-1]-spots[0]) if len(spots) and len(ends) else (0., 0.))
        good = all(abs(c-k[0]) < 15 and .65*k[1] < w < 1.35*k[1] for (c, w), k in zip(columns, known))
        if not good:
            print(f'  ⚠ {PAGES[name]} 쪽의 단을 글씨로 못 찾아 이 문제집에서 재 둔 자리를 씁니다')
        result[name] = [(float(c), float(w)) for c, w in columns] if good else list(known)
    return result


def slopes(flat, book, low, high):
    """책 가운데에서 low~high mm 사이의 종이 각도(도)를 BIN_MM마다 잰다. (자리, 높이, 각도)를 반환한다. 오른쪽으로 오르막이 +다."""
    side, along = (flat[:, :2]-book['xy'])@book['across'], (flat[:, :2]-book['xy'])@book['down']
    inside = abs(along) < book['size'][1]/2-20
    at = np.arange(low, high+1e-6, (high-low)/max(3, round((high-low)/BIN_MM)))
    groups = [flat[inside & (abs(side-x) < BIN_MM/2), 2] for x in at]
    if min(map(len, groups)) < 20:
        raise ValueError('단에서 깊이가 잡히지 않은 곳이 있음. 빛이 반사되는지 보세요')
    height = np.array([np.median(g) for g in groups])
    return at, height, np.degrees(np.arctan(np.gradient(height, at)))


def add_columns(book, columns, points, mask):
    """단마다 종이의 높이와 기울기를 재서 book['columns'][쪽, 번호, 줄]에 넣는다. 번호는 왼쪽부터 1, 2다.

    한 단 안에서 종이 각도가 많이 바뀌면 줄 a(왼쪽), b(오른쪽)로 나누고, 아니면 줄은 ''다.
    """
    flat = points[mask]
    flat = flat[np.isfinite(flat).all(1)]
    book['columns'] = {}
    for name, pair in columns.items():
        for number, (side, wide) in enumerate(pair, 1):
            center = book['xy']+side*book['across']
            # page_plane은 가장자리 25 mm를 빼므로 그만큼 넓혀 단 너비만큼 잰다.
            z, slope, along, bend = page_plane(flat, center, book['across'], book['down'], (wide/2+25, book['size'][1]/2))
            low, high = side-wide/2, side+wide/2
            if name == 'left' and number == 2:
                high = min(high+GUTTER_MM, 0.)     # 책등 쪽 글자는 가려져 단의 끝이 짧게 잡힌다.
            at, height, angle = slopes(flat, book, low, high)
            parts = [('', side, z, float(np.degrees(np.arctan(slope))))]
            if angle.max()-angle.min() > SPLIT_DEG:
                # 많이 휜 단은 세로로 두 줄로 나누고, 줄마다 가장 가파른 두 곳의 가운데 각도를 본다.
                parts = []
                for part, use in (('a', at <= (low+high)/2), ('b', at >= (low+high)/2)):
                    middle = at[use].mean()
                    parts.append((part, middle, np.interp(middle, at, height), float(np.clip((angle[use].max()+angle[use].min())/2, -LEAN_MAX, LEAN_MAX))))
            print(f'  {PAGES[name]} 쪽 {number}단: 책 가운데에서 {low:+.0f}~{high:+.0f} mm, 종이 각도 {angle.min():+.0f}~{angle.max():+.0f}도'
                  + (', 많이 휘어 두 줄로 나눔' if len(parts) > 1 else ''))
            for part, middle, z, tilt in parts:
                normal = np.r_[-np.tan(np.radians(tilt))*book['across']-along*book['down'], 1]
                book['columns'][name, number, part] = dict(
                    center=np.r_[book['xy']+middle*book['across'], z], normal=normal/np.linalg.norm(normal), slope=along, bend=bend,
                    side=float(middle), wide=wide, tilt=(tilt, float(np.degrees(np.arctan(along)))))
                print(f'    {part or "한"} 줄: {middle:+.0f} mm, 높이 {z:.0f} mm, 카메라를 좌우 {tilt:+.0f}도로 맞춤')


def sweep(book, key, lens, height, camera, distance):
    """한 단을 훑는 시작과 끝의 TCP 자세. 단의 가운데를 화면 가운데에 두고, 쪽의 위와 아래가 EDGE_MM 여유로 들어오게 정한다."""
    page = book['columns'][key]
    if max(map(abs, page['tilt'])) > TILT_MAX:
        raise ValueError(f'{max(map(abs, page["tilt"])):.0f}도 기울어 있음. {TILT_MAX:.0f}도 안이 되게 책을 눌러 펴세요')
    view = min(lens[1, 2], height-lens[1, 2])/lens[1, 1]*NEAR_MM  # 화면 가운데에서 위아래 끝까지
    reach = max(book['size'][1]/2+EDGE_MM-view, 20.)
    ends = []
    for along in (-reach, reach):
        spot = page['center']+np.r_[book['down']*along, page['slope']*along]
        ends.append(camera_pose(spot, np.r_[page.get('view', book.get('view', 1))*book['across'], 0], page['normal'], distance, camera))
    return ends


def hand_gap(poses, width, points):
    """TCP 자세들에서 집게와 카메라가 points에 가장 가까운 거리(mm)를 구한다. 팀의 reach.py에 있는 집게 모양을 쓴다."""
    from scipy.spatial import cKDTree
    from assistant_grasp.reach import CAMERA as CAMERA_BALLS, hand_balls
    balls, size, _ = hand_balls(width)
    balls, size = np.r_[balls, CAMERA_BALLS]+[0, 0, 28.], np.r_[size, np.full(len(CAMERA_BALLS), 18.)]  # 닫은 손끝은 TCP보다 28 mm 앞이다.
    tree = cKDTree(points)
    return min(float((tree.query(balls@m[:3, :3].T+m[:3, 3])[0]-size).min()) for m in map(ev.matrix, poses))


def obstacles(points):
    """책과 책상의 점에 연필꽂이와 꽂힌 펜을 더한다. 카메라에 걸린 집게를 빼려고 150 mm보다 높은 점은 버린다."""
    flat = points[::4, ::4].reshape(-1, 3)
    flat = flat[np.isfinite(flat).all(1)]
    turn, z = np.meshgrid(np.linspace(0, 2*np.pi, 24), np.arange(0, 146, 8.))
    cup = np.stack([dv.CUP['xy'][0]+dv.CUP['wide']/2*np.cos(turn), dv.CUP['xy'][1]+dv.CUP['wide']/2*np.sin(turn), z], -1)
    return np.r_[flat[flat[:, 2] < 150], cup.reshape(-1, 3)]


def solve(arm, home, pose, near=None):
    """자세의 (TCP, 관절)을 구한다. 손목은 ±180도 안으로 두고, near(관절)를 주면 거기서 덜 도는 쪽으로 둔다.

    손목은 360도 차이가 같은 자세다. near가 없으면 훑다가 180도를 넘을 때 반대로 한 바퀴 돈다. WRIST_MAX는 넘지 않는다.
    로봇은 팔이 닿지 않는 자리를 물어도 못 미친 자리의 관절을 답할 때가 있다. 그대로 가서 20 mm 어긋난 채 멈췄다(2026-12-31).
    그래서 답한 관절로 정말 그 자리에 가는지 다시 계산해, 다르면 닿지 않는 곳으로 본다.
    """
    from dsr_msgs2 import srv
    from assistant_robot.pen_path import require
    from assistant_robot.pen_real import reach
    pose = np.asarray(pose, float)
    q = reach(dv.NearWrist(arm), home, pose)
    there = np.array(arm.call('motion/fkin', srv.Fkin, pos=[float(v) for v in q], ref=0).conv_posx)
    require(np.linalg.norm(there[:3]-pose[:3]) < 1, f'팔이 닿지 않는 위치 {np.round(pose[:3]).tolist()}')
    if near is not None:
        q[5] = min((w for w in (q[5]-360, q[5], q[5]+360) if abs(w) <= WRIST_MAX), key=lambda w: abs(w-near[5]))
    return pose, q


def path_between(arm, home, kind, start, end):
    """지나가는 TCP 자세들을 구한다. 닿지 않거나 관절이 튀면 ValueError."""
    from dsr_msgs2 import srv
    from assistant_robot.pen_path import angle, require

    def fk(q):
        return np.array(arm.call('motion/fkin', srv.Fkin, pos=[float(v) for v in q], ref=0).conv_posx)
    if kind == 'J':
        require(abs(end[1]-start[1])[:5].max() < 180, '관절이 너무 많이 돎')  # 손목은 제자리에서 돌 뿐이라 뺀다.
        path = [fk(q) for q in np.linspace(start[1], end[1], 21)]
    else:
        require(angle(start[0], end[0]) < .5, '직선으로 가는 동안 카메라 방향이 바뀜')
        path, last = [], start[1]
        count = 1+max(2, int(np.linalg.norm(end[0][:3]-start[0][:3])/15))
        for part in np.linspace(0, 1, count):
            pose = np.r_[start[0][:3]+part*(end[0][:3]-start[0][:3]), start[0][3:]]
            q = solve(arm, home, pose, last)[1]
            require(abs(q-last).max() < 15, '직선 도중 관절이 튐')
            path.append(pose)
            last = q
    require(min(np.linalg.norm(p[:2]) for p in path) >= 200, '로봇 몸통과 가까움')
    return path


def column_legs(arm, home, here, ends, key, distance, width, points, above):
    """한 단으로 가서 훑는 길을 만들고 검사한다. above(시작점 위)를 주면 거기를 거쳐 곧게 내려간다. (길, 가장 가까운 거리)를 반환한다."""
    label = column_name(key)
    begin, finish = ends
    go = f'{label} 맨 위로 갑니다(종이에서 {distance:.0f} mm). 가는 길에 물건과 사람이 없어야 합니다'
    legs = [('J', begin, go, None)] if above is None else [('J', above, go, None), ('L', begin, '종이 앞으로 내려갑니다', None)]
    legs.append(('L', finish, f'{label}을 위에서 아래로 훑습니다', key))
    closest = np.inf
    for kind, end, text, _ in legs:
        gap = hand_gap(path_between(arm, home, kind, here, end), width, points)
        if gap < CLEAR_MM:
            raise ValueError(f'"{text}" 구간에서 집게나 카메라가 책 또는 연필꽂이와 {gap:.0f} mm까지 가까워짐({CLEAR_MM:.0f} mm 필요)')
        closest, here = min(closest, gap), end
    return legs, closest


def way_home(arm, home, here, normal, width, points, view=None):
    """here에서 HOME으로 가는 길을 만들고 검사한다. 바로 가면 연필꽂이나 책과 가까울 때만 종이에서 위로 뺀 뒤 간다.

    그래도 가까우면 책을 보던 높은 자리 view를 거쳐 간다.
    """
    base = np.array(home['home_tcp_base_mm_deg'], float), np.array(home['home_joints_deg'], float)
    for high in [[], *([[('J', view, '책을 보던 자리로 갑니다', None)]] if view else [])]:
        for up in RAISES_MM:
            try:
                raised = [('L', solve(arm, home, np.r_[here[0][:3]+up*np.asarray(normal), here[0][3:]], here[1]), '위로 빠집니다', None)] if up else []
                legs = [*raised, *high, ('J', base, 'HOME으로 갑니다', None)]
                stops = [here, *[leg[1] for leg in legs]]
                if all(hand_gap(path_between(arm, home, leg[0], a, b), width, points) >= CLEAR_MM for leg, a, b in zip(legs, stops, stops[1:])):
                    return legs
            except ValueError:
                continue
    raise ValueError('HOME으로 가는 길이 책이나 연필꽂이와 가까움')


def make_route(arm, home, start, book, names, lens, height, camera, higher, width, points):
    """훑는 길 전체를 만들고 검사한다. 움직이지 않는다.

    [(동작, 도착 (TCP, 관절), 안내, 훑는 (쪽, 단, 줄))]와, 단마다 거기서 HOME으로 가는 길 {(쪽, 단, 줄): 길}을 반환한다.

    higher는 종이까지의 거리에 더하는 값이다. scan은 0, hover는 HIGHER_MM이다.
    시작하는 자리로 MoveJ 한 번에 가고, 그 길이 책과 가까울 때만 시작점 위를 거친다.
    """
    route, exits, here = [], {}, start
    for key in [k for k in book['columns'] if k[0] in names]:
        legs, reason, column = None, None, book['columns'][key]
        # 집게는 카메라의 한쪽에 있다. 그쪽에 연필꽂이가 있으면 카메라를 반대로 돌려 찍는다.
        for view, distance, over in ((v, d, o) for v in (book.get('view', 1), -book.get('view', 1)) for d in DISTANCES_MM for o in (False, True)):
            column['view'] = view
            try:
                ends = [solve(arm, home, p, here[1]) for p in sweep(book, key, lens, height, camera, distance+higher)]
                above = solve(arm, home, sweep(book, key, lens, height, camera, distance+higher+HIGHER_MM)[0], here[1]) if over else None
                legs, gap = column_legs(arm, home, here, ends, key, distance+higher, width, points, above)
                # 어느 단에서 멈춰도 바로 HOME으로 올 수 있어야 한다. 찍다가 실패하면 그 길로 온다.
                exits[key] = way_home(arm, home, legs[-1][1], column['normal'], width, points, start)
                break
            except ValueError as error:
                legs, reason = None, reason or error
        if not legs:
            hint = f'. {move_hint(book["xy"])}' if '닿지 않' in str(reason) else ''
            raise ValueError(f'{column_name(key)}: {reason}{hint}')
        print(f'  {column_name(key)}: 종이까지 {distance+higher:.0f} mm, '
              f'{"시작점 위를 거침" if over else "바로 감"}{", 카메라를 반대로 돌림" if view != book.get("view", 1) else ""}, 집게와 가장 가까운 곳 {gap:.0f} mm')
        route += legs
        here = legs[-1][1]
    return [*route, *exits[key]], exits


class Shooter:
    """멈춘 자리에서 한 장씩 찍어 바로 선 사진으로 남긴다. 카메라를 계속 받고 있어 장마다 다시 연결하지 않는다."""

    columns = {}  # make_route가 단마다 정한 view. 1이면 카메라에 거꾸로 보여, 저장할 때 180도 돌린다.

    def __init__(self, node, camera, scan_id, shots, columns):
        from sensor_msgs.msg import Image
        self.columns = columns
        self.node, self.scan_id, self.folder, self.shots, self.frames = node, scan_id, None, shots, []
        self.saver, self.saving = ThreadPoolExecutor(1), []
        self.sub = node.create_subscription(Image, camera+'/color/image_raw', self.keep, 1)

    def count(self, key):
        """이 줄에서 찍을 장수. 둘로 나눈 단은 절반씩 찍는다."""
        shots = self.shots or PAGE_SHOTS[key[0]]
        return max(SHOTS[0], (shots+1)//2) if key[2] else shots

    def keep(self, message):
        """마지막 두 장만 들고 있는다."""
        self.frames = [*self.frames[-1:], message]

    def take(self, limit=5.):
        """멈춘 뒤 SETTLE_S가 지나 들어온 두 장 가운데 더 선명한 것을 반환한다."""
        import cv2
        import rclpy
        start = time.monotonic()
        while time.monotonic() < start+SETTLE_S:
            rclpy.spin_once(self.node, timeout_sec=.02)
        self.frames = []
        while len(self.frames) < 2:
            if time.monotonic() > start+limit:
                raise ValueError('카메라 사진이 안 들어옴. 카메라 터미널과 USB 3 연결을 확인하세요')
            rclpy.spin_once(self.node, timeout_sec=.05)
        photos = [to_array(m) for m in self.frames]
        if photos[0].shape[1] < 1280:
            raise ValueError(f'카메라 해상도가 {photos[0].shape[1]}x{photos[0].shape[0]}으로 낮음. USB 3 연결을 확인하세요')
        return max(photos, key=lambda photo: cv2.Laplacian(cv2.cvtColor(photo, cv2.COLOR_BGR2GRAY), cv2.CV_32F).var())

    def shoot(self, key, number):
        """한 장 찍고 저장할 경로를 반환한다. 저장은 로봇이 다음 자리로 가는 동안 뒤에서 한다. number는 쪽의 위에서부터 센 번호다."""
        self.folder = PHOTOS/key[0]/self.scan_id  # 왼쪽 쪽과 오른쪽 쪽을 다른 폴더에 둔다.
        photo = self.take()
        if not self.folder.exists():
            self.folder.mkdir(parents=True)
            clean_old(self.folder.parent)
        path = self.folder/f'{key[0]}_{key[1]}{key[2]}_{number:02d}.png'
        self.saving.append(self.saver.submit(save_upright, path, photo, self.columns.get(key, {}).get('view', 1) == 1))
        return str(path)

    def finish(self):
        """맡긴 사진이 다 저장될 때까지 기다린다. 저장하지 못한 것이 있으면 ValueError."""
        waiting, self.saving = self.saving, []
        for one in waiting:
            one.result()


def save_upright(path, photo, turned=True):
    """사진을 바로 세워 저장한다. turned면 거꾸로 찍힌 것이므로 180도 돌린다."""
    import cv2
    if not cv2.imwrite(str(path), cv2.rotate(photo, cv2.ROTATE_180) if turned else photo, [cv2.IMWRITE_PNG_COMPRESSION, 1]):
        raise ValueError(f'사진을 저장하지 못함: {path}')


def clean_old(folder):
    """이 프로그램이 만든 scan_id 폴더 가운데 오래된 것을 지워 KEEP_SCANS개만 남긴다."""
    import re
    import shutil
    scans = sorted(p for p in folder.iterdir() if p.is_dir() and re.fullmatch(r'\d{8}_\d{6}', p.name))
    for old in scans[:-KEEP_SCANS]:
        shutil.rmtree(old)


class Signal:
    """비전에 단을 훑기 시작한 것과 끝난 것을 알린다."""

    columns = {}  # 단마다 카메라에 거꾸로 보이는지(view)를 알려 주려고 둔다.

    def __init__(self, node, test):
        from std_msgs.msg import String
        self.kind, self.out = String, node.create_publisher(String, TOPIC, 10)
        self.base = dict(scan_id=time.strftime('%Y%m%d_%H%M%S'), test=test)
        self.key = None

    def send(self, event, key, **more):
        self.key = key if event == 'start' else None
        turned = 180 if self.columns.get(key, {}).get('view', 1) == 1 else 0
        text = json.dumps(dict(event=event, page=key[0], column=key[1], part=key[2], stamp=time.time(), image_rotation_deg=turned, **self.base, **more))
        self.out.publish(self.kind(data=text))
        print(f'신호: {event} {key[0]} {key[1]}{key[2]}, 받는 곳 {self.out.get_subscription_count()}개')

    def abort(self):
        """훑는 중에 멈췄으면 알린다."""
        if self.key:
            self.send('abort', self.key)
            time.sleep(.3)  # 노드를 닫기 전에 나갈 틈


def drive(arm, hand, start, route, exits, signal, shooter=None):
    """검사한 길을 따라 움직인다. 훑는 구간은 앞뒤로 신호를 보내고, shooter가 있으면 같은 간격으로 멈춰 찍는다.

    찍지 못하면 비전에 abort를 보내고, 그 단의 끝까지 가서 exits의 길로 HOME에 온 뒤 ValueError를 낸다.
    """
    here, failed, left = start, None, list(route)
    while left:
        kind, end, text, key = left.pop(0)
        ask(text)
        arm.ready(arm.cfg['tcp'])
        arm.check_pose(here[0])
        arm.check_joints(here[1])
        _, _, width = hand.read()
        if width <= 90:
            raise RuntimeError(f'집게가 {width} mm로 닫힘. 닫으면 손끝이 종이에 가까워지므로 멈춥니다')
        if kind == 'J':
            arm.joint(end[1], end[0])
            here = end
            continue
        arm.cfg.update(STEP)
        if key and shooter:
            signal.send('start', key)
            begin, photos, count = time.monotonic(), [], shooter.count(key)
            for number, part in enumerate(np.linspace(0, 1, count), 1):
                if number > 1:
                    arm.line(np.r_[here[0][:3]+part*(end[0][:3]-here[0][:3]), end[0][3:]], False)
                try:  # 카메라 문제만 여기서 처리한다. 로봇이 못 움직인 것은 그대로 멈춰야 한다.
                    photos.append(shooter.shoot(key, number))
                    if number == count:
                        shooter.finish()  # 비전이 end를 받으면 바로 읽을 수 있게 저장을 마친다.
                except ValueError as error:
                    print(f'찍지 못함: {error}. 더 찍지 않고 빠져나옵니다')
                    failed = error
                    signal.abort()
                    left = list(exits[key])  # 남은 단은 건너뛴다.
                    arm.line(end[0], False)
                    break
            print(f'  {len(photos)}장 찍음, {time.monotonic()-begin:.0f}초: {shooter.folder}')
        else:
            if key:
                signal.send('start', key)
            arm.line(end[0], False)
            photos = []
        arm.check_joints(end[1])
        if key and not failed:
            signal.send('end', key, photos=sorted(photos))
        here = end
    print('HOME 도착')
    if failed:
        raise ValueError(f'찍다가 멈춤: {failed}')


def move_hint(xy):
    """책을 BOOK_XY로 옮기려면 어느 쪽으로 몇 cm인지 말로 바꾼다. 방향은 앉은 사람 기준이다."""
    x, y = (np.array(BOOK_XY)-xy)/10
    parts = [f'{side} {abs(v):.0f} cm' for v, side in ((x, '오른쪽으로' if x > 0 else '왼쪽으로'), (y, '위(사람에게서 먼 쪽)로' if y > 0 else '아래(사람 쪽)로')) if abs(v) >= 1]
    return f'앉은 사람 기준으로 책을 {", ".join(parts)} 옮기세요' if parts else '책을 로봇 쪽으로 조금 옮기거나 덜 돌아가게 놓으세요'


def look_target(arm, home, start, middle, camera, turn=0.):
    """middle(X, Y)이 화면 가운데 오고 화면이 책의 방향 turn(도)과 나란한 자세를 구한다. 팔이 닿는 쪽이면 거꾸로 봐도 된다.

    갈 수 없으면 BOOK_XY 쪽으로 조금씩 당겨, 갈 수 있는 가장 가까운 자리를 쓴다.
    화면에 남는 여유가 가로는 약 120 mm, 세로는 약 35 mm이므로 가로로 먼저 당긴다.
    """
    base = np.array(home['home_tcp_base_mm_deg'], float), np.array(home['home_joints_deg'], float)
    middle, axes = np.asarray(middle, float), np.stack(unit(turn))
    far = axes@(np.array(BOOK_XY)-middle)
    pulls = sorted(((x, y) for x in LOOK_PULLS_MM[0] for y in LOOK_PULLS_MM[1] if x <= abs(far[0]) and y <= abs(far[1])),
                   key=lambda pull: max(pull[0]/120, pull[1]/35)+.01*sum(pull)/100)
    sides = sorted((1, -1), key=lambda side: abs((turn+90*(1-side)-15+180) % 360-180))  # 팔이 닿는 카메라 방향은 -60~90도다(계산값).
    reason = None
    for pull, side in ((p, s) for p in pulls for s in sides):
        spot = middle+(np.sign(far)*pull)@axes
        try:
            target = solve(arm, home, camera_pose([*spot, LOOK_Z], [*side*axes[0], 0], [0, 0, 1], LOOK_MM, camera), start[1])
            for a, b in ((start, target), (target, base)):
                if min(p[2] for p in path_between(arm, home, 'J', a, b)) < ev.SAFE_Z_MM:
                    raise ValueError('보러 가는 길이 너무 낮음')
        except ValueError as error:
            reason = reason or error
            continue
        if any(pull):
            print(f'  책 가운데(X {middle[0]:.0f}, Y {middle[1]:.0f})까지는 갈 수 없어 X {spot[0]:.0f}, Y {spot[1]:.0f}에서 봅니다')
        return target
    raise ValueError(f'책을 볼 자리에 갈 수 없음({reason}). {move_hint(middle)}')


def look(arm, home, eye, finder, camera, start, middle, turn, points_out):
    """middle(X, Y)이 화면 가운데 오게 가서 책을 잰다. 카메라는 turn(도)만큼 돌린다. (책 또는 None, 대략 가운데, 대략 방향)을 반환한다."""
    from assistant_grasp.locate import cloud, steady
    from assistant_robot.pen_path import angle
    target = look_target(arm, home, start, middle, camera, turn)
    if points_out.get('mask') is not None and np.linalg.norm(target[0][:3]-start[0][:3]) < SAME_VIEW[0] and angle(target[0], start[0]) < SAME_VIEW[1]:
        raise ValueError(f'책이 멀어 화면에 다 담을 수 없음. {move_hint(np.asarray(middle, float))}')
    arm.ready(arm.cfg['tcp'])
    arm.check_joints(start[1])
    arm.joint(target[1], target[0])
    points_out['here'] = target
    color, depths, lens, tcp = eye.shoot(arm)
    ev.keep(color, depths, lens, tcp, folder=PHOTOS)
    points = cloud(steady(np.asarray(depths)), lens, ev.matrix(tcp)@camera)
    mask = drop_floor(points, pick_book(finder(color), color.shape))
    points_out.update(points=points, lens=lens, height=color.shape[0], color=color, mask=mask, eye=ev.matrix(tcp)@camera)
    if touches(mask):
        return None, *guess_place(points, mask)
    if mask.sum() < WHOLE*mask.size:  # 화면 끝에 걸리지도 않았는데 작으면 펼친 책이 아니다.
        raise NotSeen('책으로 보인 것이 너무 작음. 책이 펼쳐져 있는지 보세요')
    try:
        book = measure_book(points, mask)
    except WrongSize:
        if touches(mask, NEAR_EDGE):  # 화면 끝에 아슬아슬하게 잘렸다.
            return None, *guess_place(points, mask)
        raise
    if touches(mask, NEAR_EDGE) and abs((book['yaw']-turn+90) % 180-90) > SLANT:  # 비스듬한 책은 모서리만 잘려도 크기가 맞아 보인다.
        return None, *guess_place(points, mask)
    return book, book['xy'], book['yaw']


def last_place():
    """지난번 책의 (자리, 방향(도))을 읽는다. 없거나 정한 자리에서 LAST_MM 넘게 떨어져 있으면 똑바로 놓인 BOOK_XY를 쓴다."""
    try:
        x, y, turn = (*json.loads(LAST.read_text()), 0.)[:3]
        place, turn = np.array([x, y], float), float(turn)
        if np.linalg.norm(place-BOOK_XY) < LAST_MM and np.isfinite(turn):
            return place, turn
    except (OSError, ValueError, TypeError):
        pass
    return np.array(BOOK_XY), 0.


def find_book(arm, home, eye, finder, camera):
    """책을 찾아 잰다. 잘려 보이면 책 쪽으로 옮기고 책만큼 돌려서 다시 보고, 안 보이면 다음 자리를 본다.

    (책, 찍은 자료)를 반환하고 보던 자리에 남는다.
    """
    seen = dict(here=(np.array(home['home_tcp_base_mm_deg'], float), np.array(home['home_joints_deg'], float)))
    base, (last, turn) = seen['here'], last_place()
    spots = [last, *[np.array(s) for s in (BOOK_XY, *MORE_SPOTS) if np.linalg.norm(last-s) > 100]]
    spot, text, why = spots.pop(0), '책을 보러 갑니다. 손목이 크게 돕니다. 카메라 선과 주변을 보세요', None
    try:
        for _ in range(LOOKS):
            ask(text)
            try:
                book, spot, turn = look(arm, home, eye, finder, camera, seen['here'], spot, turn, seen)
            except NotSeen as error:
                if not spots:
                    raise
                spot, turn, text, why = spots.pop(0), 0., '여기에는 책이 없어, 다른 자리를 봅니다', error
                continue
            if book:
                PHOTOS.mkdir(parents=True, exist_ok=True)
                LAST.write_text(json.dumps([*[float(v) for v in book['xy']], float((turn+90) % 180-90)]))
                return book, seen
            text, why = f'책이 화면에서 잘려 있어, 가운데 오게 옮기고 책({turn:+.0f}도)에 맞춰 돌려 다시 잽니다', '책이 화면 밖으로 잘림'
        raise ValueError(f'{LOOKS}번 봤지만 책을 다 담지 못함({why}). 책 가운데를 X {BOOK_XY[0]:.0f}, Y {BOOK_XY[1]:.0f}에 두세요')
    except ValueError:
        if seen['here'] is not base:
            ev.go_home(arm, home, seen['here'])
        raise


def main():
    parser = argparse.ArgumentParser(formatter_class=argparse.RawDescriptionHelpFormatter, description=__doc__)
    parser.add_argument('stage', choices=('find', 'hover', 'scan'))
    parser.add_argument('--page', choices=('both', *PAGES), default='both')
    parser.add_argument('--shots', type=int, help='단마다 찍을 장수. 안 적으면 30')
    ev.common.common.add_auto(parser)
    parser.add_argument('--camera', default=CAMERA)
    args = parser.parse_args()
    if not ev.env_ready():
        parser.error('이 터미널에 로봇 설정이 없음. 먼저 이 줄을 실행하세요: cd ~/cobot2_ws && source scripts/pen_env.bash')
    if args.shots is not None and not SHOTS[0] <= args.shots <= SHOTS[1]:
        parser.error(f'단마다 찍을 장수는 {SHOTS[0]}~{SHOTS[1]}장')
    try:
        from assistant_grasp.segment import MODEL, Segmenter
        finder = Segmenter().find if MODEL.exists() else parser.error(f'모델 파일이 없음: {MODEL}')
    except ModuleNotFoundError as error:
        parser.error(f'{error.name}이 없음. python3 대신 .venv/bin/python으로 실행하세요')
    ev.common.common.AUTO = args.auto
    if (ROOT/'log').is_dir():
        sys.stdout = Tee(sys.stdout, ROOT/'log/page_scan.log')
    print('실행: page_scan '+' '.join(sys.argv[1:]))
    import rclpy
    from rclpy.signals import SignalHandlerOptions
    from dsr_msgs2 import srv
    from assistant_robot.pen_path import require
    from assistant_robot.pen_real import RG2, Arm
    cfg = dict(yaml.safe_load((CONFIG/'pen_real.yaml').read_text()), **MOVE)
    home = yaml.safe_load((CONFIG/'m0609_home.yaml').read_text())
    with (ROOT/'build/pen_real.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        rclpy.init(args=[], signal_handler_options=SignalHandlerOptions.NO)
        node, hand, signal = rclpy.create_node('page_scan'), None, None
        try:
            arm, camera = Arm(node, cfg), ev.camera_in_tcp(cfg['tcp'])
            arm.ready(cfg['tcp'])
            require(arm.call('system/get_robot_mode', srv.GetRobotMode).robot_mode == 1, '자동 모드가 아님')
            ev.at_home(arm, home)
            hand = RG2(node, cfg)
            _, _, width = hand.read()
            require(width > 90, f'집게가 {width} mm로 닫혀 있음. 잡은 것을 받치고 gripper.py open으로 먼저 여세요')
            signal = Signal(node, args.stage == 'hover')
            eye = ev.Eye(node, args.camera, 5)
            book, seen = find_book(arm, home, eye, finder, camera)
            here = seen['here']
            try:
                book, picture = set_upright(book, seen)
                describe(book)
                names = tuple(PAGES) if args.page == 'both' else (args.page,)
                columns = find_columns(picture)
                add_columns(book, columns, seen['points'], seen['mask'])
                route, exits = make_route(arm, home, here, book, names, seen['lens'], seen['height'], camera,
                                          HIGHER_MM if args.stage == 'hover' else 0., width, obstacles(seen['points']))
                signal.columns = book['columns']
            except ValueError:
                ev.go_home(arm, home, here)
                raise
            if args.stage == 'find':
                print('훑을 길 검사 통과. 내려가지 않고 돌아갑니다')
                ev.go_home(arm, home, here)
                return
            drive(arm, hand, here, route, exits, signal,
                  Shooter(node, args.camera, signal.base['scan_id'], args.shots, book['columns']) if args.stage == 'scan' else None)
        except (KeyboardInterrupt, EOFError):
            print('작업자가 멈춤')
            raise SystemExit(1) from None
        except (ValueError, RuntimeError, OSError) as error:
            print(f'중단: {error}')
            raise SystemExit(1) from None
        finally:
            if signal:
                signal.abort()
            if hand:
                hand.client.close()
            node.destroy_node()
            rclpy.shutdown()


if __name__ == '__main__':
    main()
