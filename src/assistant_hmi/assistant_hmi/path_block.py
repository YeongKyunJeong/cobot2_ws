"""로봇이 지나갈 길이나 놓을 자리가 막혀 멈춘 것을 알아보고, 막은 물건의 확대 사진을 만든다.

입력은 작업 상태의 detail과 scripts/route_run.py가 남긴 책상 사진이다. 로봇은 막힘을 따로 코드로 알리지 않고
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
CAMERA = ROOT / 'src/assistant_robot/config/camera_tcp.yaml'
NO_PATH = '경로를 찾을 수 없습니다'
WORDS = re.compile(r'에 막힘|모두 막힘|길을 막은|놓을 곳에 물건|바로 옆에 .+있음')    # 막혔을 때 로봇 프로그램이 쓰는 말
THING = re.compile(r'새 물건\((-?\d+), (-?\d+)\)')                      # 새로 발견한 물건의 이름. 책상 위 X, Y(mm)가 들어 있다
FIXED = re.compile(r'(\S+)에 막힘')                                    # 원래 있는 물건에 막히면 그 이름이 온다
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


def pixel_of(spot, folder):
    """책상 위 위치(X, Y mm)가 가장 최근 사진의 어느 점인지 (가로, 세로)로 반환한다. 계산할 수 없으면 None이다."""
    from scipy.spatial.transform import Rotation
    try:
        with np.load(max(folder.glob('*.npz'), key=lambda path: path.stat().st_mtime)) as shot:
            lens, tcp = shot['lens'], shot['tcp']
        saved = yaml.safe_load(CAMERA.read_text(encoding='utf-8'))
        hand, turn = Rotation.from_euler('ZYZ', tcp[3:], degrees=True), Rotation.from_quat(saved['quaternion_xyzw'])
        camera = np.array(tcp[:3]) + hand.apply(saved['position_mm'])
        x, y, depth = (hand * turn).inv().apply(np.array([*spot, 50.]) - camera)    # 물건의 가운데 높이는 50 mm로 본다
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


def take_photo(detail, since, folder=PHOTOS):
    """막은 물건의 확대 사진(JPEG)을 반환한다. since(초) 뒤에 찍은 사진이 없으면 None이다."""
    import cv2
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
