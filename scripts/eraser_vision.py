#!/usr/bin/env python3
"""카메라로 지우개를 찾아 집어 사용자에게 갖다주고, 사용자 앞의 지우개를 찾아 제자리에 돌려놓는다. 놓는 곳은 저장한 좌표 그대로다.

사용법: .venv/bin/python scripts/eraser_vision.py look     지금 자세에서 지우개를 재기만 한다. 이동 없음
        .venv/bin/python scripts/eraser_vision.py ref      기준 만들기. 지우개를 저장한 위치 1에 두고 한 번만 한다
        .venv/bin/python scripts/eraser_vision.py hover    지우개를 찾아 그 위 10 cm까지만 갔다가 HOME
        .venv/bin/python scripts/eraser_vision.py cycle    지우개를 찾아 집고 갖다준 뒤 HOME
        .venv/bin/python scripts/eraser_vision.py return_hover  사용자 앞의 지우개를 찾아 그 위 10 cm까지만 갔다가 HOME
        .venv/bin/python scripts/eraser_vision.py return   사용자 앞의 지우개를 찾아 집고 위치 1에 돌려놓은 뒤 HOME

look을 뺀 나머지는 HOME에서 시작하며 로봇이 움직인다. Enter를 기다리지 않고 이어서 움직이고, --ask면 움직이기 전마다 기다린다.
물건 찾기와 위치 재기는 팀의 assistant_grasp(segment.py, locate.py)를 그대로 쓴다.
카메라로 두 번 본다. 먼저 찾고, 지우개가 화면 가운데 오는 자리에서 다시 잰다. 기준도 같은 방법으로 재므로
카메라 위치 값에 남은 오차가 기준과 새 측정에서 똑같이 생겨 서로 지워진다.
"""
import argparse
from collections import deque
from concurrent.futures import ThreadPoolExecutor
import contextlib
import fcntl
import importlib.util
import os
import sys
import time

import numpy as np
import yaml

import moved_grasp
import pen_pick as common
from board_erase import Tee
from capture_photos import CAMERA, to_array

ROOT, CONFIG = common.ROOT, common.CONFIG
sys.path.insert(0, str(ROOT/'src/assistant_grasp'))
REF = CONFIG/'eraser_ref.yaml'
PHOTOS = ROOT/'datasets/eraser_vision'
OPEN_MM, CLOSE_MM, FORCE_N = 96., 25., 40.   # 작업자가 정한 폭과 힘
SIDES = dict(board='화이트보드', mat='매트')     # 집게를 여닫을 때 손가락이 닿으면 안 되는 것. 자리는 팀 scene.yaml
FINGER_GAP_MM = 8.     # 여닫는 손가락과 옆 물건 사이에 있어야 하는 거리. 저장한 자리에서는 화이트보드와 15 mm다.
RISE_MM = 12.          # 바닥보다 이만큼 솟은 점은 손가락에 걸리는 물건으로 본다. 화이트보드는 17 mm다. 많이 울어 있는 테이프도 걸릴 수 있다.
NAMES = ('grasp', 'lift', 'carry', 'place')  # 위치 1, 2, 3, 4
GRIP = f'{CLOSE_MM:g} mm를 목표로 {FORCE_N:.0f} N으로 닫습니다'

# 형식은 pen_pick.STEPS와 같다. HOME과 위치 3 사이를 바로 가면 연필꽂이 43 mm 옆을 지나므로 위치 2를 거친다.
STEPS = (
    ('open', 'home', 'home', False, '그리퍼를 96 mm로 엽니다'),
    ('J', 'home', 'lift', False, '지우개 위(위치 2)로 갑니다. 가는 길에 물건과 사람이 없어야 합니다'),
    ('S', 'lift', 'grasp', False, '지우개(위치 1)로 내려갑니다'),
    ('close', 'grasp', 'grasp', False, GRIP),
    ('S', 'grasp', 'lift', True, '지우개를 들어 올립니다(위치 2)'),
    ('L', 'lift', 'carry', True, '높이를 유지하며 놓을 곳 위(위치 3)로 옮깁니다'),
    ('S', 'carry', 'place', True, '놓을 곳(위치 4)으로 내려갑니다'),
    ('open', 'place', 'place', True, '그리퍼를 96 mm로 열어 지우개를 놓습니다'),
    ('L', 'place', 'carry', False, '위로 빠집니다(위치 3)'),
    ('L', 'carry', 'lift', False, '연필꽂이를 피해 위치 2로 돌아갑니다'),
    ('J', 'lift', 'home', False, 'HOME으로 갑니다'),
)
# 돌려놓는 순서. STEPS의 반대다. 갈 때도 연필꽂이를 피해 위치 2를 거친다.
BACK_STEPS = (
    ('open', 'home', 'home', False, '그리퍼를 96 mm로 엽니다'),
    ('J', 'home', 'lift', False, '위치 2로 갑니다. 가는 길에 물건과 사람이 없어야 합니다'),
    ('L', 'lift', 'carry', False, '지우개 위(위치 3)로 갑니다'),
    ('S', 'carry', 'place', False, '지우개(위치 4)로 내려갑니다'),
    ('close', 'place', 'place', False, GRIP),
    ('S', 'place', 'carry', True, '지우개를 들어 올립니다(위치 3)'),
    ('L', 'carry', 'lift', True, '높이를 유지하며 제자리 위(위치 2)로 옮깁니다'),
    ('S', 'lift', 'grasp', True, '제자리(위치 1)로 내려갑니다'),
    ('open', 'grasp', 'grasp', True, '그리퍼를 96 mm로 열어 지우개를 놓습니다'),
    ('L', 'grasp', 'lift', False, '위로 빠집니다(위치 2)'),
    ('J', 'lift', 'home', False, 'HOME으로 갑니다'),
)
DISTANCE_MM = 400.     # 카메라와 지우개 사이. D435는 28 cm보다 가까우면 깊이가 빈다.
FRAMES = 10            # 한 번 잴 때 모으는 깊이 사진 수
SIZE_MM = (76., 28.)   # 지우개의 긴 변, 짧은 변 (팀 scene.yaml)
SIZE_ERROR_MM = 14.    # 크기가 이보다 다르면 가려졌거나 다른 물건으로 본다.
# 재는 물건. top은 윗면 높이를 깊이로 못 잴 만큼 가는 물건에만 적는다(mm). desk_vision.py가 다른 물건을 넣는다.
ERASER = dict(name='eraser', label='지우개', size=SIZE_MM, error=(SIZE_ERROR_MM, SIZE_ERROR_MM), top=None)
MAX_SHIFT_MM = 150.    # 기준에서 이보다 멀리 있으면 집지 않는다.
FLOOR_ERROR_MM = 6.    # 집는 높이는 저장한 값이므로 바닥 높이가 기준과 이보다 다르면 집지 않는다.
MIN_DEPTH = .4        # 지우개 윗면에서 깊이가 잡힌 비율이 이보다 작으면 높이를 믿지 않는다.
PLACE_ABOVE_MM = (27., 37.)  # 돌려놓을 때 집는 높이(위치 4의 저장값)가 잰 바닥보다 이만큼 위여야 한다. 위치 4는 30, 위치 1은 33이다.
# 관절은 50도/s, 50도/s²로 확인한 뒤 조금 올렸다. 물건 6 cm 위부터 내려가는 속도(50 mm/s)는 그대로 두고 올라갈 때만 빠르게 한다.
# blend_mm은 멈추지 않고 이어 갈 때 모서리를 자르는 거리의 한도다. 지우면 전처럼 구간마다 멈춘다.
FAST = dict(joint_speed_deg_s=60., joint_acc_deg_s2=80., rise_speed_mm_s=80., free_speed_mm_s=150.,
            free_acc_mm_s2=250., blend_mm=30., down_speed_mm_s=120.)
ONCE_MM = 40.          # 처음 본 자리가 화면 가운데에서 이 안이면 다시 재지 않는다. 책상의 펜과 보드 지우개는 두 번 잰 차이가 0.3~1.1 mm였다(2026-12-30).
CUP_SAFE_Z_MM = 190.   # TCP가 이보다 높으면 닫은 손끝(약 28 mm 아래)이 꽂이에 꽂힌 펜 끝(약 141)보다 20 mm 넘게 위다.
LEFT_ABOVE_MM = 20.    # 들어 올린 뒤, 물건 윗면보다 이만큼 넘게 높이 있는 것은 책상이 아니라 집게에 있는 것으로 본다.
LEFT_NEAR_MM = 100.    # 집으려다 밀려도 이 안에 있으면 못 잡은 것으로 본다.
LEFT_WIDER = 1.4       # 책상에 있을 때보다 이만큼 굵게 보이면 집게에 잡힌 것이다. 계산으로는 지우개와 펜이 약 1.9배다.
LEFT_SEEN = .12        # 집던 자리가 이만큼은 보여야 비었다고 믿는다.
JOINTS = '/dsr01/joint_states'  # 1초에 100번 온다(2026-12-30 실측). 단위 rad
RISE_PHOTOS, RISE_EVERY = 3, 3  # 올라가면서 찍은 것 가운데 끝에서 세 장마다 하나씩, 모두 세 장을 본다.
AGREE_MM = 15.         # 두 번 잰 위치가 이보다 다르면 믿지 않는다.
HOVER_MM = 100.
SAFE_Z_MM = 200.       # 카메라로 보러 다닐 때 TCP가 이보다 낮아지면 안 된다.


def log_only():
    """with 안에서 출력하는 계산 내용은 화면에 띄우지 않고 log 파일에만 남긴다. log 파일이 없으면 화면에 그대로 나온다."""
    return contextlib.redirect_stdout(getattr(sys.stdout, 'file', sys.stdout))


def env_ready():
    """이 터미널에서 scripts/pen_env.bash를 읽었는지 본다. 도메인 번호는 ~/.bashrc에도 있어 그것만으로는 알 수 없다."""
    return os.getenv('ROS_DOMAIN_ID') == '50' and all(importlib.util.find_spec(name) for name in ('rclpy', 'dsr_msgs2', 'assistant_robot'))


def at_home(arm, home):
    """HOME이 아니면 무엇을 해야 하는지 알려 주며 멈춘다."""
    try:
        arm.check_home(home)
    except ValueError:
        now = arm.pose()
        gap = np.linalg.norm(now[:3]-np.array(home['home_tcp_base_mm_deg'][:3]))
        raise ValueError(f'HOME이 아님(HOME에서 {gap:.1f} mm). 로봇을 HOME으로 보낸 뒤 다시 하세요') from None


def matrix(pose):
    """TCP 자세(mm, ZYZ 도)를 4x4 행렬로 바꾼다."""
    from scipy.spatial.transform import Rotation
    result = np.eye(4)
    result[:3, :3], result[:3, 3] = Rotation.from_euler('ZYZ', pose[3:], degrees=True).as_matrix(), pose[:3]
    return result


def camera_in_tcp(tcp_name):
    """config/camera_tcp.yaml에서 TCP 기준 카메라 자세(4x4, mm)를 읽는다."""
    from scipy.spatial.transform import Rotation
    saved = yaml.safe_load((CONFIG/'camera_tcp.yaml').read_text())
    if saved['tcp_name'] != tcp_name:
        raise ValueError('camera_tcp.yaml의 TCP가 지금 TCP와 다름')
    result = np.eye(4)
    result[:3, :3], result[:3, 3] = Rotation.from_quat(saved['quaternion_xyzw']).as_matrix(), saved['position_mm']
    return result


def view_pose(spot, home, camera):
    """HOME과 같은 손목 방향으로, 카메라 가운데에 spot(mm)이 DISTANCE_MM 앞에 보이는 TCP 자세."""
    home = np.asarray(home, float)
    turn = matrix(home)[:3, :3]
    looking = turn@camera[:3, 2]
    return np.r_[np.asarray(spot, float)-DISTANCE_MM*looking-turn@camera[:3, 3], home[3:]]


def outline(points, one, every, lens, camera, kind=ERASER):
    """물건 하나를 재서 dict(xy, yaw 도, floor, size)로 반환한다. 믿을 수 없으면 ValueError.

    위치와 방향은 컬러 사진에서 찾은 테두리로 잰다. 깊이는 작은 물건의 가장자리에서 자주 비므로 바닥과 윗면의
    높이를 아는 데만 쓴다. 테두리의 점마다 카메라에서 선을 그어 윗면과 만나는 곳을 구한다.
    """
    import cv2
    from assistant_grasp.book_pose import fit_plane
    from assistant_grasp.locate import NEAR, level
    mask = np.asarray(one.mask, np.uint8)
    contours = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0]
    edge = max(contours, key=cv2.contourArea).reshape(-1, 2).astype(float)
    if edge.min() < 4 or (edge > np.array(mask.shape[::-1])-5).any():
        raise ValueError('사진 끝에서 잘림')
    grow = np.ones((5, 5), np.uint8)
    ring = (cv2.dilate(mask, grow, iterations=9) > 0) & (cv2.dilate(mask, grow, iterations=2) == 0) & ~every
    normal, spot = fit_plane(points[ring], tolerance=2.)
    if normal[2] < .97:
        raise ValueError('둘레의 바닥이 평평하지 않음')
    top, share = kind['top'], 1.
    if top is None:
        inner = cv2.erode(mask, np.ones((3, 3), np.uint8), iterations=3) > 0
        height = (points[inner]-spot)@normal
        height = height[np.isfinite(height)]
        share = len(height)/max(inner.sum(), 1)
        height = height[height > NEAR]
        if share < MIN_DEPTH or len(height) < 60:
            raise ValueError(f'윗면에서 깊이가 {share:.0%}만 잡힘. 빛 반사가 없는지 보세요')
        top = level(height)
    rays = np.c_[(edge-lens[:2, 2])/lens[[0, 1], [0, 1]], np.ones(len(edge))]@camera[:3, :3].T
    eye = camera[:3, 3]
    hits = eye+rays*((top-(eye-spot)@normal)/(rays@normal))[:, None]
    middle, (width, tall), _ = box = cv2.minAreaRect(hits[:, :2].astype(np.float32))
    corners = cv2.boxPoints(box)
    side = max(corners[1]-corners[0], corners[2]-corners[1], key=np.linalg.norm)
    size = sorted((width, tall), reverse=True)
    if (np.abs(np.subtract(size, kind['size'])) > kind['error']).any():
        raise ValueError(f'크기가 {np.round(size).tolist()} mm로 나옴. 가려졌거나 다른 물건입니다')
    floor = spot[2]-normal[:2]@(np.array(middle)-spot[:2])/normal[2]
    return dict(xy=[float(v) for v in middle], yaw=float(np.degrees(np.arctan2(side[1], side[0])) % 180), floor=float(floor),
                size=[*map(float, size), float(top)], share=float(share), score=float(one.score))


def measure(image, depths, lens, camera, finder, kind=ERASER):
    """사진 한 장과 깊이(mm) 여러 장에서 물건 하나를 잰다. 없거나 둘 이상이면 ValueError."""
    from assistant_grasp.locate import cloud, steady
    found = finder(image)
    points = measure.points = cloud(steady(np.asarray(depths)), lens, camera)   # 손가락이 내려올 자리를 볼 때 다시 쓴다.
    every = np.any([one.mask for one in found], axis=0) if found else None
    good, why = [], []
    for one in sorted((one for one in found if one.name == kind['name']), key=lambda one: -one.score):
        try:
            result = outline(points, one, every, lens, camera, kind)
        except ValueError as error:
            why.append(f'확신도 {one.score:.2f}: {error}')
            continue
        # 다른 자리의 같은 물건(연필꽂이의 펜)은 세지 않는다.
        if 'area' in kind and np.linalg.norm(np.subtract(result['xy'], kind['area'][:2])) > kind['area'][2]:
            continue
        # 같은 물건을 두 번 찾았으면 확신도가 높은 것만 쓴다.
        if all(np.linalg.norm(np.subtract(result['xy'], other['xy'])) > 20 for other in good):
            good.append(result)
    if len(good) != 1:
        raise ValueError(f'잴 수 있는 {kind["label"]} 수가 {len(good)}개. 하나만 보여야 합니다. {" / ".join(why)} '
                         f'보인 물건: {[(one.name, round(float(one.score), 2)) for one in found]}')
    result = good[0]
    print(f'{kind["label"]}: X {result["xy"][0]:.1f}, Y {result["xy"][1]:.1f} mm, 긴 변 방향 {result["yaw"]:.0f}도, '
          f'바닥 높이 {result["floor"]:.1f} mm, 크기 {np.round(result["size"]).astype(int).tolist()}, '
          f'깊이 {result["share"]:.0%}, 확신도 {result["score"]:.2f}')
    return result


def finger_room(pose, points=None, now=None):
    """pose(TCP)에서 집게를 여닫는 동안 손가락이 둘레와 가장 가까운 거리를 {이름: mm}으로 구한다. 음수면 부딪힌다.

    손가락은 닫히면서 벌렸을 때보다 28 mm쯤 내려온다. 그래서 벌린 폭에서 닫은 폭까지 모두 본다.
    화이트보드와 매트는 재 둔 자리로 본다. 흰 판은 빛이 반사돼 깊이가 안 잡힐 수 있기 때문이다.
    points(가까이서 잰 베이스 기준 점)와 now(잰 물건)를 주면, 그 물건을 뺀 나머지 가운데 바닥보다 솟은 것도 본다.
    """
    from scipy.spatial import cKDTree
    from assistant_grasp.choose import load_scene
    from assistant_grasp.reach import Scene, hand_balls
    boxes = load_scene()['boxes']
    known, hand, tree = {v: Scene({v: boxes[v]}) for v in SIDES}, matrix(pose), None
    hand[:3, 3] += 28*hand[:3, 2]                 # 길 찾기의 손 기준은 닫은 손끝이다.
    if points is not None:
        flat = points.reshape(-1, 3)
        flat = flat[np.isfinite(flat).all(axis=1)]
        flat = flat[(np.linalg.norm(flat[:, :2]-pose[:2], axis=1) < 120) & (flat[:, 2] > now['floor']+RISE_MM) & (flat[:, 2] < 150)]
        t = np.radians(now['yaw'])
        own = abs((flat[:, :2]-now['xy'])@np.array([[np.cos(t), -np.sin(t)], [np.sin(t), np.cos(t)]])) < np.array(now['size'][:2])/2+8
        flat = flat[~own.all(axis=1)]
        tree = cKDTree(flat) if len(flat) > 30 else None
    near = {}
    for width in np.linspace(OPEN_MM, 23, 15):
        balls, size, _ = hand_balls(width)
        balls = balls@hand[:3, :3].T+hand[:3, 3]
        found = {SIDES[k]: float(scene.gap(balls, size).min()) for k, scene in known.items()}
        if tree is not None:                      # 튀는 점 몇 개에 속지 않게 열 번째로 가까운 점을 본다.
            found['옆에 있는 물건'] = float((tree.query(balls, k=10)[0][:, -1]-size).min())
        near = {k: min(v, near.get(k, np.inf)) for k, v in found.items()}
    return near


def check_fingers(pose, points=None, now=None):
    """집게를 여닫을 때 손가락이 화이트보드나 옆 물건에 닿을 것 같으면 ValueError. 2026-12-31 실물에서 화이트보드가 부러져 넣었다."""
    near = finger_room(np.asarray(pose, float), points, now)
    name = min(near, key=near.get)
    if near[name] < FINGER_GAP_MM:
        raise ValueError(f'손가락이 지나갈 자리에 {name}가 있음(여유 {near[name]:.0f} mm, {FINGER_GAP_MM:.0f} mm 필요). '
                         '지우개와 4 cm 넘게 떨어뜨려 주세요'.replace('물건가', '물건이'))


def follow(taught, ref, now, turn=None):
    """기준에서 물건이 옮겨지고 돌아간 만큼 잡는 곳을 옮긴 (X, Y, 회전 도). turn을 주면 그만큼 돌아간 것으로 본다."""
    if turn is None:
        turn = (now['yaw']-ref['yaw']+90) % 180-90  # 지우개는 180도 돌려도 같은 모양이다.
    c, s = np.cos(np.radians(turn)), np.sin(np.radians(turn))
    xy = np.array(now['xy'])+np.array([[c, -s], [s, c]])@np.subtract(taught[:2], ref['xy'])
    return float(xy[0]), float(xy[1]), float(turn)


def new_grasp(taught, ref, now):
    """갖다줄 때의 새 위치 1 (X, Y, 회전 도). 기준에서 너무 멀거나 바닥 높이가 다르면 ValueError."""
    shift = np.linalg.norm(np.subtract(now['xy'], ref['xy']))
    if shift > MAX_SHIFT_MM:
        raise ValueError(f'지우개가 기준에서 {shift:.0f} mm 떨어져 있음. {MAX_SHIFT_MM:.0f} mm 안에 두세요')
    if abs(now['floor']-ref['floor']) > FLOOR_ERROR_MM:
        raise ValueError(f'바닥 높이가 기준과 {now["floor"]-ref["floor"]:+.1f} mm 다름. 다른 것 위에 놓여 있는지 보세요')
    return follow(taught, ref, now)


def back_grasp(taught, place, ref, now):
    """돌려놓을 때의 새 위치 4 (X, Y, 저장한 위치 4에서 더 돌릴 도). 높이는 위치 4의 저장값을 쓴다.

    위치 1에서 집던 것과 같은 모양으로 집으므로, 위치 1에 놓으면 지우개가 원래 자리에 온다.
    """
    x, y, turn = follow(taught, ref, now)
    shift, above = np.hypot(x-place[0], y-place[1]), place[2]-now['floor']
    if shift > MAX_SHIFT_MM:
        raise ValueError(f'지우개가 위치 4에서 {shift:.0f} mm 떨어져 있음. {MAX_SHIFT_MM:.0f} mm 안에 두세요')
    if not PLACE_ABOVE_MM[0] <= above <= PLACE_ABOVE_MM[1]:
        raise ValueError(f'집는 높이가 바닥에서 {above:.1f} mm로 나옴. 다른 것 위에 놓여 있는지 보세요')
    # 집게가 거의 똑바로 아래를 보므로 ZYZ의 첫 각에서 셋째 각을 뺀 것이 집게의 방향이다.
    turn += (taught[3]-taught[5])-(place[3]-place[5])
    return x, y, float((turn+90) % 180-90)


def flipped(poses):
    """집게를 180도 돌린 자세들. 잡는 곳과 놓는 곳을 함께 돌리므로 지우개가 놓이는 모양은 같다."""
    result = dict(poses)
    for name in ('eraser_'+k for k in NAMES):
        pose = list(poses[name]['tcp_base_mm_deg'])
        pose[3] = (pose[3]+360) % 360-180
        result[name] = dict(poses[name], tcp_base_mm_deg=pose, joints_deg=None)
    return result


def cup_gap(arm, holder, start, end):
    """MoveJ로 start에서 end까지((TCP, 관절)) 갈 때, 낮은 구간이 연필꽂이와 가장 가까운 수평 거리(mm). 계속 높으면 inf."""
    from dsr_msgs2 import srv
    path = np.array([arm.call('motion/fkin', srv.Fkin, pos=[float(v) for v in q], ref=0).conv_posx[:3]
                     for q in np.linspace(start[1], end[1], 41)])
    low = path[path[:, 2] < CUP_SAFE_Z_MM]
    return float(np.linalg.norm(low[:, :2]-np.asarray(holder)[:2], axis=1).min()) if len(low) else np.inf


def plan_from(arm, home, poses, names, steps, prefix='pen_', view=None, skip=1, holder=None):
    """common.plan과 같이 검사하고 (위치와 관절, 순서)를 반환한다. view가 있으면 HOME 대신 지금 보고 있는 자리에서 출발한다.

    view는 (TCP, 관절)이다. skip은 view에서 한 번에 갈 처음 이동 수다. 못 집었을 때 HOME으로 돌아갈 수 있도록
    HOME에서 가는 원래 길도 함께 검사한다. holder(연필꽂이의 펜 자리)를 주면 새 길이 그 옆을 낮게 지나는지 본다.
    """
    from assistant_robot.pen_path import require
    if view is None:
        return common.plan(arm, home, poses, names, steps, prefix), steps
    first, usual, last = steps[0], steps[1:1+skip], steps[skip]
    begin = ((first[0], 'view', 'view', *first[3:]), ('J', 'view', last[2], *last[3:]), *steps[1+skip:])
    here = dict(tcp_base_mm_deg=[float(v) for v in view[0]], joints_deg=[float(v) for v in view[1]])
    points = common.plan(arm, home, {**poses, prefix+'view': here}, (*names, 'view'), (*begin, *usual), prefix)
    points['view'] = view
    if holder is not None:
        # 원래 쓰던 HOME에서 가는 길보다 가까워지지만 않으면 된다.
        near, before = (cup_gap(arm, holder, points[k], points[last[2]]) for k in ('view', 'home'))
        require(near >= min(moved_grasp.HOLDER_GAP_MM, before-5), f'보던 자리에서 가는 길이 연필꽂이와 가까움: {near:.0f} mm')
    return points, begin


def plan_cycle(arm, home, poses, at, steps=STEPS, pick=('grasp', 'lift'), view=None):
    """잡는 곳 pick[0]을 at으로 옮겨 한 사이클을 검사하고 (위치와 관절, 순서)를 반환한다.

    손목이 너무 돌면 집게를 180도 돌린 쪽도 해 본다. view가 있으면 그 자리에서 바로 출발한다.
    """
    changed, reasons = moved_grasp.moved(poses, *('eraser_'+k for k in pick), at), []
    for option in (changed, flipped(changed)):
        try:
            with log_only():
                # 돌려놓기는 이미 지우개 위에 있으므로 위치 2를 거치지 않고 위치 3으로 바로 간다.
                points, route = plan_from(arm, home, option, NAMES, steps, 'eraser_', view, 1 if pick[0] == 'grasp' else 2,
                                          poses['pen_grasp']['tcp_base_mm_deg'])
            moved_grasp.check_holder(arm, poses, points, steps, 'eraser_', pick)
            return points, route
        except ValueError as error:
            reasons.append(str(error))
    raise ValueError('이 위치의 지우개는 집을 수 없음: '+' / '.join(reasons))


def settle(arm, pause=.25, limit=8.):
    """로봇이 완전히 자리 잡을 때까지 기다려 그 자세를 반환한다.

    도착한 뒤에도 1~2초 동안 0.3 mm쯤 천천히 움직인다(2026-12-29 실측). 세 번 이어서 그대로면 멈춘 것으로 본다.
    """
    from assistant_robot.pen_path import angle
    last, same, end = arm.pose(), 0, time.monotonic()+limit
    while same < 3:
        if time.monotonic() > end:
            raise ValueError(f'로봇이 {limit:.0f}초 동안 멈추지 않음. 누가 만지고 있거나 직접교시 중인지 보세요')
        time.sleep(pause)
        now = arm.pose()
        still = np.linalg.norm(now[:3]-last[:3]) < .03 and angle(now, last) < .02
        last, same = now, same+1 if still else 0
    return last


class Eye:
    """멈춘 로봇에서 새로 들어온 사진만 모은다."""

    def __init__(self, node, name, frames=FRAMES):
        """frames는 한 번에 모을 깊이 사진 수다. 깊이가 필요 없으면 0을 준다."""
        self.node, self.name, self.frames = node, name, frames

    def collect(self, kind, topic, count, skip=0., limit=6., tries=3):
        """topic 하나만 구독해 skip초 뒤부터 count장을 모은다.

        컬러와 깊이를 함께 구독하면 깊이가 1초에 1장쯤으로 줄어서(2026-12-29 실측) 하나씩 받는다.
        다른 화면이 카메라를 같이 쓰면 연결이 막힐 때가 있어(2026-12-30) 모자라면 다시 구독한다.
        """
        import rclpy
        got, start = [], time.monotonic()
        sub = self.node.create_subscription(kind, self.name+topic, lambda m: got.append(m), 10)
        try:
            while time.monotonic() < start+skip+limit and len(got) < count:
                rclpy.spin_once(self.node, timeout_sec=.05)
                if time.monotonic() < start+skip:
                    got.clear()
        finally:
            self.node.destroy_subscription(sub)
        if len(got) < count and tries > 1:
            print(f'카메라 {topic}이 {len(got)}장만 들어와 다시 받습니다', flush=True)
            return self.collect(kind, topic, count, skip, limit, tries-1)
        if len(got) < count:
            raise ValueError(f'카메라 {topic}이 {count}장 가운데 {len(got)}장만 들어옴. 카메라 실행 터미널과 USB 3 연결을 확인하세요')
        return got[:count]

    def photos(self, skip=.7):
        """(사진, 깊이들, 렌즈 3x3)을 반환한다. skip초 안에 찍힌 것은 로봇이 흔들릴 수 있어 버린다."""
        from sensor_msgs.msg import CameraInfo, Image
        info = self.collect(CameraInfo, '/color/camera_info', 1)[0]
        color = to_array(self.collect(Image, '/color/image_raw', 1, skip)[0])
        depths = np.zeros((0, *color.shape[:2]), np.uint16)
        if self.frames:
            depths = np.array([to_array(m) for m in self.collect(Image, '/aligned_depth_to_color/image_raw', self.frames, .2)])
        if not color.shape[:2] == depths.shape[1:] == (info.height, info.width):
            raise ValueError('컬러와 깊이 사진의 크기가 다름')
        return color, depths, np.array(info.k, float).reshape(3, 3)

    def shoot(self, arm):
        """photos에 그때의 TCP 자세를 더해 반환한다. 찍는 동안 움직였으면 ValueError."""
        from assistant_robot.pen_path import angle, require
        before = settle(arm)
        result = self.photos()
        after = arm.pose()
        moved, turned = np.linalg.norm(after[:3]-before[:3]), angle(after, before)
        require(moved < .3 and turned < .1, f'찍는 동안 로봇이 {moved:.2f} mm, {turned:.2f}도 움직임')
        return (*result, after)


def view_target(arm, home, spot, camera, start):
    """spot을 내려다보는 (TCP, 관절)을 구한다. 닿지 않거나 HOME으로 못 돌아오거나 길이 낮으면 ValueError. 움직이지 않는다."""
    from dsr_msgs2 import srv
    from assistant_robot.pen_path import require
    pose = view_pose(spot, home['home_tcp_base_mm_deg'], camera)
    with log_only():
        points = common.plan(arm, home, {'eraser_view': dict(tcp_base_mm_deg=pose.tolist(), joints_deg=None)}, ('view',),
                             (('J', 'home', 'view', False, ''), ('J', 'view', 'home', False, '')), 'eraser_')
    target = points['view']
    for q in np.linspace(start[1], target[1], 21):
        low = arm.call('motion/fkin', srv.Fkin, pos=[float(v) for v in q], ref=0).conv_posx[2]
        require(low >= SAFE_Z_MM, f'보러 가는 길이 너무 낮음: {low:.0f} mm')
    return target


def go_view(arm, home, spot, camera, start, near=None):
    """spot을 내려다보는 자세로 가고 (TCP, 관절)을 반환한다. start는 지금 자세다.

    near(지금 보고 있는 곳)를 주면 spot이 멀어 팔이 닿지 않을 때 near 쪽으로 물러난 곳을 본다.
    """
    for part in (1,) if near is None else (1, .7, .4, 0):
        try:
            middle = spot if near is None else np.add(near, part*np.subtract(spot, near))
            target = view_target(arm, home, middle, camera, start)
            break
        except ValueError:
            if part == 0 or near is None:
                raise
    arm.check_joints(start[1])
    arm.joint(target[1], target[0])
    return target


def go_home(arm, home, here):
    """here(TCP, 관절)에 서 있을 때만 HOME으로 간다."""
    common.common.ask('HOME으로 돌아갑니다')
    arm.ready(arm.cfg['tcp'])
    arm.check_joints(here[1])
    arm.joint(np.array(home['home_joints_deg'], float), np.array(home['home_tcp_base_mm_deg'], float))


def find_eraser(arm, home, eye, finder, camera, spot, kind=ERASER, look=None, stay=False, once_mm=0.):
    """HOME에서 물건을 보러 가 두 번 재고 마지막에 잰 값을 반환한다. 처음 본 자리가 가운데에서 once_mm 안이면 한 번만 잰다.

    끝나면 HOME으로 온다. stay면 보던 자리에 남고 (잰 값, 그 자리의 (TCP, 관절))을 반환한다. 못 찾으면 언제나 HOME으로 온다.
    """
    base = np.array(home['home_tcp_base_mm_deg'], float), np.array(home['home_joints_deg'], float)
    look = look or measured
    common.common.ask(f'{kind["label"]} 자리를 보러 갑니다. 가는 길에 물건과 사람이 없어야 합니다')
    first = go_view(arm, home, spot, camera, base)
    here = first
    try:
        result = rough = look(arm, eye, finder, camera)
        if np.linalg.norm(np.subtract(rough['xy'], spot[:2])) > once_mm:
            common.common.ask(f'{kind["label"]} 자리가 화면 가운데 오는 자리로 옮겨 다시 잽니다')
            here = go_view(arm, home, [*rough['xy'], spot[2]], camera, first, spot)
            result = look(arm, eye, finder, camera)
            gap = np.linalg.norm(np.subtract(result['xy'], rough['xy']))
            if gap > AGREE_MM:
                raise ValueError(f'두 번 잰 위치가 {gap:.0f} mm 다름. 물건이나 카메라가 움직였는지 보세요')
    except ValueError:
        # 못 찾았어도 높은 자세이므로 HOME으로 돌아온다. 이동 중 멈췄으면 자세 확인에서 걸려 움직이지 않는다.
        go_home(arm, home, here)
        raise
    if stay:
        return result, here
    go_home(arm, home, here)
    return result


def from_here(arm, home, here, make):
    """make(here)로 보던 자리에서 바로 가는 계획을 만든다. 안 되면 HOME으로 온 뒤 make(None)으로 HOME에서 가는 계획을 만든다."""
    try:
        return make(here)
    except ValueError as error:
        with log_only():
            print(f'보던 자리에서 바로 갈 수 없음: {error}')
        go_home(arm, home, here)
        return make(None)


def keep(color, depths, lens, tcp, most=30, folder=PHOTOS):
    """문제가 생기면 다시 볼 수 있게 찍은 사진과 자세를 folder에 남긴다. 최근 것만 두고 깃에는 올리지 않는다."""
    import cv2
    folder.mkdir(parents=True, exist_ok=True)
    name = time.strftime('%Y%m%d_%H%M%S')
    cv2.imwrite(str(folder/f'{name}.png'), color)
    np.savez_compressed(folder/f'{name}.npz', depths=depths, lens=lens, tcp=tcp)
    for kind in ('png', 'npz'):
        for old in sorted(folder.glob('*.'+kind))[:-most]:
            old.unlink()


def still_there(color, depths, lens, camera, finder, now, kind=ERASER, tip=None):
    """들어 올린 자리에서 찍은 사진으로 물건이 집던 자리에 남아 있는지 본다. now는 집기 전에 잰 값이다. 알 수 없으면 ValueError.

    depths가 None이면 모델이 찾은 것의 자리와 굵기만으로 본다. tip은 그때 집게 끝(TCP)의 베이스 기준 위치다. 주면, 집던 자리보다
    집게 끝에 가깝게 보이는 것은 잡힌 것으로 본다. 흰 부분만 찾으면 가늘게 재기 때문이다(2026-12-30 21:42 실물에서 잡고도 놓았다).
    집게에 잡힌 물건도 사진에 보이므로 높이로 구분한다. 책상에 있는 것은 바닥 가까이에, 잡힌 것은 훨씬 높이 있다.
    모델이 물건을 놓칠 수 있어, 집던 자리의 높이가 바닥인지 물건인지도 따로 본다.
    """
    import cv2
    from assistant_grasp.locate import cloud, steady
    floor, top = now['floor'], now['size'][2]
    low = np.ones(color.shape[:2], bool) if depths is None else None
    if low is None:
        height = cloud(steady(np.asarray(depths)), lens, camera)[..., 2]-floor
        low = np.isfinite(height) & (height < top+LEFT_ABOVE_MM)  # 깊이가 비었거나 높이 있는 점은 뺀다.

    def pixels(spots):
        seen = (np.c_[spots, np.full(len(spots), floor+top)]-camera[:3, 3])@camera[:3, :3]
        return seen[:, :2]/seen[:, 2:]*lens[[0, 1], [0, 1]]+lens[:2, 2]
    spot = np.array(now['xy'], float)
    middle = pixels(spot[None])[0]
    scale = lens[0, 0]/((np.r_[spot, floor+top]-camera[:3, 3])@camera[:3, 2])  # 책상에 있는 물건의 1 mm가 몇 픽셀인지
    for one in finder(color):
        mask = np.asarray(one.mask, bool)
        if one.name != kind['name'] or not mask.any():
            continue
        (center, sides, _) = cv2.minAreaRect(np.argwhere(mask)[:, ::-1].astype(np.float32))
        near = np.linalg.norm(np.subtract(center, middle)) < LEFT_NEAR_MM*scale
        if tip is not None:
            hand = (np.asarray(tip, float)-camera[:3, 3])@camera[:3, :3]
            hand = hand[:2]/hand[2]*lens[[0, 1], [0, 1]]+lens[:2, 2]
            if np.linalg.norm(center-hand) < np.linalg.norm(center-middle):
                continue
        # 잡힌 물건은 카메라에 가까워 굵게 보인다. 가는 펜은 깊이에 뒤의 책상이 섞일 수 있어 굵기도 본다.
        if near and low[mask].mean() > .4 and min(sides) < LEFT_WIDER*kind['size'][1]*scale:
            return True
    if depths is None:
        return False
    turn = np.radians(now['yaw'])
    along, side = np.array([np.cos(turn), np.sin(turn)]), np.array([-np.sin(turn), np.cos(turn)])
    corners = [spot+a*along*now['size'][0]*.4+b*side*now['size'][1]*.4 for a, b in ((1, 1), (1, -1), (-1, -1), (-1, 1))]
    place = np.zeros(height.shape, np.uint8)
    cv2.fillConvexPoly(place, pixels(np.array(corners)).round().astype(np.int32), 1)
    known = low & (place > 0)
    if known.sum() < max(LEFT_SEEN*place.sum(), 50):
        raise ValueError('집던 자리가 집게나 물건에 가려 안 보임')
    return bool(top > 10 and (height[known] > top/2).mean() > .5)  # 얇은 펜은 깊이로 바닥과 구분되지 않는다.


class RiseWatch:
    """들어 올리는 동안 컬러 사진을 받아 두고, 옮기는 동안 물건이 남아 있는지 판단한다. 로봇을 세우지 않는다.

    start는 올라가기 직전, stop은 다 올라간 직후, left는 내려놓으러 가기 직전에 부른다. judge(사진, 찾은 것, 렌즈, TCP)는
    남아 있으면 True를 반환한다. fallback은 올라가면서 찍지 못했을 때 멈춰서 보는 함수다(잡았으면 True).
    깊이를 함께 받으면 느려져(Eye.collect) 컬러만 받는다. TCP는 사진과 같은 때의 관절값으로 구한다.
    """

    def __init__(self, arm, eye, finder, judge, fallback, label, folder):
        self.arm, self.eye, self.finder, self.judge = arm, eye, finder, judge
        self.fallback, self.label, self.folder = fallback, label, folder
        self.worker = ThreadPoolExecutor(1)
        self.sure = False                      # 사진으로 확인했는지. 로봇 서버에 알린다.

    def start(self):
        from sensor_msgs.msg import CameraInfo, Image, JointState
        self.photos, self.info, self.joints = deque(maxlen=12), deque(maxlen=1), deque(maxlen=600)
        node, name = self.eye.node, self.eye.name
        self.subs = [node.create_subscription(Image, name+'/color/image_raw', lambda m: self.photos.append(m), 1),
                     node.create_subscription(CameraInfo, name+'/color/camera_info', lambda m: self.info.append(m), 1),
                     node.create_subscription(JointState, JOINTS, lambda m: self.joints.append(m), 50)]

    def shots(self):
        """받은 사진 가운데 끝에서 몇 장을 (사진 메시지, 그때의 관절 도)로 고른다. 자세를 모르는 사진은 뺀다."""
        def when(message):
            return message.header.stamp.sec+message.header.stamp.nanosec*1e-9
        moves = [(when(m), np.degrees([m.position[m.name.index(f'joint_{k}')] for k in range(1, 7)])) for m in self.joints]
        if not moves or abs(moves[-1][1]-moves[0][1]).max() < 1:  # 올라가는 동안 관절값이 그대로면 믿을 수 없다.
            return []
        chosen = []
        for photo in list(self.photos)[::-RISE_EVERY][:RISE_PHOTOS]:
            at, joints = min(moves, key=lambda move: abs(move[0]-when(photo)))
            if abs(at-when(photo)) < .03:
                chosen.append((photo, joints))
        return chosen

    def stop(self):
        """그만 받고 판단을 뒤에서 시작한다. 쓸 사진이 모자라면 False."""
        for sub in self.subs:
            self.eye.node.destroy_subscription(sub)
        chosen = self.shots() if self.info else []
        if len(chosen) < 2:
            print(f'올라가면서 찍은 사진이 {len(chosen)}장뿐이라 멈춰서 다시 봅니다', flush=True)
            return False
        self.lens = np.array(self.info[0].k, float).reshape(3, 3)

        def look():
            colors = [to_array(photo) for photo, _ in chosen]
            return [(color, self.finder(color), joints) for color, (_, joints) in zip(colors, chosen)]
        self.job = self.worker.submit(look)
        return True

    def left(self):
        """물건이 제자리에 남아 있으면 True. 사진마다 본 답 가운데 많은 쪽이다. 알 수 없으면 알리고 False."""
        from dsr_msgs2 import srv
        answers, why = [], None
        for i, (color, found, joints) in enumerate(self.job.result()):
            tcp = np.array(self.arm.call('motion/fkin', srv.Fkin, pos=[float(v) for v in joints], ref=0).conv_posx, float)
            if not i:
                self.worker.submit(keep, color, np.zeros((0, 1, 1), np.uint16), self.lens, tcp, folder=self.folder)
            try:
                answers.append(bool(self.judge(color, found, self.lens, tcp)))
            except ValueError as error:
                why = error
        if not answers:
            print(f'⚠ 카메라로 {self.label}을(를) 잡았는지 확인하지 못함. 이어서 갑니다: {why}', flush=True)
            return False
        self.sure, left = True, sum(answers)*2 > len(answers)
        print(f'카메라 확인(올라가면서 {len(answers)}장, 남아 있음 {sum(answers)}장): '
              +('제자리에 남아 있음 -> 못 잡았음' if left else '집던 자리에 없음 -> 잡았음'), flush=True)
        return left


def rise_watch(arm, eye, finder, camera, now, kind=ERASER):
    """책상에서 집는 물건의 RiseWatch를 만든다."""
    def judge(color, found, lens, tcp):
        return still_there(color, None, lens, matrix(tcp)@camera, lambda _: found, now, kind, tcp[:3] if kind is ERASER else None)
    return RiseWatch(arm, eye, finder, judge, hold_checker(arm, eye, finder, camera, now, kind), kind['label'],
                     ROOT/'datasets/desk_vision'/(kind['name']+'_held'))


def hold_checker(arm, eye, finder, camera, now, kind=ERASER):
    """들어 올린 직후 물건을 잡았는지 카메라로 보는 함수를 만든다. 사진으로 알 수 없으면 알리고 이어 간다."""
    def seen():
        try:
            color, depths, lens, tcp = eye.shoot(arm)
            keep(color, depths, lens, tcp, folder=ROOT/'datasets/desk_vision'/(kind['name']+'_held'))
            left = still_there(color, depths, lens, matrix(tcp)@camera, finder, now, kind, tcp[:3] if kind is ERASER else None)
        except ValueError as error:
            print(f'⚠ 카메라로 {kind["label"]}을(를) 잡았는지 확인하지 못함. 이어서 갑니다: {error}', flush=True)
            return True
        print(f'카메라 확인: {kind["label"]}이(가) '+('제자리에 남아 있음 -> 못 잡았음' if left else '집던 자리에 없음 -> 잡았음'), flush=True)
        return not left
    return seen


def measured(arm, eye, finder, camera):
    color, depths, lens, tcp = eye.shoot(arm)
    keep(color, depths, lens, tcp)
    return measure(color, depths, lens, matrix(tcp)@camera, finder)


def main():
    parser = argparse.ArgumentParser(formatter_class=argparse.RawDescriptionHelpFormatter, description=__doc__)
    parser.add_argument('stage', choices=('look', 'ref', 'hover', 'cycle', 'return_hover', 'return'))
    common.common.add_auto(parser)
    parser.add_argument('--camera', default=CAMERA, help='카메라 이름. 팀 bringup의 camera:=true는 /camera')
    args = parser.parse_args()
    if not env_ready():
        parser.error('이 터미널에 로봇 설정이 없음. 먼저 이 줄을 실행하세요: cd ~/cobot2_ws && source scripts/pen_env.bash')
    back = args.stage in ('return_hover', 'return')
    if (back or args.stage in ('hover', 'cycle')) and not REF.exists():
        parser.error('기준이 없음. 지우개를 저장한 위치 1에 두고 먼저 ref')
    try:
        from assistant_grasp.segment import MODEL, Segmenter
        finder = Segmenter().find if MODEL.exists() else parser.error(f'모델 파일이 없음: {MODEL}')
    except ModuleNotFoundError as error:
        parser.error(f'{error.name}이 없음. python3 대신 .venv/bin/python으로 실행하세요')
    common.common.AUTO = args.auto
    if (ROOT/'log').is_dir():
        sys.stdout = Tee(sys.stdout, ROOT/'log/eraser.log')
    print('실행: eraser_vision '+' '.join(sys.argv[1:]))
    import rclpy
    from rclpy.signals import SignalHandlerOptions
    from dsr_msgs2 import srv
    from assistant_robot.pen_path import require
    from assistant_robot.pen_real import RG2, Arm
    cfg = dict(yaml.safe_load((CONFIG/'pen_real.yaml').read_text()), open_mm=OPEN_MM, close_mm=CLOSE_MM,
               force_n=FORCE_N, held_mm=None, **FAST)
    home = yaml.safe_load((CONFIG/'m0609_home.yaml').read_text())
    poses = yaml.safe_load((CONFIG/'taught_poses.yaml').read_text())
    taught = np.array(poses['eraser_grasp']['tcp_base_mm_deg'], float)
    with (ROOT/'build/pen_real.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        rclpy.init(args=[], signal_handler_options=SignalHandlerOptions.NO)
        node, hand = rclpy.create_node('eraser_vision'), None
        try:
            require(all(poses['eraser_'+k]['tcp_name'] == cfg['tcp'] for k in NAMES), '저장한 자세의 TCP가 다름')
            arm, camera = Arm(node, cfg), camera_in_tcp(cfg['tcp'])
            eye = Eye(node, args.camera)
            if args.stage == 'look':
                require(arm.call('tcp/get_current_tcp', srv.GetCurrentTcp).info == cfg['tcp'], 'TCP 설정이 다름')
                measured(arm, eye, finder, camera)
                return
            arm.ready(cfg['tcp'])
            require(arm.call('system/get_robot_mode', srv.GetRobotMode).robot_mode == 1, '자동 모드가 아님')
            at_home(arm, home)
            hand = RG2(node, cfg)
            _, grip, width = hand.read()
            require(width > 90, f'집게가 {width} mm로 닫혀 있음. 잡은 것을 받치고 gripper.py open으로 먼저 여세요')
            place = np.array(poses['eraser_place']['tcp_base_mm_deg'], float)
            ref_stage = args.stage == 'ref'
            if not ref_stage:                 # 보러 가기 전에 확인한다.
                ref = yaml.safe_load(REF.read_text())
                require(np.allclose(ref['grasp_xy'], taught[:2], atol=.01), '기준을 만든 뒤 eraser_grasp가 바뀜. ref를 다시 하세요')
            found = find_eraser(arm, home, eye, finder, camera, [*(place if back else taught)[:2], 10.], stay=not ref_stage)
            now, here = (found, None) if ref_stage else found
            if ref_stage:
                gap = np.linalg.norm(np.subtract(now['xy'], taught[:2]))
                print(f'저장한 위치 1과 카메라로 잰 가운데의 차이 {gap:.1f} mm')
                require(gap < 25, '차이가 큼. 지우개가 위치 1에 있는지 확인하세요. 기준을 저장하지 않음')
                REF.write_text('# 지우개를 저장한 위치 1(eraser_grasp)에 두고 카메라로 잰 기준. scripts/eraser_vision.py ref로 만든다.\n'
                               '# 카메라를 다시 달거나 camera_tcp.yaml 또는 eraser_grasp를 바꾸면 다시 잰다. 길이 mm, 각도 도.\n'
                               + yaml.safe_dump(dict(now, grasp_xy=taught[:2].tolist(), measured=time.strftime('%Y-%m-%d %H:%M:%S')), sort_keys=False))
                print('저장됨:', REF)
                return
            steps, (low, high) = (BACK_STEPS, ('place', 'carry')) if back else (STEPS, ('grasp', 'lift'))

            def make(view):
                at = back_grasp(taught, place, ref, now) if back else new_grasp(taught, ref, now)
                with log_only():
                    spot = moved_grasp.moved(poses, 'eraser_'+low, 'eraser_'+high, at)['eraser_'+low]['tcp_base_mm_deg']
                check_fingers(spot, measure.points, now)
                return at, *plan_cycle(arm, home, poses, at, steps, (low, high), view)
            at, points, steps = from_here(arm, home, here, make)
            if args.stage in ('cycle', 'return'):
                print(f'중간에 멈추면: python3 ~/cobot2_fixed_pose/scripts/eraser_{"return" if back else "give"}.py resume --at {at[0]:.3f} {at[1]:.3f} {at[2]:.3f}')
                from desk_vision import carry_pen
                # 폭으로는 빈손을 구분할 수 없어(잡아도 목표보다 좁게 닫힘) 카메라로만 본다. 못 잡으면 연필꽂이를 피하는 원래 길로 돌아간다.
                carry_pen(arm, hand, cfg, points, steps, least=0., label='지우개',
                          watch=rise_watch(arm, eye, finder, camera, now), usual=BACK_STEPS if back else STEPS)
                return
            # 잡는 자세에서 10 cm 위. 그 위의 자세(위치 2나 3)보다 낮고 책상보다 높다.
            over = points[low][0]+[0, 0, HOVER_MM, 0, 0, 0]
            straight = back and here is not None and 'view' in points
            if straight:
                common.common.ask('지우개 위(위치 3)로 갑니다')
                arm.joint(points['carry'][1], points['carry'][0])
            else:
                common.common.ask('위치 2로 갑니다')
                arm.joint(points['lift'][1], points['lift'][0])
            if back and not straight:
                common.common.ask('지우개 위(위치 3)로 갑니다')
                arm.line(points['carry'][0], False)
                arm.check_joints(points['carry'][1])
            common.common.ask(f'지우개 위 {HOVER_MM:.0f} mm까지 내려갑니다. 집지 않습니다')
            arm.cfg['line_speed_mm_s'] = 50.
            arm.line(over, False)
            print('두 손가락의 가운데가 지우개 가운데 위에 있고, 방향이 맞는지 보세요', flush=True)
            time.sleep(3)
            common.common.ask('다시 올라가 HOME으로 갑니다')
            arm.line(points[high][0], False)
            if back:  # 연필꽂이를 피해 위치 2를 거친다.
                arm.line(points['lift'][0], False)
            arm.check_joints(points['lift'][1])
            arm.joint(points['home'][1], points['home'][0])
            print('HOME 도착')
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
