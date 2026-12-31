#!/usr/bin/env python3
"""[실험] 모드 1의 모든 동작을 책상 전체 자세에서 시작하고, 이동할 때마다 막힌 길을 피해 간다.

사용법: .venv/bin/python scripts/route_run.py look            책상 전체 자세로 가서 한 장 찍고 찾은 것만 보여 준다
        .venv/bin/python scripts/route_run.py eraser          지우개 갖다주기
        .venv/bin/python scripts/route_run.py eraser_return   지우개 제자리에 돌려놓기
        .venv/bin/python scripts/route_run.py pen             펜 갖다주기
        .venv/bin/python scripts/route_run.py pen_return      펜 연필꽂이에 돌려놓기
        .venv/bin/python scripts/route_run.py book            책 꺼내 갖다주기
        .venv/bin/python scripts/route_run.py board           보드 지우개로 판 지우기
        .venv/bin/python scripts/route_run.py scan            책 훑으며 찍기 (--page left, right, both). 책은 전체 사진에서 찾는다
        .venv/bin/python scripts/route_run.py write '2x=10'   판서
        .venv/bin/python scripts/route_run.py resume          지우개를 쥔 채 멈췄을 때 바로 아래에 내려놓고 책상 전체 자세로
        .venv/bin/python scripts/route_run.py home          책상 전체 자세에서 HOME으로
        --hover  집거나 찍지 않고 그 위까지만 (write는 없음)
        --slow   관절 이동을 20도/s까지만 한다. 안 붙이면 원래 속도로 간다
        --ask    움직이기 전마다 Enter를 기다린다. 안 붙이면 기다리지 않고 이어서 움직인다
        --go-home  끝나면 HOME까지 간다. 로봇 서버(웹, 음성)가 붙인다. 페이지 찍기와 모드 2는 HOME에서만 시작하기 때문이다

집기, 놓기, 쓰기, 지우기, 훑기는 원래 프로그램(eraser_vision, desk_vision, book_vision, page_scan, pen_real)이 그대로 한다.
이 파일은 그 아래에서 이동 명령만 바꾼다(SafeArm).
  - 로봇이 책상 전체 자세에 있으면 원래 프로그램에는 HOME에 있다고 알리고, HOME으로 가라는 명령은 책상 전체 자세로 간다.
  - 관절 이동(MoveJ)은 막힌 것이 없으면 그대로, 막혔으면 피해 가는 길로 간다.
  - 곧은 이동(MoveL)은 바꾸지 않는다. 새로 찾은 물건에 닿을 것 같으면 가지 않고 멈춘다.
원래 프로그램은 고치지 않으므로 전과 같이 따로 쓸 수 있다. 사진을 찍은 뒤에 들어온 손이나 투명한 물건은 피하지 못한다.
"""
import argparse
import fcntl
import importlib
import os
import sys
import time

import numpy as np
import yaml

import eraser_route as er
import eraser_vision as ev
import moved_grasp
import pen_pick
from board_erase import Tee
from capture_photos import CAMERA

ROOT, CONFIG = ev.ROOT, ev.CONFIG
SLOW_JOINT = (20., 30.)      # --slow일 때 관절 속도와 가속도의 한도
AWAY_MM, LINE_AWAY_MM = 10., 5.   # 새 물건과 두는 거리: 관절 이동, 곧은 이동. 새 물건의 상자는 실제보다 이미 조금 크다.
HIGH_ENOUGH_MM = 180. # 이보다 높은 곳에서 옆으로 옮기는 곧은 길은 피해 가는 길로 바꿔도 된다.
BOARD = dict(x=(330., 730.), y=(-90., 290.))   # 판서 보드와 그 둘레. 여기 새 물건이 있으면 쓰거나 지우지 않는다.
OTHER_MM = 260.       # 놓을 곳이 막혔을 때 이 안에서 빈 자리를 찾는다.
OTHER_X, OTHER_Y = (180., 700.), ((-285., 285.), (-590., -375.))   # 나무 책상과 학생 책상에서 가장자리와 이음매를 뺀 곳
# 놓는 곳이 막혔을 때 함께 옮길 자세들. 앞의 둘이 (놓는 곳 위, 놓는 곳)이다. 펜 정리는 연필꽂이에만 넣으므로 없다.
SHIFTED = dict(eraser=('eraser_carry', 'eraser_place'), eraser_return=('eraser_lift', 'eraser_grasp'),
               pen=('pen_carry', 'pen_place', 'pen_carry_half'))
# 놓을 때 비어 있어야 하는 크기의 절반과, 놓는 자세(TCP)에서 놓인 물건 가운데까지(mm). 펜은 Y 방향으로 길게 놓인다.
PLACES = dict(eraser=(er.PLACE_HALF_MM, (0., 0.)), eraser_return=(er.PLACE_HALF_MM, (0., 0.)), pen=((22., 75.), (.6, -15.5)))
CLOSER_MM = 80.        # 대신 놓을 곳은 지금 지우개 자리보다 이만큼은 놓을 곳에 가까워야 한다.
DONE_MM = 40.         # 놓을 곳에서 이 안에 있으면 이미 갖다 놓은 것이다.
LOWER_DESK_MM = 10.
NEAR_ENOUGH = 1.3     # 돌아가는 길이 곧장 가는 것의 이 배보다 덜 돌면 더 짧은 길을 찾지 않는다.
TURN_DEG = 190.       # 장애물 때문에 집게를 반대로 돌려 집을 때 빈손으로 도는 한도(도)
VIEW_TURNS = (0., 45., -45., 90., -90., 135., -135., 180.)
FLAT = ('desk', 'mat', 'board', 'student_desk', 'desk_book')   # 물건이 놓이는 바닥. 높이는 원래 프로그램이 확인한다.
NEAR_BASE_DEG = .5
# 원래 있는 물건이 조금 옮겨지거나 기울어도 새 물건으로 세지 않는 자리 (가운데, 크기). 여기로 가는 동작은 저장한 방식이 맡는다.
ZONES = dict(cup=dict(center=[319, -88, 65], size=[110, 110, 130]),   # 이보다 높이 솟은 것은 새 물건으로 본다.
             shelf=dict(center=[820, -150, 170], size=[290, 300, 340]),
             jig=dict(center=[450, 305, 130], size=[170, 130, 260]))
# 연필꽂이에 붙은 낮은 물건은 꽂이와 구분하지 못한다. 대신 놓을 자리는 이 둘레를 물건으로 보고 피한다.
CUP_AROUND = dict(center=ZONES['cup']['center'], size=[v+2*er.KNOWN_MM for v in ZONES['cup']['size']])
SHELF_BOOK = dict(center=[801, -128, 151.5], size=[224, 20, 300])


def slab(x, y, z):
    """손 기준 상자(각각 (작은 쪽, 큰 쪽) mm)의 겉면 점들. 손의 z는 손끝이 나아가는 방향, x는 손가락이 닫히는 방향이다."""
    from assistant_grasp.route import box_points
    low, high = np.array([x, y, z], float).T
    away = np.eye(4)
    away[:3, 3] = -(low+high)/2
    return box_points(away, high-low)


# 물건을 쥐었을 때 손끝 둘레에서 차지하는 자리(어림값). 저장한 잡는 높이와 물건 크기로 구했다.
HELD = dict(eraser=((-14, 14), (-38, 38), (-16, 7)), eraser_return=((-14, 14), (-38, 38), (-16, 7)),
            board=((-25, 25), (-61, 61), (-23, 6)), pen=((-8, 8), (-8, 8), (-35, 101)),
            pen_return=((-8, 8), (-75, 75), (-9, 6)), write=((-9, 9), (-9, 9), (-20, 126)))


def held_shape(task, poses):
    """이 동작에서 쥐는 물건의 겉면 점들. 책은 저장한 잡는 자세와 책꽂이의 책 위치로 구한다."""
    if task in HELD:
        return slab(*HELD[task])
    if task == 'book':
        from assistant_grasp.reach import hand_of
        from assistant_grasp.route import box_points
        book = np.eye(4)
        book[:3, 3] = SHELF_BOOK['center']
        hand = hand_of(np.radians(poses['book_grasp_rough']['joints_deg'])[None])[0]
        return box_points(np.linalg.inv(book)@hand, [220, 12, 300], 40)
    return None


class Around:
    """길을 찾을 때 쓰는 주변. 책상 전체 사진에서 한 번 만들고, 집게와 쥔 물건이 바뀌면 고친다."""

    def __init__(self, seen, task, poses, base, home, fast):
        """base와 home은 (TCP, 관절 도)다."""
        self.fixed = {**er.fixed_boxes(), 'shelf_book': SHELF_BOOK}
        self.new, self.hidden = seen['new'], seen['hidden']
        self.task, self.base, self.home, self.fast = task, base, home, fast
        self.far = False            # 저장한 자리에서 먼 곳에 있는 물건을 집으러 가는지. 그러면 원래 있는 물건도 다시 본다.
        self.shifts = []            # 저장한 놓는 곳이 막혔을 때 대신 놓을 곳들. 저장한 곳에서 옮길 (X, Y) mm
        self.turned = False         # 집게를 반대로 돌려 집는지. 처음 가는 길이므로 원래 있는 물건도 다시 본다.
        self.above = None           # 빈손으로 곧게 내려온 직후면 내려오기 전의 TCP. 막혔을 때 그 길로 다시 올라간다.
        self.blocked = False         # 새 물건에 막혀 스스로 멈췄는지. 작업자가 멈춘 것과 구분한다.
        self.ways = []               # 찾아 둔 돌아가는 길 [(조건, 출발, 도착, 가운데 자리들)]. 관절 도
        self.shape, self.width, self.held = held_shape(task, poses), ev.OPEN_MM, None

    @property
    def every(self):
        """저장하지 않은 자리로 가므로 원래 있는 물건까지 모두 봐야 하는지."""
        return self.far or self.turned or bool(self.shifts)

    def grip(self, closed, width):
        """집게를 여닫을 때 부른다."""
        self.width, self.held, self.above = float(np.clip(width, 0, 100)), self.shape if closed else None, None
        if closed and self.task == 'book':     # 들고 있는 책은 더 이상 책꽂이에 없다.
            self.fixed.pop('shelf_book', None)


def gaps(boxes, joints, width, held=None):
    """자세마다, 상자마다 팔과 집게와 쥔 물건이 떨어진 거리 (N, 상자 수)."""
    from assistant_grasp.reach import Scene, body_balls, hand_of
    scene, joints = Scene(boxes), np.atleast_2d(joints)
    balls, size, _ = body_balls(joints, width)
    result = scene.gap(balls, size).min(axis=1)
    if held is not None:
        hand = hand_of(joints)
        points = np.einsum('nij,mj->nmi', hand[:, :3, :3], held)+hand[:, None, :3, 3]
        result = np.minimum(result, scene.gap(points, np.zeros(len(held))).min(axis=1))
    return result


def find_way(around, start, end, changed):
    """start에서 end까지(관절 도) 지나갈 자리들을 반환한다. 갈 수 없으면 ValueError. 로봇을 움직이지 않는다.

    changed가 False면 원래 프로그램에서 실제로 다니던 길이므로 새 물건만 본다. True면 처음 가는 길이라 모두 본다.
    원래 있는 물건에는 출발이나 도착 자리에서 다가가는 만큼까지만 다가간다. 저장한 자리가 물건 바로 옆일 수 있기 때문이다.
    """
    from assistant_grasp.reach import Scene
    from assistant_grasp.route import Route
    new, start, end = around.new, np.asarray(start, float), np.asarray(end, float)
    known = {**around.fixed, **around.hidden} if changed or new else {}
    boxes = {**known, **new}
    if not boxes:
        return [start, end]
    first, last = gaps(boxes, np.radians([start, end]), around.width, around.held)
    limit = np.full(len(boxes), AWAY_MM)
    limit[:len(known)] = np.minimum(AWAY_MM, np.minimum(first, last)[:len(known)]-3)
    if (last[len(known):] < AWAY_MM).any():
        raise ValueError(f'가야 할 자리가 {list(boxes)[len(known)+int(last[len(known):].argmin())]}에 막힘. 치워 주세요')
    limit[len(known):] = np.minimum(AWAY_MM, np.maximum(first[len(known):], 0)-1)   # 이미 가까이 있으면 멀어지기만 한다.
    body = min(er.BODY_MM, float(er.self_gap(np.radians([start, end]), around.width).min())-1)

    class Way(Route):
        only_new = False

        def clear(self, joints):
            inside = (np.abs(joints) <= er_limit()).all(axis=1)
            near = gaps(boxes, joints, around.width, around.held) >= limit
            return inside & (near[:, len(known):] if self.only_new else near).all(axis=1) & (er.self_gap(joints, around.width) >= body)
    ways, direct = [], abs(end-start).max()
    if not changed:                            # 다니던 길이 새 물건에 안 막혔으면 그대로 간다.
        same = Way(Scene(boxes), around.width)
        same.only_new = True
        if same.straight(np.radians(start), np.radians(end)):
            return [start, end]
    # 집기 전에 미리 찾아 둔 길이 있으면 지금 자리와 지금 집게 폭으로 다시 검사만 하고 쓴다. 새로 찾으면 그동안 로봇이 몇 초씩 서 있다.
    kind = changed, around.held is not None, tuple(boxes)
    for other, a, b, middle in around.ways:
        if other == kind and max(abs(a-start).max(), abs(b-end).max()) < 1:
            path, way = [start, *middle, end], Way(Scene(boxes), around.width)
            if all(way.straight(*np.radians(two)) for two in zip(path, path[1:])):
                return path

    def turned(path, joints=6):
        return abs(np.diff(path, axis=0)).sum(axis=0)[:joints].max()
    for seed in range(er.TRIES):
        try:
            ways.append(np.degrees(Way(Scene(boxes), around.width, seed=seed).plan(np.radians(start), np.radians(end), 600)))
        except ValueError:
            continue
        if len(ways[-1]) == 2 or turned(ways[-1]) < NEAR_ENOUGH*direct:      # 곧장 가는 것과 비슷하면 더 찾지 않는다.
            break
    if not ways:
        raise ValueError('피해 가는 길을 찾지 못함. 길을 막은 물건을 치워 주세요')

    path = min(ways, key=turned)
    most = max(er.TURN_EMPTY if around.held is None else er.TURN_HELD, 1.6*direct)
    if len(path) > 2 and turned(path, 5) > most:          # 손목(J6)은 많이 돌아도 된다.
        raise ValueError(f'돌아가는 길에서 관절이 {turned(path, 5):.0f}도나 돎(한도 {most:.0f}도). 길을 막은 물건을 치워 주세요')
    if len(path) > 2:
        around.ways.append((kind, start, end, path[1:-1]))
    return [start, *path[1:-1], end]


def er_limit():
    from assistant_grasp.reach import ANGLE, SPARE
    return ANGLE-SPARE/2


def hand_pose_of(joints):
    """관절(도)에서 TCP의 위치 (X, Y, Z)를 구한다."""
    from assistant_grasp.reach import hand_of
    hand = hand_of(np.radians(joints)[None])[0]
    return hand[:3, 3]-28*hand[:3, 2]


def hand_pose(tcp):
    """TCP 자세(mm, ZYZ 도)를 길 찾기가 쓰는 손 자세(닫은 손끝, 4x4)로 바꾼다."""
    result = ev.matrix(np.asarray(tcp, float))
    result[:3, 3] += 28*result[:3, 2]
    return result


class Blocked(ValueError):
    """곧게 가는 길이 새 물건에 막힘. end는 가려던 자리의 관절(도)이다."""

    def __init__(self, text, end):
        super().__init__(text)
        self.end = end


def line_path(start, targets):
    """start(관절 도)에서 targets(TCP들)를 차례로 곧게 갈 때의 관절들(라디안)을 구한다. 팔이 닿지 않으면 ValueError."""
    from scipy.spatial.transform import Rotation, Slerp
    from assistant_grasp.choose import follow
    from assistant_grasp.reach import hand_of
    now, path = np.radians(start), []
    here = hand_of(now[None])[0]
    for target in targets:
        goal = hand_pose(target)
        turn = Slerp([0, 1], Rotation.from_matrix([here[:3, :3], goal[:3, :3]]))
        for t in np.linspace(0, 1, 2+int(np.linalg.norm(goal[:3, 3]-here[:3, 3])/20))[1:]:
            pose = np.eye(4)
            pose[:3, :3], pose[:3, 3] = turn(t).as_matrix(), here[:3, 3]*(1-t)+goal[:3, 3]*t
            now = follow(pose[None], now[None])[0]
            if not np.isfinite(now).all():
                raise ValueError('곧게 가는 길에서 팔이 닿지 않음')
            path.append(now)
        here = goal
    return np.array(path)


def check_line(around, start, targets):
    """곧게 가는 길이 물건에 닿으면 Blocked. 마지막 자리의 관절(도)을 반환한다.

    새 물건은 언제나 본다. 원래 있는 물건은 저장한 자리에서 먼 곳(around.every)에서 집거나 놓을 때만 본다. 책상처럼 바닥이 되는 것은 뺀다.
    """
    path = line_path(start, targets)
    end = np.degrees(path[-1])
    skip = (*FLAT, 'cup') if around.task == 'pen' else FLAT      # 펜은 연필꽂이 안에서 꺼낸다. 놓을 곳이 꽂이에서 먼지는 other_places가 본다.
    boxes = {**around.new, **({k: v for k, v in around.fixed.items() if k not in skip} if around.every else {})}
    if boxes:
        near = gaps(boxes, path, around.width, around.held)
        ends = np.minimum(np.maximum(gaps(boxes, np.radians(start), around.width, around.held)[0], 0)-1, LINE_AWAY_MM)
        bad = near < ends
        if bad.any():
            raise Blocked(f'곧게 가는 길이 {list(boxes)[int(np.argwhere(bad)[0][1])]}에 막힘. 치워 주세요', end)
    return end


def sideways(around, start, targets):
    """곧은 길 대신 피해 가도 되는지. 펜과 지우개를 높은 곳에서 옆으로 옮길 때만 된다. 쓰거나 지우거나 집을 때는 안 된다."""
    here = hand_pose_of(start)
    return (around.task in ('eraser', 'eraser_return', 'pen', 'pen_return') and len(targets) == 1 and min(here[2], targets[0][2]) > HIGH_ENOUGH_MM
            and np.linalg.norm(np.array(targets[0][:2])-here[:2]) > 60)


def rehearse(around, points, steps):
    """집기 전에 (자리들, 순서)의 모든 이동을 계산으로 가 본다. 막히면 ValueError. 쥔 물건은 닫은 뒤부터 넣는다."""
    kept = around.width, around.held, around.above, dict(around.fixed)

    def at(name):
        return around.base[1] if name == 'home' else points[name][1]
    try:
        for action, a, b, _, _ in steps:
            if action in ('open', 'close'):
                around.grip(action == 'close', 25. if action == 'close' else ev.OPEN_MM)
                if around.task in ('eraser', 'eraser_return') and a not in ('home', 'view'):
                    ev.check_fingers(points[a][0])         # 집는 곳과 놓는 곳에서 손가락이 화이트보드에 닿지 않는지
                near = {**around.new, **({k: v for k, v in around.fixed.items() if k not in FLAT} if around.shifts else {})}
                if action == 'open' and near and a not in ('home', 'view') and (gaps(near, np.radians(at(a)), ev.OPEN_MM) < LINE_AWAY_MM).any():
                    raise ValueError('놓을 곳에서 집게를 벌리면 다른 물건에 닿음')
            elif action == 'J' or around.every and sideways(around, at(a), [points[b][0]]):
                find_way(around, at(a), at(b), around.every or 'home' in (a, b))
            else:
                try:
                    check_line(around, at(a), [points[b][0]])
                except Blocked:
                    if not sideways(around, at(a), [points[b][0]]):
                        raise
                    find_way(around, at(a), at(b), False)
    finally:
        around.width, around.held, around.above, around.fixed = kept


def safe_arm(Base, around):
    """원래 Arm을 물려받아 이동만 바꾼 클래스를 만든다."""
    from dsr_msgs2 import srv

    class SafeArm(Base):
        raw = False          # True면 로봇의 실제 자세를 그대로 알린다.
        next_q = None        # 멈추지 않고 이어 가는 중이면 가고 있는 자리의 관절(도)
        maybe_base = True    # 책상 전체 자세에 있을 수 있는지. 아니면 매번 확인하지 않는다.

        def call(self, name, kind, /, **args):
            result = super().call(name, kind, **args)
            if self.raw or not self.maybe_base:
                return result
            if name == 'aux_control/get_current_posj':
                if abs(np.array(result.pos, float)-around.base[1]).max() < NEAR_BASE_DEG:
                    result.pos = [float(v) for v in around.home[1]]
            elif name == 'aux_control/get_current_posx':
                now = result.task_pos_info[0].data
                if np.linalg.norm(np.array(now[:3], float)-around.base[0][:3]) < 3:
                    result.task_pos_info[0].data = [*(float(v) for v in around.home[0]), *(float(v) for v in now[6:])]
            return result

        def real_joints(self):
            if self.next_q is not None:
                return self.next_q
            before, self.raw = self.raw, True
            try:
                return np.array(self.call('aux_control/get_current_posj', srv.GetCurrentPosj).pos, float)
            finally:
                self.raw = before

        def at_base(self):
            return self.maybe_base and abs(self.real_joints()-around.base[1]).max() < NEAR_BASE_DEG

        def joint(self, joints, target, radius=0.):
            joints, going_home = np.asarray(joints, float), False
            if abs(joints-around.home[1]).max() < NEAR_BASE_DEG:       # HOME 대신 책상 전체 자세로 간다.
                (target, joints), going_home = around.base, True
                if self.at_base():
                    return
            self.route(joints, target, radius, going_home or self.at_base() or around.every)
            self.maybe_base = going_home

        def route(self, joints, target, radius=0., changed=True):
            """지금 자리에서 joints까지 피해 간다. 돌아가는 자리에서는 멈추고, 바로 갈 수 있으면 원래 명령과 같다."""
            try:
                path = find_way(around, self.real_joints(), joints, changed)
            except ValueError:
                around.blocked = True
                raise
            if len(path) > 2:
                print(f'막힌 곳이 있어 {len(path)-2}곳을 거쳐 피해 갑니다', flush=True)
            kept = {k: self.cfg.get(k) for k in ('joint_speed_deg_s', 'joint_acc_deg_s2')}
            if not around.fast:
                self.cfg.update({k: min(kept[k], most) for k, most in zip(kept, SLOW_JOINT)})
            self.raw = True
            try:
                for q in path[1:-1]:
                    pose = np.array(self.call('motion/fkin', srv.Fkin, pos=[float(v) for v in q], ref=0).conv_posx, float)
                    super().joint(q, pose)
                super().joint(np.asarray(joints, float), np.asarray(target, float), radius)
            finally:
                self.raw = False
                self.cfg.update(kept)
            self.next_q = np.asarray(joints, float) if radius else None

        def exact(self, joints, target):
            """계산으로 구한 관절(도)을 로봇이 직접 계산한 위치에 맞춘다. 실제 팔은 계산 모형과 0.6~0.8 mm 달라 그대로 가면 도착 확인에서 멈춘다."""
            from assistant_grasp.choose import follow
            from assistant_grasp.reach import hand_of
            goal, q = hand_pose(target), np.asarray(joints, float)
            for _ in range(4):
                now = np.array(self.call('motion/fkin', srv.Fkin, pos=[float(v) for v in q], ref=0).conv_posx, float)
                if np.linalg.norm(now[:3]-np.asarray(target)[:3]) < .05:
                    return q
                want = hand_of(np.radians(q)[None])[0]@np.linalg.inv(hand_pose(now))@goal
                q = np.degrees(follow(want[None], np.radians(q)[None])[0])
                if not np.isfinite(q).all() or abs(q-joints).max() > 2:
                    break
            around.blocked = around.held is None
            raise ValueError('가야 할 자리의 관절값을 정확히 구하지 못함')

        def motion(self, name, kind, **kwargs):
            """관절 이동이 아닌 명령은 모두 여기를 지난다. 새 물건에 닿을 길이면 보내지 않는다."""
            if name != 'motion/move_joint':
                if self.at_base():                    # 원래 프로그램은 HOME에서 곧게 가는 줄 안다. 진짜 HOME으로 먼저 간다.
                    self.route(around.home[1], around.home[0])
                self.maybe_base, before = False, None
                radius = kwargs.get('radius', 0.)
                if around.new or radius or around.every:
                    targets = [p.data for p in kwargs['pos']] if name.endswith('spline_task') else [kwargs['pos']]
                    start, self.next_q = self.real_joints(), None
                    before = hand_pose_of(start)
                    if around.every and sideways(around, start, targets):     # 처음 가 보는 옆길은 언제나 모두 살펴서 간다.
                        return self.route(self.exact(np.degrees(line_path(start, targets)[-1]), targets[0]), np.array(targets[0], float), radius)
                    try:
                        end = check_line(around, start, targets)
                    except Blocked as error:
                        if not sideways(around, start, targets):
                            around.blocked = True
                            raise
                        # 높은 곳에서 옆으로 옮기는 길이면 곧게 갈 필요가 없으므로 피해 간다.
                        return self.route(self.exact(error.end, targets[0]), np.array(targets[0], float), changed=False)
                    self.next_q = end if radius else None
                else:
                    self.next_q = None
                if before is not None and len(targets) == 1 and around.held is None:
                    end = np.array(targets[0], float)
                    if before[2]-end[2] > 20 and np.linalg.norm(end[:2]-before[:2]) < 20:
                        around.above = around.above or [*map(float, before), *map(float, end[3:])]
                    else:
                        around.above = None
            else:
                around.above = None
            super().motion(name, kind, **kwargs)
    return SafeArm


def safe_hand(Base, around):
    """원래 RG2를 물려받아, 여닫을 때 길 찾기에 알려 주기만 한다."""
    class SafeHand(Base):
        def command(self, held, **kwargs):
            super().command(held, **kwargs)
            around.grip(bool(held), self.read()[2])
    return SafeHand


# ---- 시작하기 전에 ----

# 동작마다 (책상 전체 사진에서 찾을 물건, 저장한 제자리, 놓을 곳, 물건을 쥐고 갈 길들). J는 피해 가도 되는 길, L은 곧게만 가는 길이다.
JOBS = dict(
    eraser=('eraser', 'eraser_grasp', 'eraser_place', (('J', 'eraser_lift', 'eraser_carry'), ('L', 'eraser_carry', 'eraser_place'))),
    eraser_return=('eraser', 'eraser_place', 'eraser_grasp', (('J', 'eraser_carry', 'eraser_lift'), ('L', 'eraser_lift', 'eraser_grasp'))),
    pen=(None, 'pen_grasp', 'pen_place', (('L', 'pen_lift', 'pen_grasp'), ('J', 'pen_lift', 'pen_carry'), ('L', 'pen_carry', 'pen_place'))),
    pen_return=('pen', 'pen_desk_grasp', None, (('J', 'pen_desk_lift', 'pen_holder_above'), ('L', 'pen_holder_above', 'pen_holder_tilt'))),
    book=(None, 'book_grasp_rough', None, (('L', 'book_lift', 'book_pull'), ('J', 'book_pull', 'book_carry'), ('L', 'book_carry', 'book_place'))),
    board=('board_eraser', 'board_eraser_grasp', None, ()),
    scan=(None, None, None, ()), write=(None, None, None, (('L', 'above', 'p0'),)))


def rough(found, name, lens, camera, near):
    """책상 전체 사진에서 물건의 대략 위치 (X, Y). 여럿이면 near에 가까운 것, 없으면 None. 연필꽂이의 펜은 뺀다."""
    spots = []
    for one in found:
        spot = er.rough_spot(None, lens, camera, lambda _, one=one: [type('One', (), dict(name='eraser', mask=one.mask))], near, 0.) if one.name == name else None
        if spot is not None and not (
                name == 'pen' and np.linalg.norm(spot-ZONES['cup']['center'][:2]) < 110):
            spots.append(spot)
    return min(spots, key=lambda xy: np.linalg.norm(xy-np.asarray(near)[:2])) if spots else None


def open_book(found, points):
    """책상 전체 사진에서 펼친 책의 (가운데 (X, Y), 긴 변의 방향(도), (긴 변, 짧은 변) mm)를 어림한다. 없으면 None.

    책꽂이에 서 있는 책은 높아서 빠진다. 멀리서 비스듬히 본 값이라 대략이고, 정확한 값은 page_scan이 가까이서 다시 잰다.
    """
    from assistant_grasp.locate import smallest_box
    best = None
    for one in found:
        flat = points[np.asarray(one.mask, bool)] if one.name == 'math_book' else np.empty((0, 3))
        flat = flat[np.isfinite(flat).all(axis=1)]
        low = flat[abs(flat[:, 2]-20) < 45]
        if len(low) < 2000 or len(low) < .7*len(flat) or best is not None and len(low) < len(best):
            continue
        best = low
    if best is None:
        return None
    edge = np.quantile(best[:, :2], (.002, .998), axis=0)       # 책 끝에서 튀는 점을 뺀다.
    best = best[((best[:, :2] >= edge[0]) & (best[:, :2] <= edge[1])).all(axis=1)]
    middle, turn, long, short = smallest_box(best[::max(1, len(best)//20000), :2])
    return np.array(middle, float), float((np.degrees(turn)+90) % 180-90), (float(long), float(short))


def on_book(box, book):
    """새 물건으로 센 것이 책의 볼록한 종이인지 본다. 가운데가 책 안에 있고 책 높이만큼 낮은 것이다."""
    c, s = np.cos(np.radians(book[1])), np.sin(np.radians(book[1]))
    away = abs(np.array([[c, s], [-s, c]])@(np.array(box['center'][:2], float)-book[0]))
    return bool((away < np.array(book[2])/2+15).all() and box['center'][2]+box['size'][2]/2 < 75)


def book_ways(around, spot):
    """page_scan에서 바꿔 끼울 것들. 지난번 책 자리 대신 전체 사진에서 본 자리로 가고, 갈 길을 고를 때 새 물건도 보게 한다."""
    import page_scan
    path_between, last_place = page_scan.path_between, page_scan.last_place

    def between(arm, home, kind, start, end):
        """원래 검사에 더해 새 물건에 닿는지 본다. page_scan은 막힌 단이면 카메라를 돌리거나 더 띄운 길을 찾는다."""
        a, b = (around.base[1] if abs(q-around.home[1]).max() < NEAR_BASE_DEG else q for q in (start[1], end[1]))   # HOME 대신 책상 전체 자세다.
        if kind != 'J':
            path = path_between(arm, home, kind, start, end)
            check_line(around, a, [end[0]])
            return path
        based = a is around.base[1] or b is around.base[1]
        way = find_way(around, a, b, around.every or based)
        if len(way) == 2 and not based:
            return path_between(arm, home, kind, start, end)
        # 책상 전체 자세는 손이 로봇 몸통 위에 있어 page_scan의 거리 규칙에 걸린다. 몸통과의 거리는 find_way가 팔 모양으로 이미 봤다.
        from dsr_msgs2 import srv
        return [np.array(arm.call('motion/fkin', srv.Fkin, pos=[float(v) for v in q], ref=0).conv_posx, float)
                for one, two in zip(way, way[1:]) for q in np.linspace(one, two, 21)]
    return [(page_scan, 'path_between', between), (page_scan, 'last_place', lambda: last_place() if spot is None else spot[:2])]


def joints_near(tcp, start):
    """TCP 자세에 닿는 관절(도) 가운데 start(도)에서 덜 도는 것. 닿지 않으면 ValueError."""
    from assistant_grasp.reach import near_turns, solve_all
    start = np.radians(start)
    answers = near_turns(solve_all(hand_pose(tcp)[None])[0], start)
    far = np.where(np.isfinite(answers).all(axis=1), abs(np.nan_to_num(answers)-start).sum(axis=1), np.inf)
    if not np.isfinite(far.min()):
        raise ValueError('팔이 닿지 않는 자리')
    return np.degrees(answers[far.argmin()])


def check_before(around, task, poses, cfg):
    """물건을 집기 전에, 집은 뒤에 갈 길이 새 물건에 안 막혔는지 저장한 자리로 미리 본다. 막혔으면 ValueError.

    물건이 조금 옮겨져 있으면 실제로 갈 길은 조금 다르다. 집은 뒤에 막히는 일을 줄이려는 것이고, 갈 때마다 다시 본다.
    """
    if not around.new:
        return
    if task in ('board', 'write'):
        for name, one in around.new.items():
            low, high = (np.array(one['center'][:2])+sign*np.array(one['size'][:2])/2 for sign in (-1, 1))
            if low[0] < BOARD['x'][1] and high[0] > BOARD['x'][0] and low[1] < BOARD['y'][1] and high[1] > BOARD['y'][0]:
                raise ValueError(f'판서 보드나 그 바로 옆에 {name}이 있음. 치워 주세요')
    tcp = {k: np.array(v['tcp_base_mm_deg'], float) for k, v in poses.items() if isinstance(v, dict) and 'tcp_base_mm_deg' in v}
    if task == 'book':
        import book_pick
        tcp.update({'book_'+k: v for k, v in book_pick.targets(poses).items()})
    if task == 'write':
        tcp.update({k: np.array(cfg[k], float) for k in ('pick', 'p0', 'p1', 'p2', 'p3')})
        tcp['above'] = tcp['pick']+[0, 0, 60, 0, 0, 0]
    kept = around.width, around.held, dict(around.fixed)
    around.grip(True, 25.)                              # 물건을 쥔 모양으로 본다.
    try:
        for kind, first, last in JOBS[task][3]:
            if kind == 'J' and task.endswith('_return'):      # 저장한 자리가 아니라 지금 있는 자리에서 집는다. 그 길은 집기 전에 rehearse가 본다.
                continue
            start = joints_near(tcp[first], around.home[1])
            near = gaps(around.new, np.radians(start), around.width, around.held)[0]
            if (near < LINE_AWAY_MM).any():
                raise ValueError(f'지나가야 할 자리가 {list(around.new)[int(near.argmin())]}에 막힘. 치워 주세요')
            if kind == 'J':
                find_way(around, start, joints_near(tcp[last], start), False)
            else:
                check_line(around, start, [tcp[last]])
    finally:
        around.width, around.held, around.fixed = kept


def check_place(around, poses, cfg, solid=None):
    """놓을 곳(poses)에 물건을 들고 갈 수 있고, 거기서 집게를 벌릴 수 있는지 본다. 집게를 반대로 돌려야만 되면 True, 안 되면 ValueError.

    지우개는 집게를 반대로 돌려 놓아도 같으므로 두 방향 가운데 하나만 되면 된다. solid를 주면 원래 있는 물건과의 거리도 본다.
    """
    task, reason = around.task, None
    for way in (poses,) if task == 'pen' else (poses, ev.flipped(poses)):
        try:
            joints = np.radians([joints_near(way[k]['tcp_base_mm_deg'], around.home[1]) for k in SHIFTED[task][:2]])
            if around.new and (gaps(around.new, joints, ev.OPEN_MM) < LINE_AWAY_MM).any():
                raise ValueError('놓을 곳에서 집게를 벌리면 새 물건에 닿음')
            if solid and gaps(solid, joints, ev.OPEN_MM).min() < AWAY_MM or (
                    solid and around.hidden and gaps(around.hidden, joints, ev.OPEN_MM).min() < 0):
                raise ValueError('놓을 곳이 원래 있는 물건과 가까움')
            check_before(around, task, way, cfg)          # 길 찾기는 오래 걸리므로 마지막에 한다.
            return way is not poses
        except ValueError as error:
            reason = reason or error
    raise reason


def shift_place(poses, shift, task):
    """지우개와 펜을 놓는 곳과 그 위를 옆으로 옮긴 poses 사본. 높이와 기울기는 저장한 값이다."""
    result = dict(poses)
    for name in SHIFTED[task]:
        if name not in poses:
            continue
        pose = np.array(poses[name]['tcp_base_mm_deg'], float)
        pose[:2] += shift
        result[name] = dict(poses[name], tcp_base_mm_deg=pose.tolist(), joints_deg=None)
    return result


def covered(points, thin, at, half):
    """at 둘레에 사진에서 찾은 물건(펼친 책처럼 얇은 것까지)이 있는지. thin은 찾은 물건들의 영역이다."""
    near = (abs(points[..., :2]-np.asarray(at)[:2]) < half).all(axis=-1) & np.isfinite(points).all(axis=-1)
    return bool((near & thin).sum() > .03*max(near.sum(), 1))


def other_places(around, poses, cfg, points, thin, lens, shape, view, spot):
    """저장한 놓는 곳이 막혔을 때, 가까운 순서로 빈 자리까지 옮길 (X, Y)들을 구한다. 없으면 빈 목록.

    사진에 다 보이고, 책 같은 것이 없는 평평한 책상(학생 책상은 4 mm쯤 낮다)이고, 벌린 집게가 들어가고, 거기까지 갈 길이 있는 곳만 고른다.
    """
    task = around.task
    place = np.array(poses[SHIFTED[task][1]]['tcp_base_mm_deg'][:2], float)
    rows = OTHER_Y[:1] if task == 'eraser_return' else OTHER_Y        # 정리할 때는 학생 책상에 놓지 않는다.
    half, middle = PLACES[task]
    steps = np.arange(-OTHER_MM, OTHER_MM+1, 20.)
    every = sorted(((x, y) for x in steps for y in steps if 0 < np.hypot(x, y) <= OTHER_MM), key=lambda s: np.hypot(*s))
    solid = {**{k: v for k, v in around.fixed.items() if k not in FLAT}, **around.new, '연필꽂이 둘레': CUP_AROUND}
    few, few_thin = points[::3, ::3], thin[::3, ::3]  # 먼저 성긴 점으로 거르고, 남은 자리만 사진 전체로 자세히 본다.
    flat = few[np.isfinite(few).all(axis=-1)]
    result, spare, around.shifts = [], [], [(0., 0.)]           # 새 자리를 살피는 동안 원래 있는 물건도 본다.
    for shift in every:
        at = place+shift
        if task == 'pen':                            # 나중에 pen_return이 집을 수 있는 곳에만 놓는다.
            import desk_vision as dv
            lying = at+middle
            if not all(low+10 < v < high-10 for v, (low, high) in zip(lying, dv.DESK_MM)) or np.linalg.norm(lying-dv.CUP['xy']) < dv.CUP_GAP_MM+15:
                continue
        elif not (OTHER_X[0] < at[0] < OTHER_X[1] and any(low < at[1] < high for low, high in rows)) or (
                np.linalg.norm(at-spot) < 90 or np.hypot(*shift) > np.linalg.norm(place-spot)-CLOSER_MM):
            continue
        here = flat[(abs(flat[:, :2]-at-middle) < half).all(axis=1), 2]
        if len(here) < 20 or not -9 < np.median(here) < 7 or np.percentile(here, 95) > 12 or covered(few, few_thin, at+middle, half):
            continue
        if er.place_state(points, lens, shape, view, at+middle, half) != 'empty' or covered(points, thin, at+middle, half):
            continue
        moved = shift_place(poses, shift, task)
        try:
            (spare if check_place(around, moved, cfg, solid) else result).append(shift)
        except ValueError:
            continue
        if len(result) == 3:
            break
    around.shifts = result or spare[:3]               # 집게를 안 돌려도 되는 자리를 먼저 쓴다.
    if around.shifts and task != 'pen':              # 펜은 연필꽂이에서 꺼내야 하므로 자리를 고를 때만 본다.
        around.fixed['연필꽂이 둘레'] = CUP_AROUND
    return around.shifts


def check_spot(task, spot, poses):
    """전체 사진에서 본 자리를 보고 저장한 자리에서 먼지(True, False) 반환한다. 이미 갖다 놓았거나 너무 멀면 ValueError."""
    import desk_vision as dv
    own, place = (np.array(poses[k]['tcp_base_mm_deg'][:2], float) for k in (JOBS[task][1], JOBS[task][2] or JOBS[task][1]))
    away = np.linalg.norm(spot-own)
    if task in ('eraser', 'eraser_return'):
        if np.linalg.norm(spot-place) < DONE_MM:
            pen_pick.common.report('in_place')       # 로봇 서버가 실패와 구분하게 한다.
            raise ValueError('지우개가 이미 갖다주는 자리에 있음. 정리는 eraser_return' if task == 'eraser' else '지우개가 이미 제자리에 있음')
        return bool(away > ev.MAX_SHIFT_MM-20)          # 대략 잰 값이라 조금 일찍 바꾼다.
    limit = dv.KINDS['pen_return' if task == 'pen_return' else 'board']['shift']
    if away > limit+20:
        raise ValueError(f'{"펜" if task == "pen_return" else "보드 지우개"}이(가) 저장한 자리에서 {away:.0f} mm 떨어져 있음. {limit:.0f} mm 안에 두세요')
    return False


def changes(task, spot, around):
    """원래 프로그램에서 잠깐 바꿔 끼울 것들 [(모듈, 이름, 값)]을 만든다.

    전체 사진에서 본 자리 위로 바로 가게 하고, 집기 전에 모든 이동을 미리 계산해 보게 한다. 지우개가 먼 곳에 있으면
    저장한 자리에서 15 cm 안이라는 제한을 풀고, 대신 원래 있는 물건까지 모두 피한다.
    """
    if task == 'scan':
        return book_ways(around, spot)
    find_eraser, plan_from, new_grasp, view_pose = ev.find_eraser, ev.plan_from, ev.new_grasp, ev.view_pose
    side = [0.]                                  # 보는 자세를 물건 둘레로 돌린 각도(도)

    def look_down(where, home, camera):
        # 카메라가 손보다 바깥을 보므로, 먼 물건은 돌아서 봐야 팔이 덜 뻗는다. 기울기와 거리는 그대로다.
        home = np.array(home, float)
        return view_pose(where, [*home[:3], (home[3]+side[0]+180) % 360-180, *home[4:]], camera)

    def find(arm, home, eye, finder, camera, where, *args, **kwargs):
        if spot is not None:
            base, reach, blocked = (np.array(home['home_tcp_base_mm_deg'], float), np.array(home['home_joints_deg'], float)), None, None
            for part, side[0] in [(1, turn) for turn in VIEW_TURNS]+[(part, 0.) for part in (.85, .7)]:   # 마지막에는 덜 다가가서 본다.
                middle = np.array(where[:2])+part*(np.asarray(spot)-where[:2])
                try:
                    target = ev.view_target(arm, home, [*middle, where[2]], camera, base)
                except ValueError:
                    continue
                if around.new:                       # 물건에 막힌 방향이면 다른 방향에서 본다.
                    try:
                        find_way(around, around.base[1], target[1], True)
                    except ValueError as error:
                        blocked = error
                        continue
                reach = middle
                break
            if reach is None and blocked is not None:
                raise ValueError(f'물건을 가까이서 볼 자리가 모두 막힘: {blocked}')
            if reach is None:
                raise ValueError(f'물건이 X {spot[0]:.0f}, Y {spot[1]:.0f}에 보이지만 팔이 닿지 않음. 가까이 옮겨 주세요')
            where = [*map(float, reach), where[2]]
            kwargs['once_mm'] = max(kwargs.get('once_mm', 0.), ev.ONCE_MM)  # 이미 가운데로 왔으면 한 번만 잰다.
        return find_eraser(arm, home, eye, finder, camera, where, *args, **kwargs)

    def plan(arm, home, poses, names, steps, prefix='pen_', view=None, skip=1, holder=None):
        reason, usual = None, pen_pick.TURN_DEG
        for around.turned in (False, True) if around.new else (False,):   # 물건이 있으면 집게를 반대로 돌린 쪽도 해 볼 수 있게 한다.
            pen_pick.TURN_DEG = TURN_DEG if around.turned else usual
            try:
                for shift in around.shifts or [None]:        # 놓을 곳이 막혔으면 찾아 둔 빈 자리를 가까운 것부터 해 본다.
                    try:
                        points, order = plan_from(arm, home, poses if shift is None else shift_place(poses, shift, task), names, steps, prefix,
                                                  view, skip, None if around.every else holder)
                        rehearse(around, points, order)
                        return points, order
                    except ValueError as error:
                        reason = reason or error
            finally:
                pen_pick.TURN_DEG = usual
        around.turned = False
        raise reason
    result = [(ev, 'find_eraser', find), (ev, 'plan_from', plan), (ev, 'view_pose', look_down)]
    if around.far:
        def grasp(taught, ref, now):
            # 학생 책상은 나무 책상보다 4 mm쯤 낮다. 집는 높이는 저장한 값 그대로이므로 낮은 쪽은 조금 더 봐준다.
            if 0 < ref['floor']-now['floor'] < LOWER_DESK_MM:
                now = dict(now, floor=max(now['floor'], ref['floor']-ev.FLOOR_ERROR_MM))
            return new_grasp(taught, ref, now)
        result += [(ev, 'new_grasp', grasp), (ev, 'MAX_SHIFT_MM', 800.), (ev, 'PLACE_ABOVE_MM', (ev.PLACE_ABOVE_MM[0], 40.))]
    if around.every:                             # 연필꽂이와의 거리는 rehearse와 이동할 때의 검사가 상자로 본다.
        result += [(moved_grasp, 'check_holder', lambda *a: None)]
    return result


def commands(task, args):
    """원래 프로그램의 (모듈 이름, 인자들) 목록."""
    auto = ['--auto' if args.auto else '--ask']
    if task == 'write':
        return [('assistant_robot.pen_real', part) for part in (
            ['--preflight', '--', *args.words], ['--pick_pen'], ['--lift_pen'], ['--write_pen', '--', *args.words], ['--return_pen'])]
    if task == 'scan':
        return [('page_scan', ['hover' if args.hover else 'scan', '--page', args.page, *auto])]
    name, go, hover = dict(eraser=('eraser_vision', ['cycle'], ['hover']), eraser_return=('eraser_vision', ['return'], ['return_hover']),
                           pen=('desk_vision', ['pen', 'cycle'], ['pen', 'hover']),
                           pen_return=('desk_vision', ['pen_return', 'cycle'], ['pen_return', 'hover']),
                           board=('desk_vision', ['board', 'cycle'], ['board', 'hover']),
                           book=('book_vision', ['cycle'], ['hover']))[task]
    return [(name, (hover if args.hover else go)+auto)]


def joint_speed(args):
    """관절 속도와 가속도 설정. 펜, 지우개 프로그램과 같은 빠르기이고 --slow면 천천히 간다."""
    speed, acc = (ev.FAST['joint_speed_deg_s'], ev.FAST['joint_acc_deg_s2']) if args.fast else SLOW_JOINT
    return dict(joint_speed_deg_s=speed, joint_acc_deg_s2=acc)


def prepare(args, finder):
    """책상 전체 자세로 가서 한 장 찍고 (Around, 물건의 대략 위치)를 반환한다. home이면 HOME으로 가고 None."""
    import rclpy
    from rclpy.signals import SignalHandlerOptions
    from dsr_msgs2 import srv
    from assistant_robot.pen_path import require
    from assistant_robot.pen_real import RG2, Arm
    cfg = yaml.safe_load((CONFIG/'pen_real.yaml').read_text())
    cfg.update(open_mm=ev.OPEN_MM, **joint_speed(args))
    home, poses, saved = (yaml.safe_load((CONFIG/name).read_text()) for name in ('m0609_home.yaml', 'taught_poses.yaml', 'view_poses.yaml'))
    with (ROOT/'build/pen_real.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        rclpy.init(args=[], signal_handler_options=SignalHandlerOptions.NO)
        node, hand = rclpy.create_node('route_run'), None
        try:
            require(saved['tcp_name'] == cfg['tcp'], '저장한 자세의 TCP가 다름')
            arm, camera = Arm(node, cfg), ev.camera_in_tcp(cfg['tcp'])
            arm.ready(cfg['tcp'])
            require(arm.call('system/get_robot_mode', srv.GetRobotMode).robot_mode == 1, '자동 모드가 아님')
            hand = RG2(node, cfg)
            width = hand.read()[2]
            require(width > 90, f'집게가 {width} mm로 닫혀 있음. 잡은 것을 받치고 gripper.py open으로 먼저 여세요')
            joints = np.array(saved['desk_all']['joints_deg'], float)
            base = np.array(arm.call('motion/fkin', srv.Fkin, pos=joints.tolist(), ref=0).conv_posx, float), joints
            require(np.linalg.norm(base[0][:3]-saved['desk_all']['tcp_base_mm_deg'][:3]) < 1, '책상 전체 자세의 저장한 위치와 관절값이 다름')
            start = np.array(home['home_tcp_base_mm_deg'], float), np.array(home['home_joints_deg'], float)
            fixed, at = er.fixed_boxes(), er.where(arm, home, base)
            if args.task != 'home':
                pen_pick.common.report('observing')     # 로봇 서버에 보러 간다고 알린다. 평소에는 아무 일도 안 한다.
            if args.task == 'home' and at == 'home':
                print('이미 HOME입니다')
                return None
            if at == 'home':
                print('아직 사진이 없어 고정된 물건만 피합니다. 책상 위로 손이나 높은 물건이 없는지 보세요')
                er.move(arm, start, er.travel(arm, fixed, start, base, ev.OPEN_MM), '책상 전체를 보는 자세로 갑니다')
            eye = ev.Eye(node, args.camera)
            color, depths, lens, tcp = eye.shoot(arm)
            ev.keep(color, depths, lens, tcp, folder=er.PHOTOS)
            view, found = ev.matrix(tcp)@camera, finder(color)
            seen = er.around(depths, lens, view, tcp, {**fixed, **ZONES}, found)
            around = Around(seen, args.task, poses, base, start, args.fast)
            print(f'보인 물건: {[(one.name, round(float(one.score), 2)) for one in found]}, 책상 높이 오차 {seen["off"]:+.1f} mm')
            print(f'새 물건 상자 {len(seen["new"])}개'+('. 이것을 피해 갑니다' if seen['new'] else ''))
            for name, one in sorted(seen['new'].items(), key=lambda item: -item[1]['size'][2])[:6]:
                print(f'  {name}: 크기 {one["size"][0]:.0f} x {one["size"][1]:.0f}, 높이 {one["size"][2]:.0f} mm')
            thing, own, place, _ = JOBS.get(args.task, (None, None, None, ()))
            spot = None
            if thing:
                near = np.array(poses[own]['tcp_base_mm_deg'], float)
                spot = rough(found, thing, lens, view, near)
                print('대략 위치: '+('전체 사진에서 안 보임. 저장한 자리를 가까이서 봅니다' if spot is None else f'X {spot[0]:.0f}, Y {spot[1]:.0f} mm. 그 위로 바로 갑니다'))
            if args.task == 'scan':
                book = spot = open_book(found, seen['points'])
                print('펼친 책: '+('전체 사진에서 안 보임. 지난번 자리부터 가까이서 봅니다' if book is None else
                                 f'X {book[0][0]:.0f}, Y {book[0][1]:.0f} mm, {book[1]:+.0f}도, {book[2][0]:.0f} x {book[2][1]:.0f} mm쯤. 그 위로 바로 갑니다'))
                if book is not None:             # 돌아서 갈 때 책도 피한다. 책과의 자세한 거리는 page_scan이 가까이서 다시 본다.
                    around.fixed.pop('desk_book', None)
                    around.fixed['펼친 책'] = dict(center=[*book[0], 25], size=[*book[2], 50], yaw=book[1])
                    around.new = {k: v for k, v in around.new.items() if not on_book(v, book)}
            target = None if not place else poses[place]['tcp_base_mm_deg']
            er.draw(color, lens, view, found, seen, spot[0] if spot is not None and args.task == 'scan' else spot, [0, 0] if target is None else target)
            print('그림: datasets/eraser_route/last_look.png', flush=True)
            if args.task == 'home':
                er.move(arm, base, er.travel(arm, {**fixed, **seen['new'], **seen['hidden']}, base, start, ev.OPEN_MM), 'HOME으로 돌아갑니다')
                print('HOME 도착')
                return None
            full = False
            if spot is not None and thing:
                around.far = check_spot(args.task, spot, poses)
            half, middle = PLACES.get(args.task, PLACES['eraser'])
            thin = np.any([np.asarray(one.mask, bool) for one in found], axis=0) if found else np.zeros(color.shape[:2], bool)
            under = args.task in PLACES and not args.hover and covered(seen['points'], thin, np.array(target[:2])+middle, half)
            if args.task in ('eraser', 'eraser_return', 'pen') and not args.hover:
                state = er.place_state(seen['points'], lens, color.shape, view, np.array(target[:2])+middle, half)
                full = state == 'full'
                require(not full or args.task in PLACES, '놓을 곳에 물건이 있음. 치운 뒤 다시 하세요')
                if state == 'unseen':
                    print('⚠ 놓을 곳이 사진에 다 안 보임. 비어 있는지 눈으로 확인하세요', flush=True)
            try:
                require(not full and not under, '놓을 곳에 물건이나 책이 있음')
                if args.task in PLACES:
                    check_place(around, poses, cfg)
                elif args.task in JOBS:
                    check_before(around, args.task, poses, cfg)
            except ValueError as error:
                if args.task not in PLACES or args.task != 'pen' and spot is None:
                    raise
                shifts = other_places(around, poses, cfg, seen['points'], thin, lens, color.shape, view, spot)
                if not shifts and under and not full:   # 얇은 책이 덮고 있을 뿐이면 전처럼 그 위에 놓는다.
                    check_before(around, args.task, poses, cfg)
                    print('⚠ 둘레에 빈 책상이 없어 책 위에 놓습니다. 책 위에 있으면 정리할 때 못 집을 수 있습니다', flush=True)
                    return around, spot
                require(shifts, f'{error} / 둘레 {OTHER_MM/10:.0f} cm 안에서 대신 놓을 빈 자리도 못 찾음')
                target = np.array(target[:2], float)+shifts[0]
                print(f'놓을 곳이 막힘. 옆의 빈 자리 X {target[0]:.0f}, Y {target[1]:.0f} mm에 놓습니다(원래 자리에서 {np.hypot(*shifts[0]):.0f} mm)', flush=True)
                er.draw(color, lens, view, found, seen, spot, target)
            return around, spot
        finally:
            if hand:
                hand.client.close()
            node.destroy_node()
            rclpy.shutdown()


def resume(args):
    """지우개를 쥔 채 위치 2나 3에 멈췄으면 바로 아래 저장한 자리에 내려놓고, 빈손이면 그대로 책상 전체 자세로 간다."""
    import rclpy
    from rclpy.signals import SignalHandlerOptions
    from dsr_msgs2 import srv
    from assistant_robot.pen_path import angle, require
    from assistant_robot.pen_real import RG2, Arm
    cfg = dict(yaml.safe_load((CONFIG/'pen_real.yaml').read_text()), open_mm=ev.OPEN_MM, **joint_speed(args), line_speed_mm_s=50.)
    poses, saved = (yaml.safe_load((CONFIG/name).read_text()) for name in ('taught_poses.yaml', 'view_poses.yaml'))
    with (ROOT/'build/pen_real.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        rclpy.init(args=[], signal_handler_options=SignalHandlerOptions.NO)
        node, hand = rclpy.create_node('route_resume'), None
        try:
            arm = Arm(node, cfg)
            arm.ready(cfg['tcp'])
            require(arm.call('system/get_robot_mode', srv.GetRobotMode).robot_mode == 1, '자동 모드가 아님')
            hand = RG2(node, cfg)
            now = arm.pose()
            if hand.read()[2] <= 90:
                spots = []
                for high, low, label in (('lift', 'grasp', '제자리(위치 1)'), ('carry', 'place', '갖다주는 자리(위치 4)')):
                    for turn in (0, 180):          # 집게를 180도 돌려 잡았을 수 있다.
                        top, down = (np.array(poses['eraser_'+k]['tcp_base_mm_deg'], float) for k in (high, low))
                        for pose in (top, down):
                            pose[3] = (pose[3]+turn+180) % 360-180
                        spots.append((np.linalg.norm(now[:3]-top[:3]), angle(now, top), top, down, label))
                near = [one for one in spots if one[0] < 3 and one[1] < 1]
                require(near, '지우개를 쥐고 위치 2나 3에 선 것이 아님. 받치고 gripper.py open으로 놓은 뒤, 빈손으로 다시 resume 하세요')
                _, _, top, down, label = near[0]
                pen_pick.common.ask(f'쥔 지우개를 바로 아래 {label}에 내려놓습니다. 사진 없이 가므로 그 자리가 비었는지 보세요')
                arm.line(top, False)
                arm.line(down, False)
                pen_pick.common.ask('그리퍼를 열어 놓습니다')
                hand.command(False)
                arm.line(top, False)
                now = arm.pose()
            require(now[2] >= HIGH_ENOUGH_MM, f'빈손이지만 손이 낮음(Z {now[2]:.0f}). 펜던트로 {HIGH_ENOUGH_MM:.0f} mm보다 높이 올린 뒤 다시 하세요')
            joints = np.array(arm.call('aux_control/get_current_posj', srv.GetCurrentPosj).pos, float)
            goal = np.array(saved['desk_all']['joints_deg'], float)
            base = np.array(arm.call('motion/fkin', srv.Fkin, pos=goal.tolist(), ref=0).conv_posx, float), goal
            if abs(joints-goal).max() > NEAR_BASE_DEG:
                # 집게를 돌려 잡았으면 감긴 손목을 푸느라 많이 돈다. 관절 한계는 길 찾기가 본다.
                er.move(arm, (now, joints), er.travel(arm, er.fixed_boxes(), (now, joints), base, ev.OPEN_MM, most=300.), '책상 전체 자세로 갑니다. 새로 놓은 물건은 모릅니다')
            print('책상 전체 자세 도착')
        finally:
            if hand:
                hand.client.close()
            node.destroy_node()
            rclpy.shutdown()


def play(task, args, around, spot):
    """원래 프로그램의 Arm과 RG2를 바꿔 끼우고 차례로 실행한다. 끝나면 되돌린다."""
    from assistant_robot import pen_real
    put = [(pen_real, 'Arm', safe_arm(pen_real.Arm, around)), (pen_real, 'RG2', safe_hand(pen_real.RG2, around)), *changes(task, spot, around)]
    kept = [(module, name, getattr(module, name)) for module, name, _ in put]+[(sys, 'argv', sys.argv)]
    for module, name, value in put:
        setattr(module, name, value)
    try:
        for name, words in commands(task, args):
            sys.argv = [name, *words]
            pen_real.LOG.handlers.clear()      # 판서는 다섯 번 나눠 실행한다. 기록이 여러 줄씩 겹치지 않게 한다.
            importlib.import_module(name).main()
    finally:
        for module, name, value in kept:
            setattr(module, name, value)


def come_back(around, args):
    """새 물건에 막혀 빈손으로 높은 곳에 서 있으면 피해 가는 길로 책상 전체 자세에 돌아온다. 아니면 움직이지 않는다."""
    import rclpy
    from rclpy.signals import SignalHandlerOptions
    from assistant_robot.pen_real import RG2, Arm
    cfg = dict(yaml.safe_load((CONFIG/'pen_real.yaml').read_text()), open_mm=ev.OPEN_MM, **joint_speed(args))
    with (ROOT/'build/pen_real.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        rclpy.init(args=[], signal_handler_options=SignalHandlerOptions.NO)
        node, hand = rclpy.create_node('route_back'), None
        try:
            arm = safe_arm(Arm, around)(node, cfg)
            arm.ready(cfg['tcp'])
            if arm.at_base():
                return
            hand = RG2(node, cfg)
            width = hand.read()[2]
            low, above = arm.pose()[2] < HIGH_ENOUGH_MM, around.above
            if width <= 90 or low and above is None:
                print('물건을 쥐고 있거나 낮은 곳이라 스스로 돌아가지 않습니다. 현장을 보고 펜던트로 옮겨 주세요')
                return
            around.width, around.held = width, None
            pen_pick.common.ask('빈손입니다. 피해 가는 길로 책상 전체 자세에 돌아갑니다')
            if low:
                arm.cfg['line_speed_mm_s'] = 50.
                arm.line(np.array(above), False)
            arm.joint(around.home[1], around.home[0])
            print('책상 전체 자세 도착')
        finally:
            if hand:
                hand.client.close()
            node.destroy_node()
            rclpy.shutdown()


def by_person(error):
    """작업자가 Ctrl+C로 멈추었거나 Enter 입력이 끝나서 난 오류인지 본다."""
    while error is not None:
        if isinstance(error, (KeyboardInterrupt, EOFError)):
            return True
        error = error.__cause__ or error.__context__
    return False


def go_home(args, finder):
    """책상 전체 자세에서 다시 한 장 찍고 HOME으로 간다. 방금 놓은 물건도 피한다."""
    prepare(argparse.Namespace(**{**vars(args), 'task': 'home'}), finder)


def home_after_failure(args, finder):
    """물건을 못 옮기고 끝났을 때 HOME으로 간다. 빈손으로 책상 전체 자세에 서 있을 때만 움직인다. 못 가면 이유만 알린다."""
    if not args.go_home:
        return
    try:
        go_home(args, finder)
    except (KeyboardInterrupt, EOFError):
        print('작업자가 멈춤')
    except (ValueError, RuntimeError, OSError) as error:
        print(f'HOME으로 돌아가지 못함: {error}')


def main():
    parser = argparse.ArgumentParser(formatter_class=argparse.RawDescriptionHelpFormatter, description=__doc__)
    parser.add_argument('task', choices=('look', *JOBS, 'resume', 'home'))
    parser.add_argument('words', nargs='*', help='write에서 쓸 식')
    parser.add_argument('--hover', action='store_true')
    parser.add_argument('--slow', dest='fast', action='store_false', help='천천히 움직인다')
    parser.add_argument('--fast', action='store_true', default=True, help='안 붙여도 같다')
    pen_pick.common.add_auto(parser)
    parser.add_argument('--go-home', action='store_true')
    parser.add_argument('--page', choices=('left', 'right', 'both'), default='both')
    parser.add_argument('--camera', default=CAMERA)
    args = parser.parse_args()
    if bool(args.words) != (args.task == 'write'):
        parser.error("쓸 식은 write에만, write에는 꼭 적습니다. 예) route_run.py write '2x=10'")
    if args.task == 'write' and args.hover:
        parser.error('write에는 --hover가 없습니다')
    if not ev.env_ready():
        parser.error('이 터미널에 로봇 설정이 없음. 먼저 이 줄을 실행하세요: cd ~/cobot2_ws && source scripts/pen_env.bash')
    try:
        from assistant_grasp import segment
        if not segment.MODEL.exists():
            parser.error(f'모델 파일이 없음: {segment.MODEL}')
        model = segment.Segmenter()
    except ModuleNotFoundError as error:
        parser.error(f'{error.name}이 없음. python3 대신 .venv/bin/python으로 실행하세요')
    segment.Segmenter = lambda *a, **k: model   # 원래 프로그램이 모델을 다시 불러오지 않게 한다.
    pen_pick.common.AUTO = args.auto
    os.chdir(ROOT)                             # 판서 프로그램은 작업공간에서 실행해야 한다.
    screen = sys.stdout
    if (ROOT/'log').is_dir():
        sys.stdout = Tee(screen, ROOT/'log/route_run.log')
    print('실행: route_run '+' '.join(sys.argv[1:]))
    began, placed = time.monotonic(), False
    try:
        if args.task == 'resume':
            resume(args)
            return
        ready = prepare(args, model.find)
        if ready is None or args.task == 'look':
            print('여기서 멈춰 있습니다. HOME으로 가려면 route_run.py home' if ready else '')
            return
        if args.task == 'write':
            pen_pick.common.ask('판서를 시작합니다. 원래 프로그램처럼 끝까지 묻지 않고 이어서 움직입니다')
        sys.stdout = screen                    # 원래 프로그램은 자기 기록 파일에 남긴다.
        try:
            play(args.task, args, *ready)
        except SystemExit as stop:
            if stop.code not in (0, None, 1):
                print(stop.code)
            if args.task in ('eraser', 'eraser_return') and ready[0].held is not None:
                print('지우개를 쥔 채 멈췄습니다. 이어서 내려놓기: .venv/bin/python scripts/route_run.py resume')
            if ready[0].blocked:
                come_back(ready[0], args)
            if not by_person(stop):
                home_after_failure(args, model.find)
            raise SystemExit(1) from None
        placed = True
        if args.go_home:
            go_home(args, model.find)
        print(f'끝. {"HOME" if args.go_home else "책상 전체 자세"}에 있습니다. 모두 {time.monotonic()-began:.0f}초')
    except (KeyboardInterrupt, EOFError):
        print('작업자가 멈춤')
        raise SystemExit(1) from None
    except (ValueError, RuntimeError, OSError) as error:
        print(f'중단: {error}')
        if not placed:
            home_after_failure(args, model.find)
        raise SystemExit(1) from None


if __name__ == '__main__':
    main()
