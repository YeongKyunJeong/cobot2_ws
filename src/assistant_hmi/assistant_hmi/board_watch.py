"""로봇이 판서하기 전에 찍은 판 사진으로, 글씨가 남았는지 판정하는 과정을 다시 그린다. 관리자 앱의 카메라 화면이 보여 준다.

입력은 scripts/board_cycle.py가 datasets/board_look에 남기는 사진(png)과 찍은 자세(npz)다. 로봇과 같은 코드(scripts/board_look.py)로
계산하므로 판정이 같다. 읽기만 하며, 백엔드가 로봇 프로그램과 같은 PC에 있어야 한다.
"""
import logging
import sys
import threading
import time
import zipfile
from pathlib import Path

import numpy as np

from .path_block import camera_at

ROOT = Path(__file__).resolve().parents[3]
FOLDER = ROOT / 'datasets/board_look'
FRESH = 10.0                 # 찍은 지 이 시간(초)이 지난 사진은 이미 끝난 일이므로 새로 보이지 않는다.
SAME_JOB = 240.0             # 앞의 사진과 이 시간(초) 안이면 그 사이에 지운 것으로 보고 지우기 전과 견준다.
GLARE = .05                  # 조명이 비친 넓이가 이보다 넓으면 못 본 글씨가 있을 수 있다. board_cycle.py와 같다.
RED, YELLOW, BLUE = (40, 40, 230), (0, 200, 255), (230, 120, 20)     # 글씨, 조명, 보는 곳의 테두리(BGR)


def judge(path):
    """사진 한 장을 판정해 {seen 결과, pictures 단계마다의 그림(BGR)}을 반환한다. path는 npz다."""
    import cv2
    sys.path.insert(0, str(ROOT / 'scripts'))
    import board_look as robot
    image = cv2.imread(str(path.with_suffix('.png')))
    with np.load(path) as shot:
        tcp, lens = shot['tcp'], np.asarray(shot['lens'], float)
    flat = robot.flatten(image, tcp, lens, np.zeros(5))
    seen = robot.look(flat)
    # 1. 사진에서 지우개가 닦는 영역만 고른다.
    x0, x1, y0, y1 = robot.wipe_area()
    camera, turn = camera_at(tcp)
    spots = turn.inv().apply(np.array([[x0, y1, robot.TOP_MM], [x1, y1, robot.TOP_MM], [x1, y0, robot.TOP_MM], [x0, y0, robot.TOP_MM]]) - camera)
    edge = (spots[:, :2] / spots[:, 2:] * lens[[0, 1], [0, 1]] + lens[:2, 2]).round().astype(np.int32)
    inside = cv2.fillPoly(np.zeros(image.shape[:2], np.uint8), [edge], 1).astype(bool)
    whole = np.where(inside[..., None], image, image // 2)
    cv2.polylines(whole, [edge], True, BLUE, 5, cv2.LINE_AA)
    # 3. 둘레보다 어둡고 가는 선만 남긴다. 진할수록 희게 보인다.
    gray = cv2.cvtColor(flat, cv2.COLOR_BGR2GRAY)
    line = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (int(robot.LINE_MM * robot.PX) | 1,) * 2)
    dark = cv2.morphologyEx(gray, cv2.MORPH_BLACKHAT, line)
    dark[:, :int(robot.SEAM_MM * robot.PX)] = 0
    lines = cv2.cvtColor(np.clip(dark * (255 / (3 * robot.DARK)), 0, 255).astype(np.uint8), cv2.COLOR_GRAY2BGR)
    # 4. 글씨로 본 것과 조명이 비친 곳을 칠한다.
    result = flat.copy()
    glare = gray > np.median(gray) + robot.GLARE
    result[glare] = (result[glare] * .55 + np.array(YELLOW) * .45).astype(np.uint8)
    result[cv2.dilate(np.asarray(seen.mask, np.uint8), np.ones((3, 3), np.uint8)) > 0] = RED
    return {'seen': seen, 'least': robot.LEAST_INK, 'pictures': [whole, flat, lines, result]}


def verdict(seen, least):
    """판정을 (결과, 숫자와 다음에 할 일, 색)으로 적는다."""
    numbers = f'글씨 {seen.ink:.0f}mm² (기준 {least:.0f}mm²) · 조명 비침 {seen.glare:.0%}'
    if seen.covered:
        return '판 위에 물건이 있음', f'{numbers} · 치워야 쓸 수 있습니다', 'warn'
    if seen.written:
        return '글씨 있음', f'{numbers} · 지운 뒤에 씁니다', 'warn'
    return '깨끗함', numbers + (' · 비친 곳의 글씨는 못 볼 수 있습니다' if seen.glare > GLARE else ' · 바로 쓸 수 있습니다'), ''


class BoardWatch:
    """가장 최근에 찍은 판 사진 하나의 판정을 들고 있는다. 여러 흐름에서 불러도 된다."""

    def __init__(self, folder=FOLDER):
        """사진 폴더를 정한다. 폴더는 로봇이 처음 판을 볼 때 생긴다."""
        self.folder, self.lock = folder, threading.Lock()
        self.name, self.found, self.pictures = '', None, []

    def now(self):
        """방금 찍은 사진이 있으면 {id, steps [[제목, 설명]], tone}을, 없으면 None을 반환한다."""
        shots = sorted(self.folder.glob('*.npz'), key=lambda path: path.stat().st_mtime)
        if not shots or time.time() - shots[-1].stat().st_mtime > FRESH:
            return None
        with self.lock:
            if shots[-1].stem != self.name:
                try:
                    self.found = self._make(shots[-1], shots[-2] if len(shots) > 1 else None)
                except (OSError, EOFError, KeyError, zipfile.BadZipFile):
                    return None                              # 아직 쓰는 중이다. 다음에 다시 읽는다.
                except Exception:
                    logging.exception('판 사진을 판정하지 못했습니다: %s', shots[-1].name)
                    self.found = None
                self.name = shots[-1].stem
            return self.found

    def _make(self, path, before):
        """판정하고, 앞 사진에 글씨가 있었으면 지우기 전과 지운 뒤를 위아래로 붙인 그림도 만든다."""
        import cv2
        work = judge(path)
        title, text, tone = verdict(work['seen'], work['least'])
        steps, pictures = [['보는 곳 고르기', '지우개가 닦는 영역만 봅니다'], ['반듯하게 펴기', '위에서 똑바로 본 모양으로 바꿉니다'],
                           ['가는 선 찾기', '둘레보다 어둡고 가는 선만 남깁니다. 그림자와 조명 얼룩은 빠집니다'], [title, text]], work['pictures']
        if before is not None and path.stat().st_mtime - before.stat().st_mtime < SAME_JOB:
            old = judge(before)
            if old['seen'].written:
                gap = np.full((14, pictures[3].shape[1], 3), 255, np.uint8)
                pictures = [*pictures[:3], np.concatenate([old['pictures'][3], gap, pictures[3]])]
                steps[3] = [title, f'위는 지우기 전({old["seen"].ink:.0f}mm²), 아래는 지운 뒤 · {text}']
        self.pictures = [cv2.imencode('.jpg', one, [cv2.IMWRITE_JPEG_QUALITY, 90])[1].tobytes() for one in pictures]
        return {'id': path.stem, 'steps': steps, 'tone': tone}

    def picture(self, name, number):
        """단계의 그림(JPEG)을 반환한다. 그사이 새 사진으로 바뀌었으면 None이다."""
        with self.lock:
            return self.pictures[number] if name == self.name and self.found and 0 <= number < len(self.pictures) else None
