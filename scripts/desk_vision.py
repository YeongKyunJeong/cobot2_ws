#!/usr/bin/env python3
"""카메라로 보드 지우개나 펜을 찾아 집는다. 집은 뒤의 동작과 놓는 곳은 처음에 만든 코드와 같다.

사용법: .venv/bin/python scripts/desk_vision.py board ref     기준 만들기. 보드 지우개를 저장한 자리에 두고 한 번만
        .venv/bin/python scripts/desk_vision.py board hover   찾아서 그 위 5 cm까지만 갔다가 HOME. 집지 않는다
        .venv/bin/python scripts/desk_vision.py board cycle   찾아 집기 -> 보드 지우기 -> 저장한 제자리에 놓기 -> HOME
        .venv/bin/python scripts/desk_vision.py pen ref       기준 만들기. 펜을 저장한 자리(pen_grasp)에 기대 꽂고 한 번만
        .venv/bin/python scripts/desk_vision.py pen hover     연필꽂이의 펜을 찾아 그 위(위치 2)까지만 갔다가 HOME. 집지 않는다
        .venv/bin/python scripts/desk_vision.py pen cycle     연필꽂이의 펜을 찾아 꺼내 갖다준 뒤 HOME
        .venv/bin/python scripts/desk_vision.py pen_return ref     기준 만들기. 펜을 저장한 책상 자리(pen_desk_grasp)에 두고 한 번만
        .venv/bin/python scripts/desk_vision.py pen_return hover   책상의 펜을 찾아 그 위 10 cm까지만 갔다가 HOME. 집지 않는다
        .venv/bin/python scripts/desk_vision.py pen_return cycle   책상의 펜을 찾아 집기 -> 기울여 연필꽂이에 놓기 -> HOME

HOME에서 집게를 연 채 시작하며 로봇이 움직인다. Enter를 기다리지 않고 이어서 움직이고, --ask면 움직이기 전마다 기다린다.
보는 방법과 재는 방법은 eraser_vision.py, 지우는 동작은 board_erase.py, 펜을 꺼내고 꽂는 동작은 pen_pick.py를 그대로 쓴다.
높이는 저장한 값으로 고정한다. 보드 지우개를 잡은 채 멈추면 board_erase.py finish로 돌려놓는다.
"""
import argparse
import fcntl
import sys
import time

import numpy as np
import yaml

import board_erase
import eraser_vision as ev
import moved_grasp
import pen_pick
from capture_photos import CAMERA

ROOT, CONFIG = pen_pick.ROOT, pen_pick.CONFIG
ask = pen_pick.common.ask
# grasp는 저장한 잡는 자세, shift는 기준에서 옮겨도 되는 거리, floor는 바닥 높이가 달라도 되는 정도(mm)다.
# 보드 지우개는 잡은 높이가 달라지면 보드를 누르는 힘이 달라지므로 바닥 높이를 더 엄하게 본다.
CUP = dict(xy=(319., -88.), top=95., wide=74.)  # 연필꽂이 가운데, 높이, 지름(mm). 팀 scene.yaml에서 잰 값이다.
CUP_MOVED_MM = 25.  # 연필꽂이가 이보다 옮겨져 있으면 집지 않는다. 펜을 꽂는 자리는 고정이기 때문이다.
PEN_MM = (133., 11.)  # 펜의 길이와 굵기
HELD_MM = pen_pick.HELD_MM  # 4.2. 펜을 잡고 닫은 폭이 이보다 작으면 빈손이다. 잡았을 때 4.8~7.4, 빠졌을 때 3.7, 빈손일 때 2.7 mm였다.
PEN_LOW_MM = 8.     # 연필꽂이 안에서 펜 아래 끝의 높이
# 펜을 저장한 자리에 처음과 같은 방향으로 놓으려고 놓는 곳 위에서 손목을 두 번에 나눠 돌리는 순서. 나머지는 pen_pick.STEPS와 같다.
TURN_STEPS = (
    *pen_pick.STEPS[:5],
    ('J', 'lift', 'carry_half', True, '놓을 곳 위로 옮깁니다'),
    ('J', 'carry_half', 'carry', True, '놓을 곳 위에서 손목을 돌려 펜 방향을 맞춥니다'),
    *pen_pick.STEPS[6:],
)
# 돌려놓기에서 펜이 많이 돌아가 있으면 펜 위에서 손목을 나눠 돌린다. 연필꽂이에 넣는 동작은 pen_pick.BACK_STEPS와 같다.
TURN_BACK_STEPS = (
    pen_pick.BACK_STEPS[0],
    ('J', 'home', 'desk_half', False, '책상의 펜 위로 갑니다. 가는 길에 물건과 사람이 없어야 합니다'),
    ('J', 'desk_half', 'desk_lift', False, '펜 위에서 손목을 펜 방향으로 돌립니다'),
    *pen_pick.BACK_STEPS[2:5],
    ('J', 'desk_lift', 'desk_half', True, '손목을 되돌립니다'),
    ('J', 'desk_half', 'holder_above', True, '연필꽂이 위로 옮깁니다'),
    *pen_pick.BACK_STEPS[6:],
)
# 보드 지우개를 찾은 자리에서 집어 보드 위(board)로 바로 가는 순서. half는 손목을 많이 돌릴 때만 거친다.
BOARD_STEPS = (
    ('open', 'home', 'home', False, '그리퍼를 96 mm로 엽니다'),
    ('J', 'home', 'above', False, '지우개 5 cm 위로 갑니다. 가는 길에 물건과 사람이 없어야 합니다'),
    ('S', 'above', 'grasp', False, '지우개로 내려갑니다. 지우개가 두 손가락 사이에 있어야 합니다'),
    ('close', 'grasp', 'grasp', False, f'{board_erase.CLOSE_MM:g} mm를 목표로 {board_erase.FORCE_N:.0f} N으로 닫습니다'),
    ('S', 'grasp', 'above', True, '지우개를 들어 올립니다'),
    ('J', 'above', 'board', True, '보드의 지우기 시작하는 곳 위로 옮깁니다'),
)
BOARD_TURN_STEPS = (
    BOARD_STEPS[0],
    ('J', 'home', 'half', False, BOARD_STEPS[1][4]),
    ('J', 'half', 'above', False, '지우개 위에서 손목을 지우개 방향으로 돌립니다'),
    *BOARD_STEPS[2:5],
    ('J', 'above', 'half', True, '손목을 되돌립니다'),
    ('J', 'half', 'board', True, BOARD_STEPS[5][4]),
)
# 보드 왼쪽은 오른쪽보다 세게 눌린다(왼쪽 24~27 N, 오른쪽 15 N). 처음 댈 때는 33~37 N이라 한계 35 N에 걸렸다(2026-12-30).
# 5 N에 닿는 높이에서 2.7 mm 더 눌러 33~37 N이므로 1 mm에 11 N쯤이다. 왼쪽 두 모서리만 1 mm 덜 누른다.
LEFT_SOFTER_MM = 1.
BOARD_HELD_MM = 40.  # 지우개를 잡은 폭은 42.5~43.1 mm다. 빈손도 42.5에서 멈추므로 잡았는지는 보드에 댄 힘으로 확인한다.
DESK_MM = ((230., 600.), (-480., -150.))  # 책상의 펜을 집는 X, Y 범위. 사진으로 높은 물건이 없는 것을 본 곳이고, 왼쪽(X 100쯤)에는 흰 거치대가 있다.
CUP_GAP_MM = 110.   # 책상의 펜을 집으러 내려갈 때 집게 가운데가 연필꽂이 가운데에서 떨어질 거리. 꽂이 반지름 37 + 벌린 집게 반 폭 65
FINGERS_MM = (44., 66., 12.)  # 96 mm로 열었을 때 손가락이 내려오는 곳: 가운데에서 닫히는 쪽으로 44~66, 옆으로 ±12 (어림값)
KINDS = dict(
    board=dict(name='board_eraser', label='보드 지우개', size=(121., 50.), error=(16., 14.), top=None, spot_z=20.,
               grasp='board_eraser_grasp', shift=200., floor=3., ref=CONFIG/'board_eraser_ref.yaml'),
    pen=dict(name='pen', label='연필꽂이의 펜', grasp='pen_grasp', spot_z=25., ref=CONFIG/'pen_ref.yaml'),
    pen_return=dict(name='pen', label='펜', size=(133., 11.), error=(25., 12.), top=5.5, spot_z=5.,
             grasp='pen_desk_grasp', shift=360., floor=6., ref=CONFIG/'pen_return_ref.yaml'))


def yellow_cup(image):
    """사진에서 노란 연필꽂이의 (가운데, 반지름)을 픽셀로 구한다."""
    import cv2
    hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
    yellow = cv2.morphologyEx(cv2.inRange(hsv, (15, 110, 80), (40, 255, 255)), cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
    blobs = cv2.findContours(yellow, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0]
    if not blobs:
        raise ValueError('노란 연필꽂이가 보이지 않음')
    return cv2.minEnclosingCircle(max(blobs, key=cv2.contourArea))


def cup_pen(image, lens, camera, finder):
    """연필꽂이를 위에서 찍은 사진에서 펜 윗부분의 위치와 기댄 방향을 잰다. 못 믿으면 ValueError."""

    def ground(pixel, height):
        """사진의 점을 베이스 기준 그 높이의 X, Y로 바꾼다."""
        ray = camera[:3, :3]@[(pixel[0]-lens[0, 2])/lens[0, 0], (pixel[1]-lens[1, 2])/lens[1, 1], 1.]
        return camera[:2, 3]+ray[:2]*(height-camera[2, 3])/ray[2]
    middle, radius = yellow_cup(image)
    cup, wide = ground(middle, CUP['top']), 2*radius/lens[0, 0]*(camera[2, 3]-CUP['top'])
    gap = np.linalg.norm(cup-CUP['xy'])
    if gap > CUP_MOVED_MM or abs(wide-CUP['wide']) > 14:
        raise ValueError(f'연필꽂이가 원래 자리에서 {gap:.0f} mm 떨어져 보임(지름 {wide:.0f} mm). 자리와 주변의 노란 물건을 확인하세요')
    pens = []
    for one in finder(image):
        if one.name != 'pen':
            continue
        spots = np.argwhere(np.asarray(one.mask, bool))[:, ::-1].astype(float)
        center = spots.mean(axis=0)
        axis = np.linalg.svd(np.cov((spots-center).T))[0][:, 0]
        along = (spots-center)@axis
        ends = [center+axis*v for v in np.quantile(along, [.005, .995])]
        # 위에서 보면 꽂이 밖으로 기운 윗부분이 꽂이 가운데에서 더 멀다. 양 끝이 다 검은 펜이라 색으로는 구분하지 못한다.
        low, high = sorted(ends, key=lambda end: np.linalg.norm(end-middle))
        long = np.linalg.norm(high-low)
        half = PEN_MM[1]/2*lens[0, 0]/(camera[2, 3]-120)
        if long > 4*half:                     # 끝이 아니라 끝에서 굵기의 절반만큼 안쪽, 곧 동그란 끝의 가운데를 쓴다.
            step = (high-low)/long*half
            low, high = low+step, high-step
        else:
            low = high = center
        foot, top = ground(low, PEN_LOW_MM), ground(high, 120.)
        for _ in range(5):                    # 많이 기울수록 윗부분이 낮다. 펜 길이로 높이를 맞춘다.
            top = ground(high, PEN_LOW_MM+np.sqrt(max(PEN_MM[0]**2-np.sum((top-foot)**2), 80**2)))
        if np.linalg.norm(top-cup) < CUP['wide']/2+45 and all(np.linalg.norm(top-other[0]) > 8 for other in pens):
            pens.append((top, foot, long > 4*half, float(one.score)))
    if len(pens) != 1:
        raise ValueError(f'연필꽂이에 보이는 펜 수가 {len(pens)}개. 한 자루만 꽂혀 있어야 합니다')
    top, foot, seen, score = pens[0]
    lean = top-(foot if seen else cup)
    way = float(np.degrees(np.arctan2(lean[1], lean[0]))) if np.linalg.norm(lean) > 8 else None  # 거의 서 있으면 방향이 없다.
    print(f'연필꽂이 가운데 {cup.round(1).tolist()}, 펜 윗부분 {top.round(1).tolist()} mm, '
          f'{"거의 서 있음" if way is None else f"{way:.0f}도 쪽으로 기댐"}, 확신도 {score:.2f}')
    return dict(xy=[float(v) for v in top], cup=[float(v) for v in cup], way=way)


def check_cup_ref(taught, now):
    """기준을 만들 때 펜 윗부분이 저장한 잡는 자리에 있는지 본다."""
    gap = np.linalg.norm(np.subtract(now['xy'], taught[:2]))
    print(f'저장한 잡는 곳과 펜 윗부분의 거리 {gap:.1f} mm')
    if gap > 25 or now['way'] is None:
        raise ValueError('펜이 저장한 자리에 기대 있지 않은 것 같음. 기준을 저장하지 않음')


def turned(pose, angle):
    """저장한 자세를 그 자리에서 수직축으로 angle도 돌린다. 위치, 높이, 기울기는 그대로다."""
    result = np.array(pose['tcp_base_mm_deg'], float)
    result[3] = (result[3]+angle+180) % 360-180
    return saved(result)


class NearWrist:
    """역기구학 답의 6축을 -180~180도로 바꾼다. 360도 차이는 같은 자세이므로 손목이 덜 감기는 쪽을 쓴다. 계산에만 쓴다."""

    def __init__(self, arm):
        self.arm = arm

    def call(self, name, kind, **values):
        result = self.arm.call(name, kind, **values)
        if name == 'motion/ikin':
            q = [float(v) for v in result.conv_posj]
            if abs(q[5]) <= 360:                 # 답이 없을 때 오는 큰 값은 그대로 두어 reach가 거부하게 한다.
                q[5] = (q[5]+180) % 360-180
            result.conv_posj = q
        return result


def cup_plan(arm, home, poses, ref, now, view=None):
    """기준에서 펜 윗부분이 옮겨지고 기댄 방향이 돌아간 만큼 저장한 잡는 자세를 옮겨 한 사이클을 검사한다.

    집게는 180도 돌아도 같으므로 덜 도는 쪽을 먼저 해 본다. 막히면 최대 45도 덜 돌려 잡는다.
    펜보다 덜 돌려 잡은 만큼 놓는 곳에서 손목을 돌려, 펜이 저장한 자리에 처음과 같은 방향으로 놓이게 한다.
    (위치와 관절, 실행할 순서)를 반환한다.
    """
    from assistant_robot.pen_real import reach
    arm = NearWrist(arm)
    low, high = (np.array(poses['pen_'+k]['tcp_base_mm_deg'], float) for k in ('grasp', 'lift'))
    real = 0. if now['way'] is None else (now['way']-ref['way']+180) % 360-180  # 펜이 기댄 방향이 실제로 돌아간 각도
    c, s = np.cos(np.radians(real)), np.sin(np.radians(real))
    xy = np.array(now['xy'])+np.array([[c, -s], [s, c]])@np.subtract(low[:2], ref['xy'])
    turn = (real+90) % 180-90
    reasons = []
    for angle in (turn, turn-180 if turn > 0 else turn+180, turn/2):
        pose = np.r_[xy, low[2:]]
        pose[3] = (pose[3]+angle+180) % 360-180
        changed = dict(poses, pen_grasp=saved(pose), pen_lift=saved(raised(pose, high[2]-low[2])))
        rest = (angle-real+180) % 360-180        # 놓는 곳에서 더 돌릴 각도
        ways = [(pen_pick.NAMES, pen_pick.STEPS)]
        try:
            if abs(rest) > 1:
                changed.update(pen_carry=turned(poses['pen_carry'], rest), pen_place=turned(poses['pen_place'], rest))
                # 한 번에 못 돌면 손목이 도는 양의 절반에서 한 번 쉰다. 집게가 아래를 보므로 손목(6축)은 수직축과 반대로 돈다.
                first, last = (reach(arm, home, np.array(changed[k]['tcp_base_mm_deg'], float))[5] for k in ('pen_lift', 'pen_carry'))
                changed['pen_carry_half'] = turned(changed['pen_carry'], (last-first)/2)
                ways.append(((*pen_pick.NAMES, 'carry_half'), TURN_STEPS))
            points = None
            for names, steps in ways:
                try:
                    with ev.log_only():
                        points, steps = ev.plan_from(arm, home, changed, names, steps, view=view)
                    break
                except ValueError as error:
                    reasons.append(str(error))
            if points is None:
                continue
        except ValueError as error:
            reasons.append(str(error))
            continue
        with ev.log_only():
            print(f'잡는 자리: 저장한 곳에서 X {pose[0]-low[0]:+.1f}, Y {pose[1]-low[1]:+.1f} mm, 집게 회전 {angle:+.0f}도')
            print(f'펜 방향을 처음과 맞추려고 손목을 {rest if abs(rest) > 1 else 0:+.0f}도 돌림', flush=True)
        return points, steps
    raise ValueError('이쪽으로 기댄 펜은 꺼낼 수 없음. 펜을 다른 쪽으로 기대 주세요: '+' / '.join(dict.fromkeys(reasons)))


def cup_empty(image, finder):
    """연필꽂이 위로 들어 올린 자리에서 찍은 사진에서 꽂이가 비었는지 본다. 비었으면 펜은 집게에 있다.

    집게와 펜 끝이 모두 검어 집게 사이는 구분하기 어렵다. 꽂이 안은 이 자리에서 항상 같은 곳에 잘 보인다.
    """
    middle, radius = yellow_cup(image)
    if not 85 < radius < 140:                 # 빈 꽂이를 이 높이에서 찍었을 때 111픽셀이었다.
        raise ValueError(f'연필꽂이가 이상하게 보임: 반지름 {radius:.0f}픽셀')
    for one in finder(image):
        if one.name == 'pen':
            center = np.argwhere(np.asarray(one.mask, bool))[:, ::-1].mean(axis=0)
            if np.linalg.norm(center-middle) < .75*radius:
                return False
    return True


def cup_checker(arm, eye, finder):
    """들어 올린 뒤 펜을 잡았는지 카메라로 보는 함수를 만든다. 사진이 없으면 집게 폭만 믿는다."""
    def seen():
        try:
            color, depths, lens, tcp = eye.shoot(arm)
            ev.keep(color, depths, lens, tcp, folder=ROOT/'datasets/desk_vision/pen_held')
            empty = cup_empty(color, finder)
        except ValueError as error:
            print(f'카메라로 확인하지 못해 집게 폭으로 판단합니다: {error}')
            return True
        print('카메라 확인: '+('연필꽂이가 비었음 -> 펜을 잡았음' if empty else '펜이 연필꽂이에 남아 있음 -> 못 잡았음'), flush=True)
        return empty
    return seen


def cup_watch(arm, eye, finder):
    """연필꽂이에서 꺼내며 찍어, 꽂이에 펜이 남았는지 보는 RiseWatch를 만든다."""
    return ev.RiseWatch(arm, eye, finder, lambda color, found, lens, tcp: not cup_empty(color, lambda _: found),
                        cup_checker(arm, eye, finder), '펜', ROOT/'datasets/desk_vision/pen_held')


def carry_pen(arm, hand, cfg, points, steps, seen=None, least=HELD_MM, label='펜', usual=None, watch=None):
    """펜이나 보드 지우개를 옮긴다. 잡았는지는 seen(카메라)과 폭으로 본다. 못 잡았으면 집게를 열고 HOME으로 간다.

    돌아가는 길은 steps를 거꾸로 간다. usual을 주면 그 순서(HOME에서 가는 길)를 거꾸로 간다.
    """
    try:
        pen_pick.run(arm, hand, cfg, points, 0, steps, least=least, seen=seen, watch=watch)
    except pen_pick.EmptyHand as error:
        print(f'{error}. 집게를 열고 HOME으로 돌아갑니다')
        steps = usual or [(s[0], *('home' if name == 'view' else name for name in s[1:3]), *s[3:]) for s in steps]  # 보던 자리 대신 HOME으로 간다.
        close = [s[0] for s in steps].index('close')
        came = steps[1:close]                     # 물건까지 간 길. 거기 있는 자리면 그 길로, 옮기던 중이면 옮긴 길부터 되돌아간다.
        if error.at not in [s[2] for s in came]:
            arrive = [s[2] for s in steps[close+1:]].index(error.at)+close+1
            came = (*came[:-1], *steps[close+2:arrive+1])
        else:
            came = came[:[s[2] for s in came].index(error.at)+1]
        back = [(s[0], s[2], s[1], False, 'HOME으로 갑니다' if s[1] == 'home' else '온 길로 되돌아갑니다') for s in came[::-1]]
        pen_pick.run(arm, hand, cfg, points, 0, (('open', error.at, error.at, True, '그리퍼를 엽니다'), *back))
        raise RuntimeError(f'{label}을(를) 못 잡았음') from None


def looker(kind):
    """find_eraser에 넣을 함수를 만든다. 찍은 사진을 datasets/desk_vision에 남기고 kind를 잰다."""
    def look(arm, eye, finder, camera):
        color, depths, lens, tcp = eye.shoot(arm)
        ev.keep(color, depths, lens, tcp, folder=ROOT/'datasets/desk_vision'/kind['name'])
        seen = ev.matrix(tcp)@camera
        if kind['grasp'] == 'pen_grasp':
            return cup_pen(color, lens, seen, finder)
        if kind['grasp'] != 'pen_grasp':
            from assistant_grasp.locate import cloud, steady
            look.points = cloud(steady(np.asarray(depths)), lens, seen)
        return ev.measure(color, depths, lens, seen, lambda image: outside_cup(image, finder(image)), kind)
    return look


def outside_cup(image, found):
    """찾은 것 가운데 연필꽂이에 꽂혀 있는 펜을 뺀다."""
    try:
        middle, radius = yellow_cup(image)
    except ValueError:
        return found
    return [one for one in found if one.name != 'pen' or
            np.linalg.norm(np.argwhere(np.asarray(one.mask, bool))[:, ::-1].mean(axis=0)-middle) > 1.3*radius]


def check_fingers(points, pose, floor):
    """벌린 두 손가락이 내려올 자리에 다른 물건이 있으면 ValueError. points는 깊이로 잰 베이스 기준 점이다."""
    close = ev.matrix(pose)[:2, 0]
    close = close/np.linalg.norm(close)
    flat = points[np.isfinite(points).all(axis=-1)]
    off = flat[:, :2]-np.asarray(pose)[:2]
    along, across = np.abs(off@close), np.abs(off@[-close[1], close[0]])
    near, far, side = FINGERS_MM
    spot = (along > near) & (along < far) & (across < side)
    high = flat[spot, 2]-floor
    if (high > 8).sum() > 10:
        raise ValueError(f'손가락이 내려올 자리에 높이 {np.percentile(high, 98):.0f} mm인 물건이 있음. 물건을 옆이 빈 곳으로 옮겨 주세요')


def check_ref(kind, taught, now):
    """저장한 잡는 자세의 두 손가락 가운데에, 닫히는 방향과 직각으로 물건이 놓여 있는지 본다."""
    t = np.radians(now['yaw'])
    along = np.array([np.cos(t), np.sin(t)])
    off = np.subtract(taught[:2], now['xy'])
    far, side = float(off@along), float(off@[-along[1], along[0]])
    close = ev.matrix(taught)[:2, 0]
    tilt = float(np.degrees(np.arcsin(min(abs(close@along), 1))))
    print(f'저장한 잡는 곳은 {kind["label"]} 가운데에서 긴 쪽으로 {far:+.1f}, 옆으로 {side:+.1f} mm, 방향 차이 {tilt:.1f}도')
    if abs(far) > .45*kind['size'][0] or abs(side) > 15 or tilt > 12:
        raise ValueError(f'{kind["label"]}이(가) 저장한 자리에 있지 않은 것 같음. 기준을 저장하지 않음')


def shifted(taught, kind, ref, now):
    """기준에서 물건이 옮겨지고 돌아간 만큼 저장한 잡는 자세를 옮긴다. 높이와 기울기는 저장한 값이다. 반환: (TCP 자세, 회전 도)."""
    gap = np.linalg.norm(np.subtract(now['xy'], ref['xy']))
    if gap > kind['shift']:
        raise ValueError(f'{kind["label"]}이(가) 기준에서 {gap:.0f} mm 떨어져 있음. {kind["shift"]:.0f} mm 안에 두세요')
    if abs(now['floor']-ref['floor']) > kind['floor']:
        raise ValueError(f'바닥 높이가 기준과 {now["floor"]-ref["floor"]:+.1f} mm 다름. 다른 것 위에 놓여 있는지 보세요')
    x, y, turn = ev.follow(taught, ref, now)  # 펜도 앞뒤를 가리지 않고 덜 도는 쪽으로 집는다.
    with ev.log_only():
        print(f'잡는 자리: 저장한 곳에서 X {x-taught[0]:+.1f}, Y {y-taught[1]:+.1f} mm, 회전 {turn:+.0f}도', flush=True)
    return np.r_[x, y, taught[2], (taught[3]+turn+180) % 360-180, taught[4:]], turn


def raised(pose, up):
    return np.asarray(pose, float)+[0, 0, up, 0, 0, 0]


def saved(pose):
    return dict(tcp_base_mm_deg=[float(v) for v in pose], joints_deg=None)


class Board(board_erase.Eraser):
    """놓쳤는지를 폭으로만 보는 지우개 동작. 조이는 중이면 끝날 때까지 기다린다. 지우는 동작은 board_erase와 같다."""

    def start(self):
        """지우기 시작하는 모서리 위(이동 높이)의 TCP 자세"""
        return self.pose([*self.corners[0, :2], self.travel()])

    def over(self, xyz):
        """이미 그 자리에 있으면 움직이지 않는다."""
        if np.linalg.norm(self.arm.pose()[:3]-[xyz[0], xyz[1], self.travel()]) > .5:
            super().over(xyz)

    def check_held(self):
        pen_pick.check_hand(self.hand, self.held, BOARD_HELD_MM)
        _, _, width = self.hand.read()
        if abs(width-self.held[1]) > 3:
            raise RuntimeError(f'지우개를 놓친 것 같음: 폭 {self.held[1]} -> {width} mm')


def board_plan(arm, home, poses, job, kind, ref, now, points, view=None):
    """찾은 지우개를 집어 보드의 시작점 위까지 가는 구간을 검사하고 (위치와 관절, 순서)를 반환한다.

    지우개는 180도 돌려 집어도 같다. 그 뒤의 지우기는 board_erase의 plan이 검사한다.
    """
    from dsr_msgs2 import srv
    from assistant_robot.pen_path import require
    from assistant_robot.pen_real import reach
    arm, taught = NearWrist(arm), job.grasp

    def fk(q):
        return np.array(arm.call('motion/fkin', srv.Fkin, pos=[float(v) for v in q], ref=0).conv_posx)
    first, turn = shifted(taught, kind, ref, now)
    holder, up, reasons = poses['pen_grasp']['tcp_base_mm_deg'], board_erase.LIFT_MM, []
    for angle in (turn, turn-180 if turn > 0 else turn+180):
        x, y, _ = ev.follow(taught, ref, now, angle)
        pose = first.copy()
        pose[:2], pose[3] = (x, y), (taught[3]+angle+180) % 360-180
        try:
            check_fingers(points, pose, now['floor'])
            above = saved(raised(pose, up))
            wrist = reach(arm, home, raised(pose, up))[5]
            changed = dict(new_grasp=saved(pose), new_above=above, new_board=saved(job.start()),
                           new_half=turned(above, (wrist-home['home_joints_deg'][5])/2))
        except ValueError as error:
            reasons.append(str(error))
            continue
        for names, steps in ((('above', 'grasp', 'board'), BOARD_STEPS), (('above', 'grasp', 'board', 'half'), BOARD_TURN_STEPS)):
            try:
                with ev.log_only():
                    route, steps = ev.plan_from(arm, home, changed, names, steps, 'new_', view, holder=holder)
                near = min(moved_grasp.gap([('J', route[a], route[b]) for action, a, b, _, _ in steps
                                            if action == 'J' and a != 'view'], holder, fk))
                old = moved_grasp.gap([('J', route['home'], (job.above, job.above_joints))], holder, fk)[0]
                require(near >= min(moved_grasp.HOLDER_GAP_MM, old-5), f'연필꽂이와 가까움: {near:.0f} mm (저장한 경로 {old:.0f} mm)')
                # 지운 뒤 저장한 자리로는 MoveL로 간다. 손목이 반대로 감겨 있으면 도착한 관절이 달라져 멈춘다.
                require(abs(route['board'][1]-job.above_joints).max() < 120, '보드 위에서 손목이 다른 쪽으로 감김')
            except ValueError as error:
                reasons.append(str(error))
                continue
            with ev.log_only():
                print(f'집는 자리: X {x:.1f}, Y {y:.1f} mm, 회전 {angle:+.0f}도, 손목 {"나눠 돌림" if "half" in names else "한 번에"}')
            return route, steps
    raise ValueError('이 자리의 보드 지우개는 집을 수 없음: '+' / '.join(dict.fromkeys(reasons)))


def wipe_heights(measured):
    """잰 높이(첫 획 시작, 첫 획 끝, 마지막 획 시작, 마지막 획 끝, 가운데)에서 누를 높이를 만든다. 왼쪽은 덜 누른다."""
    return np.asarray(measured, float)-board_erase.DEEPER_MM+[LEFT_SOFTER_MM, 0, LEFT_SOFTER_MM, 0, 0]


def board_cycle(job, points, steps, heights, seen=None):
    """찾은 자리에서 집어 보드 위로 바로 간 다음 board_erase의 cycle(지우고 제자리에 놓기)을 이어 한다."""
    carry_pen(job.arm, job.hand, job.cfg, points, steps, seen, least=BOARD_HELD_MM, label='보드 지우개')
    _, grip, width = job.hand.read()
    job.held = grip, width
    job.cycle(heights)


def pen_plan(arm, home, poses, kind, ref, now, points, view=None):
    """책상에서 찾은 펜을 집어 연필꽂이에 넣는 모든 구간을 검사하고 (위치와 관절, 순서)를 반환한다.

    펜의 앞뒤는 가리지 않으므로 바로 집기와 180도 돌려 집기를 모두 해 보고, 손목이 많이 돌면 두 번에 나눠 돌린다.
    """
    from dsr_msgs2 import srv
    from assistant_robot.pen_path import require
    from assistant_robot.pen_real import reach
    arm = NearWrist(arm)
    (x0, x1), (y0, y1) = DESK_MM
    require(x0 <= now['xy'][0] <= x1 and y0 <= now['xy'][1] <= y1,
            f'펜이 집을 수 있는 곳(X {x0:.0f}~{x1:.0f}, Y {y0:.0f}~{y1:.0f}) 밖에 있음: X {now["xy"][0]:.0f}, Y {now["xy"][1]:.0f}')
    taught = np.array(poses['pen_desk_grasp']['tcp_base_mm_deg'], float)
    rise = poses['pen_desk_lift']['tcp_base_mm_deg'][2]-taught[2]
    first, _ = shifted(taught, kind, ref, now)
    turn = (now['yaw']-ref['yaw']+90) % 180-90
    reasons = []
    for angle in (turn, turn-180 if turn > 0 else turn+180):
        x, y, _ = ev.follow(taught, ref, now, angle)
        pose = first.copy()
        pose[:2], pose[3] = (x, y), (taught[3]+angle+180) % 360-180
        try:
            gap = np.linalg.norm(pose[:2]-CUP['xy'])
            require(gap >= CUP_GAP_MM, f'펜이 연필꽂이와 너무 가까움: {gap:.0f} mm')
            check_fingers(points, pose, now['floor'])
            changed = dict(poses, pen_desk_grasp=saved(pose), pen_desk_lift=saved(raised(pose, rise)))
            wrist = reach(arm, home, raised(pose, rise))[5]
            changed['pen_desk_half'] = turned(changed['pen_desk_lift'], (wrist-home['home_joints_deg'][5])/2)
        except ValueError as error:
            reasons.append(str(error))
            continue
        for names, steps in ((pen_pick.BACK_NAMES, pen_pick.BACK_STEPS), ((*pen_pick.BACK_NAMES, 'desk_half'), TURN_BACK_STEPS)):
            try:
                with ev.log_only():
                    route, steps = ev.plan_from(arm, home, changed, names, steps, view=view, holder=poses['pen_grasp']['tcp_base_mm_deg'])
                for action, a, b, _, _ in steps:
                    if action == 'J' and 'desk_lift' in (a, b):
                        low = min(arm.call('motion/fkin', srv.Fkin, pos=[float(v) for v in q], ref=0).conv_posx[2]
                                  for q in np.linspace(route[a][1], route[b][1], 11))
                        require(low >= 170, f'{a} -> {b} 이동이 너무 낮음: {low:.0f} mm')
            except ValueError as error:
                reasons.append(str(error))
                continue
            with ev.log_only():
                print(f'집는 자리: X {x:.1f}, Y {y:.1f} mm, 회전 {angle:+.0f}도, 손목 {"나눠 돌림" if "desk_half" in names else "한 번에"}')
            return route, steps
    raise ValueError('이 자리의 펜은 집을 수 없음: '+' / '.join(dict.fromkeys(reasons)))


def hover(arm, points, above, over, half=None):
    """half가 있으면 그 자리를 거쳐 손목을 나눠 돌린다. HOME에서 above로 가 over까지 내려갔다가 온 길로 HOME에 돌아온다. 집지 않는다."""
    ask('찾은 물건 위로 갑니다. 가는 길에 물건과 사람이 없어야 합니다')
    arm.ready(arm.cfg['tcp'])
    if half:
        arm.joint(points[half][1], points[half][0])
    arm.joint(points[above][1], points[above][0])
    arm.cfg['line_speed_mm_s'] = 50.
    low = np.linalg.norm(over[:3]-points[above][0][:3]) > 1
    if low:
        ask(f'물건 위 {over[2]-points["grasp"][0][2]:.0f} mm까지 내려갑니다. 집지 않습니다')
        arm.line(over, False)
    print('두 손가락의 가운데가 물건 위에 있고, 방향이 맞는지 보세요', flush=True)
    time.sleep(3)
    ask('HOME으로 돌아갑니다')
    if low:
        arm.line(points[above][0], False)
    arm.check_joints(points[above][1])
    if half:
        arm.joint(points[half][1], points[half][0])
    arm.joint(points['home'][1], points['home'][0])
    print('HOME 도착')


def main():
    parser = argparse.ArgumentParser(formatter_class=argparse.RawDescriptionHelpFormatter, description=__doc__)
    parser.add_argument('thing', choices=tuple(KINDS))
    parser.add_argument('stage', choices=('ref', 'hover', 'cycle'))
    pen_pick.common.add_auto(parser)
    parser.add_argument('--camera', default=CAMERA)
    args = parser.parse_args()
    kind, board = KINDS[args.thing], args.thing == 'board'
    if not ev.env_ready():
        parser.error('이 터미널에 로봇 설정이 없음. 먼저 이 줄을 실행하세요: cd ~/cobot2_ws && source scripts/pen_env.bash')
    cup = args.thing == 'pen'
    if args.stage != 'ref' and not kind['ref'].exists():
        parser.error(f'기준이 없음. {kind["label"]}을(를) 저장한 자리에 두고 먼저 ref')
    if board and args.stage == 'cycle' and not board_erase.HEIGHTS.exists():
        parser.error('보드에 닿는 높이를 아직 안 쟀음. 먼저 board_erase.py measure')
    try:
        from assistant_grasp.segment import MODEL, Segmenter
        finder = Segmenter().find if MODEL.exists() else parser.error(f'모델 파일이 없음: {MODEL}')
    except ModuleNotFoundError as error:
        parser.error(f'{error.name}이 없음. python3 대신 .venv/bin/python으로 실행하세요')
    pen_pick.common.AUTO = args.auto
    if (ROOT/'log').is_dir():
        sys.stdout = board_erase.Tee(sys.stdout, ROOT/'log/desk_vision.log')
    print('실행: desk_vision '+' '.join(sys.argv[1:]))
    import rclpy
    from rclpy.signals import SignalHandlerOptions
    from dsr_msgs2 import srv
    from assistant_robot.pen_path import require
    from assistant_robot.pen_real import RG2, Arm
    close, force = (board_erase.CLOSE_MM, board_erase.FORCE_N) if board else (pen_pick.CLOSE_MM, pen_pick.FORCE_N)
    cfg = dict(yaml.safe_load((CONFIG/'pen_real.yaml').read_text()), open_mm=96., close_mm=close, force_n=force,
               held_mm=None, **ev.FAST)
    home = yaml.safe_load((CONFIG/'m0609_home.yaml').read_text())
    poses = yaml.safe_load((CONFIG/'taught_poses.yaml').read_text())
    taught = np.array(poses[kind['grasp']]['tcp_base_mm_deg'], float)
    if not cup:
        kind = dict(kind, area=(*taught[:2], kind['shift']+20))
    with (ROOT/'build/pen_real.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        rclpy.init(args=[], signal_handler_options=SignalHandlerOptions.NO)
        node, hand = rclpy.create_node('desk_vision'), None
        try:
            require(poses[kind['grasp']]['tcp_name'] == cfg['tcp'], '저장한 자세의 TCP가 다름')
            arm, camera = Arm(node, cfg), ev.camera_in_tcp(cfg['tcp'])
            arm.ready(cfg['tcp'])
            require(arm.call('system/get_robot_mode', srv.GetRobotMode).robot_mode == 1, '자동 모드가 아님')
            ev.at_home(arm, home)
            if board and args.stage != 'ref':
                arm.joints = lambda: arm.call('aux_control/get_current_posj', srv.GetCurrentPosj).pos
                job = Board(arm, None, cfg, home, poses)
                heights = job.expected()
                if args.stage == 'cycle':
                    heights = np.array(yaml.safe_load(board_erase.HEIGHTS.read_text())['heights_mm'], float)
                    board_erase.check_heights(heights, job.expected())
                    heights = wipe_heights(heights)
                job.plan(heights)
            hand = RG2(node, cfg)
            _, _, width = hand.read()
            require(width > 90, f'집게가 {width} mm로 닫혀 있음. 잡은 것을 받치고 gripper.py open으로 먼저 여세요')
            eye = ev.Eye(node, args.camera, 0 if cup else ev.FRAMES)
            look = looker(kind)
            making = args.stage == 'ref'
            if not making:                    # 보러 가기 전에 확인한다.
                ref = yaml.safe_load(kind['ref'].read_text())
                require(np.allclose(ref['grasp'], taught, atol=.01), f'기준을 만든 뒤 {kind["grasp"]}가 바뀜. ref를 다시 하세요')
            # 연필꽂이의 펜은 두 번 잰 차이가 2~6 mm라 언제나 두 번 잰다.
            found = ev.find_eraser(arm, home, eye, finder, camera, [*(CUP['xy'] if cup else taught[:2]), kind['spot_z']], kind, look,
                                   stay=not making, once_mm=0. if cup or making else ev.ONCE_MM)
            now, here = (found, None) if making else found
            if making:
                if cup:
                    check_cup_ref(taught, now)
                else:
                    check_ref(kind, taught, now)
                kind['ref'].write_text(f'# {kind["label"]}을(를) 저장한 자리({kind["grasp"]})에 두고 카메라로 잰 기준. scripts/desk_vision.py {args.thing} ref로 만든다.\n'
                                       '# 카메라를 다시 달거나 camera_tcp.yaml 또는 저장한 자리를 바꾸면 다시 잰다. 길이 mm, 각도 도.\n'
                                       + yaml.safe_dump(dict(now, grasp=taught.tolist(), measured=time.strftime('%Y-%m-%d %H:%M:%S')),
                                                        sort_keys=False, default_flow_style=None))
                print('저장됨:', kind['ref'])
                return
            if cup:
                points, steps = ev.from_here(arm, home, here, lambda view: cup_plan(arm, home, poses, ref, now, view))
                if args.stage == 'hover':
                    hover(arm, points, 'lift', points['lift'][0])
                else:
                    carry_pen(arm, hand, cfg, points, steps, watch=cup_watch(arm, eye, finder))
                return
            if board:
                points, steps = ev.from_here(
                    arm, home, here, lambda view: board_plan(arm, home, poses, job, kind, ref, now, look.points, view))
                if args.stage == 'hover':
                    hover(arm, points, 'above', points['above'][0], 'half' if 'half' in points else None)
                    return
                job.hand = hand
                board_cycle(job, points, steps, heights, ev.hold_checker(arm, eye, finder, camera, now, kind))
                return
            points, steps = ev.from_here(arm, home, here, lambda view: pen_plan(arm, home, poses, kind, ref, now, look.points, view))
            if args.stage == 'hover':
                points = dict(points, lift=points['desk_lift'], grasp=points['desk_grasp'])
                hover(arm, points, 'lift', raised(points['grasp'][0], ev.HOVER_MM), 'desk_half' if 'desk_half' in points else None)
                return
            on_desk = lambda image: outside_cup(image, finder(image))  # 연필꽂이의 다른 펜은 세지 않는다.
            carry_pen(arm, hand, cfg, points, steps, watch=ev.rise_watch(arm, eye, on_desk, camera, now, kind))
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


if __name__ == '__main__':
    main()
