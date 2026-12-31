"""로봇이 지나갈 길, 놓을 자리, 집으려는 물건의 옆이 막혀 멈춘 것을 알아보고, 막은 물건의 확대 사진을 만든다.

입력은 작업 상태의 detail과 로봇 프로그램들이 남긴 사진이다. 책상 전체는 route_run.py, 가까이서 본 것은 desk_vision.py와 book_vision.py가 남긴다. 로봇은 막힘을 따로 코드로 알리지 않고
detail에 문장으로 적는다. 사진(last_look.png)에는 새로 발견한 물건마다 빨간 상자가 그려져 있다.
"""
import logging
import re
from pathlib import Path

import numpy as np
import yaml

from .recovery import is_recovered

ROOT = Path(__file__).resolve().parents[3]
PHOTOS = ROOT / 'datasets/eraser_route'
CLOSE = {'pen': ROOT / 'datasets/desk_vision/pen', 'board_eraser': ROOT / 'datasets/desk_vision/board_eraser',
         'math_book': ROOT / 'datasets/book_vision'}                       # 집기 전에 가까이서 찍은 사진
LOG, POSES = ROOT / 'log/route_run.log', ROOT / 'src/assistant_robot/config/taught_poses.yaml'
GRASPS = {'pen': 'pen_desk_grasp', 'board_eraser': 'board_eraser_grasp'}   # 책상에서 집을 때의 저장한 자세
CAMERA = ROOT / 'src/assistant_robot/config/camera_tcp.yaml'
NO_PATH = '경로를 찾을 수 없습니다'
WORDS = re.compile(r'에 막힘|모두 막힘|길을 막은|놓을 곳에 물건|바로 옆에 .+있음|놓을 곳에서 집게를|손가락이 (내려올|지나갈) 자리|연필꽂이와 너무 가까움')    # 막혔을 때 로봇 프로그램이 쓰는 말
THING = re.compile(r'새 물건\((-?\d+), (-?\d+)\)')                      # 새로 발견한 물건의 이름. 책상 위 X, Y(mm)가 들어 있다
FIXED = re.compile(r'(\S+)에 막힘')                                    # 원래 있는 물건에 막히면 그 이름이 온다
BESIDE = re.compile(r'손가락이 (내려올|지나갈) 자리')                     # 집으려는 물건 바로 옆에 다른 것이 있다
NEAR_CUP = '연필꽂이와 너무 가까움'                                    # 펜이 연필꽂이에 붙어 있어 집게가 들어가지 못한다
WHERE = re.compile(r'물건이 있음: \[(-?[\d.]+), (-?[\d.]+), (-?[\d.]+)\] mm')  # 책 옆을 막은 것의 위치
MOVED = re.compile(r'잡는 자리: 저장한 곳에서 X ([+-][\d.]+), Y ([+-][\d.]+) mm, 회전 ([+-]\d+)도')
FINGERS, TALL = (40., 70., 16.), 8.                                    # 손가락이 내려올 자리(desk_vision의 FINGERS_MM보다 4 mm 넓게), 물건으로 볼 높이
RED, JOIN_PX, MARGIN, LEAST_PX = (0, 0, 255), 7, 0.35, 260             # 상자의 색(BGR), 이어 볼 틈, 둘레에 더 보일 비율, 가장 작은 폭


def is_blocked(state):
    """길이나 놓을 자리가 막혀서 끝난 작업인지 반환한다. 복구를 마친 상태에는 처음 원인이 남아 있으므로 뺀다."""
    return not is_recovered(state) and state['phase'] in ('FAILED', 'BLOCKED') and bool(WORDS.search(state.get('detail') or ''))


def can_clear(state):
    """학생이 물건을 치우면 풀리는지 반환한다. 로봇이 보류 중이거나 책꽂이처럼 원래 있는 물건에 막혔으면 아니다."""
    detail = state.get('detail') or ''
    return state['phase'] == 'FAILED' and is_blocked(state) and (
        bool(THING.search(detail)) or not FIXED.search(detail))


def is_place(state):
    """지나갈 길이 아니라 물건을 놓을 자리가 막혔는지 반환한다."""
    return '놓을 곳에' in (state.get('detail') or '')


def kind_of(state):
    """막힌 곳을 PATH 지나갈 길, PLACE 놓을 자리, BESIDE 집으려는 물건의 옆, CUP 연필꽂이에 붙은 펜 중 하나로 반환한다."""
    detail = state.get('detail') or ''
    return 'PLACE' if is_place(state) else 'BESIDE' if BESIDE.search(detail) else 'CUP' if NEAR_CUP in detail else 'PATH'


def camera_at(tcp):
    """로봇 자세(TCP)에서 카메라의 위치와 방향을 구한다."""
    from scipy.spatial.transform import Rotation
    saved = yaml.safe_load(CAMERA.read_text(encoding='utf-8'))
    hand = Rotation.from_euler('ZYZ', tcp[3:], degrees=True)
    return np.array(tcp[:3]) + hand.apply(saved['position_mm']), hand * Rotation.from_quat(saved['quaternion_xyzw'])


def pixel_of(spot, folder):
    """책상 위 위치(X, Y mm)가 가장 최근 사진의 어느 점인지 (가로, 세로)로 반환한다. 계산할 수 없으면 None이다."""
    try:
        with np.load(max(folder.glob('*.npz'), key=lambda path: path.stat().st_mtime)) as shot:
            lens, tcp = shot['lens'], shot['tcp']
        camera, turn = camera_at(tcp)
        x, y, depth = turn.inv().apply(np.array([*spot, 50.]) - camera)    # 물건의 가운데 높이는 50 mm로 본다
        return (x / depth * lens[0, 0] + lens[0, 2], y / depth * lens[1, 1] + lens[1, 2]) if depth > 50 else None
    except (OSError, ValueError, KeyError):
        logging.warning('막은 물건이 사진의 어디인지 계산하지 못했습니다', exc_info=True)
        return None


def crop(image, near=None):
    """빨간 상자가 그려진 곳을 둘레까지 잘라 반환한다. near(점)가 있으면 가장 가까운 상자만, 상자가 없으면 전체다."""
    import cv2
    red = (image == RED).all(axis=2).astype(np.uint8)
    if not red.any():
        return image
    _, _, stats, _ = cv2.connectedComponentsWithStats(cv2.dilate(red, np.ones((JOIN_PX, JOIN_PX), np.uint8)))
    low, high = stats[1:, :2], stats[1:, :2] + stats[1:, 2:4]
    if near is not None:
        away = np.linalg.norm(np.maximum(np.maximum(low - near, near - high), 0), axis=1)
        # 점이 여러 상자 안이면 가운데가 가까운 것을 고른다.
        pick = np.lexsort((np.linalg.norm((low + high) / 2 - near, axis=1), away))[0]
        low, high = low[pick:pick + 1], high[pick:pick + 1]
    low, high = low.min(axis=0), high.max(axis=0)
    half = np.maximum((high - low) * (.5 + MARGIN), LEAST_PX / 2)
    half = np.maximum(half, half[::-1] * [1, .6])    # 너무 길쭉하지 않게 한다.
    middle, size = (low + high) / 2, np.array(image.shape[1::-1])
    left, top = np.clip(middle - half, 0, size).astype(int)
    right, bottom = np.clip(middle + half, 0, size).astype(int)
    return image[top:bottom, left:right]


def beside_spot(detail, item, points, log=LOG):
    """집으려는 물건의 옆을 막은 점들의 자리(사진과 같은 모양의 참·거짓)를 반환한다. 알 수 없으면 None이다. points는 점마다의 위치다."""
    where = WHERE.search(detail)
    if where:                                                          # 책은 막은 곳의 위치가 문장에 들어 있다.
        return np.linalg.norm(points - [float(value) for value in where.groups()], axis=-1) < 25
    try:                                                               # 펜과 보드 지우개는 잡는 자리가 기록에 남는다.
        with log.open('rb') as file:
            file.seek(max(0, log.stat().st_size - 20000))
            moved = MOVED.findall(file.read().decode(errors='ignore'))[-1]
        pose = np.array(yaml.safe_load(POSES.read_text(encoding='utf-8'))[GRASPS[item]]['tcp_base_mm_deg'], float)
    except (OSError, IndexError, KeyError):
        return None
    x, y, turn = map(float, moved)
    pose[:2], pose[3] = pose[:2] + [x, y], pose[3] + turn
    from scipy.spatial.transform import Rotation
    close = Rotation.from_euler('ZYZ', pose[3:], degrees=True).as_matrix()[:2, 0]
    close, off = close / np.linalg.norm(close), points[..., :2] - pose[:2]
    along, across = np.abs(off @ close), np.abs(off @ [-close[1], close[0]])
    near = np.hypot(along, across) < 120
    if not near.any():
        return None
    floor = np.percentile(points[near][:, 2], 10)
    return (along > FINGERS[0]) & (along < FINGERS[1]) & (across < FINGERS[2]) & (points[..., 2] > floor + TALL)


def beside_photo(detail, item, since, folders=CLOSE, log=LOG):
    """집으려는 물건 옆을 막은 것에 빨간 상자를 그린 사진(JPEG)을 반환한다.

    since 뒤에 가까이서 찍은 사진이 없거나 막은 것을 찾지 못하면 None이다. 연필꽂이에 붙은 펜은 상자 없이 전체를 보인다.
    """
    import cv2
    shots = [path for path in folders[item].glob('*.npz') if path.stat().st_mtime >= since] if item in folders else []
    if not shots:
        return None
    last = max(shots, key=lambda path: path.stat().st_mtime)
    image = cv2.imread(str(last.with_suffix('.png')))
    if image is None:
        return None
    with np.load(last) as shot:
        depth, lens, (camera, turn) = np.asarray(shot['depths'], float), shot['lens'], camera_at(shot['tcp'])
    depth = np.ma.median(np.ma.masked_equal(depth.reshape(-1, *depth.shape[-2:]), 0), axis=0).filled(np.nan)
    down, right = np.indices(depth.shape)
    rays = np.stack([(right - lens[0, 2]) / lens[0, 0] * depth, (down - lens[1, 2]) / lens[1, 1] * depth, depth], -1)
    points = np.nan_to_num(turn.apply(rays.reshape(-1, 3)).reshape(rays.shape) + camera, nan=1e6)
    if BESIDE.search(detail):
        hit = beside_spot(detail, item, points, log)
        if hit is None or hit.sum() <= 10:                             # 무엇을 치울지 짚어 줄 수 없으면 글로만 알린다.
            return None
        spots = np.argwhere(hit)[:, ::-1]                              # 튀는 점 몇 개 때문에 상자가 커지지 않게 양 끝 2%는 뺀다.
        low, high = np.percentile(spots, 2, axis=0) - 18, np.percentile(spots, 98, axis=0) + 18
        cv2.rectangle(image, low.astype(int).tolist(), high.astype(int).tolist(), RED, 3)
        image = crop(image)
    return cv2.imencode('.jpg', image, [cv2.IMWRITE_JPEG_QUALITY, 88])[1].tobytes()


def take_photo(detail, since, folder=PHOTOS, item=''):
    """막은 물건의 확대 사진(JPEG)을 반환한다. since(초) 뒤에 찍은 사진이 없으면 None이다. item은 집으려던 물건이다."""
    import cv2
    if BESIDE.search(detail) or NEAR_CUP in detail:
        return beside_photo(detail, item, since)
    path = folder / 'last_look.png'
    if not path.is_file() or path.stat().st_mtime < since or (image := cv2.imread(str(path))) is None:
        return None
    thing = THING.search(detail)
    near = pixel_of([float(value) for value in thing.groups()], folder) if thing else None
    if near is not None or '놓을 곳에' not in detail:    # 놓을 자리는 사진에 따로 표시되지 않아 전체를 보인다.
        image = crop(image, near)
    return cv2.imencode('.jpg', image, [cv2.IMWRITE_JPEG_QUALITY, 88])[1].tobytes()


def sample_photo():
    """모의 실행에서 보일 그림(JPEG)을 만든다. 책상 위의 컵을 빨간 상자로 표시한다."""
    import cv2
    image = np.full((480, 640, 3), (150, 185, 210), np.uint8)
    cv2.rectangle(image, (60, 250), (260, 430), (235, 240, 240), -1)
    cv2.rectangle(image, (362, 150), (438, 262), (170, 110, 60), -1)
    cv2.ellipse(image, (400, 150), (38, 14), 0, 0, 360, (200, 150, 100), -1)
    cv2.rectangle(image, (350, 130), (450, 275), RED, 2)
    return cv2.imencode('.jpg', crop(image))[1].tobytes()
