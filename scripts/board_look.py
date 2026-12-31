#!/usr/bin/env python3
"""카메라 사진으로 아크릴판에 글씨가 남았는지 본다. **로봇은 움직이지 않는다.**

사용법: .venv/bin/python scripts/board_look.py 사진.png [...]   사진과 같은 이름의 json(tcp_mm_deg, camera)이 있어야 한다

보는 곳은 보드 지우개가 닦는 네 점(taught_poses.yaml의 board_wipe_*) 안쪽뿐이다. 글씨는 그 안에만 쓰고, 밖은 지울 수도 없다.
사진을 위에서 똑바로 본 모양으로 편 뒤 둘레보다 어둡고 가는 선을 찾는다. 넓은 그림자와 조명 얼룩은 가는 선이 아니라서 빠진다.
"""
import argparse
import json
from pathlib import Path
from typing import NamedTuple

import cv2
import numpy as np
import yaml
from scipy.spatial.transform import Rotation

CONFIG = Path(__file__).resolve().parents[1]/'src/assistant_robot/config'
TOP_MM = 21.        # 아크릴판 윗면의 높이. 팀 scene.yaml에서 잰 값이다.
PX = 2.             # 편 사진에서 1 mm의 픽셀 수
LINE_MM = 7.        # 이보다 굵은 어두운 것은 글씨로 보지 않는다. 실제 사진에서 마카 선은 3 mm, 획이 만나는 곳은 7 mm까지였다.
DARK = 25           # 둘레보다 이만큼(0~255) 어두우면 선으로 본다
LEAST_MM = 4.       # 선 하나의 길이가 이보다 짧으면 점이나 먼지로 본다
LEAST_INK = 25.     # 글씨로 본 넓이(mm²)가 이보다 작으면 얼룩으로 본다. 깨끗한 판은 19까지, 옅게 남은 숫자 1 하나는 38쯤이다.
SEAM_MM = 24.       # 닦는 영역의 왼쪽 끝에는 아크릴판의 이음매가 있어 언제나 선으로 보인다. 이만큼은 보지 않는다(글씨는 86 mm부터 쓴다).
GLARE = 40          # 판보다 이만큼 밝으면 조명이 비친 곳이다
THING, THING_MM, THING_MM2 = 45, 10., 300.     # 판보다 이만큼 어둡고 이 굵기가 넘는 것이 이 넓이보다 크면 물건이 놓인 것으로 본다
CORNERS = ('first_start', 'first_end', 'last_start', 'last_end')


class Seen(NamedTuple):
    """판을 본 결과."""

    written: bool       # 글씨가 있는지
    covered: bool       # 판 위에 물건이 있는지. 이때는 글씨가 있는지 알 수 없고 지우면 안 된다
    ink: float          # 글씨로 본 넓이(mm²)
    glare: float        # 조명이 비쳐 글씨를 못 볼 수 있는 넓이의 비율(0~1)
    mask: np.ndarray    # 글씨로 본 픽셀(편 사진 크기)


def wipe_area():
    """보드 지우개가 닦는 영역 (X 최소, X 최대, Y 최소, Y 최대) mm."""
    poses = yaml.safe_load((CONFIG/'taught_poses.yaml').read_text())
    spots = np.array([poses['board_wipe_'+name]['tcp_base_mm_deg'][:2] for name in CORNERS], float)
    return (*spots[:, 0][[spots[:, 0].argmin(), spots[:, 0].argmax()]], *spots[:, 1][[spots[:, 1].argmin(), spots[:, 1].argmax()]])


def flatten(image, tcp, lens, bend, area=None):
    """사진을 위에서 똑바로 본 모양으로 편다. 위쪽이 +Y, 오른쪽이 +X다. 영역이 다 보이지 않으면 ValueError.

    tcp는 찍을 때의 TCP(mm, ZYZ 도), lens는 3x3 카메라 값, bend는 렌즈 왜곡 값이다.
    """
    hand = yaml.safe_load((CONFIG/'camera_tcp.yaml').read_text())
    x0, x1, y0, y1 = area or wipe_area()
    turn = Rotation.from_euler('ZYZ', tcp[3:], degrees=True)
    spots = np.array([[x0, y1, TOP_MM], [x1, y1, TOP_MM], [x1, y0, TOP_MM], [x0, y0, TOP_MM]])
    spots = (turn*Rotation.from_quat(hand['quaternion_xyzw'])).inv().apply(spots-np.asarray(tcp[:3])-turn.apply(hand['position_mm']))
    if (spots[:, 2] <= 0).any():
        raise ValueError('판이 카메라 뒤에 있음')
    seen = cv2.projectPoints(spots, np.zeros(3), np.zeros(3), np.asarray(lens, float), np.asarray(bend, float))[0][:, 0]
    height, width = image.shape[:2]
    if (seen < 0).any() or (seen >= [width, height]).any():
        raise ValueError('닦는 영역이 사진에 다 들어오지 않음')
    size = round((x1-x0)*PX), round((y1-y0)*PX)
    to = np.float32([[0, 0], [size[0], 0], size, [0, size[1]]])
    return cv2.warpPerspective(image, cv2.getPerspectiveTransform(seen.astype(np.float32), to), size)


def look(flat):
    """편 사진에서 글씨를 찾아 Seen을 반환한다."""
    gray = cv2.cvtColor(flat, cv2.COLOR_BGR2GRAY)
    board = float(np.median(gray))
    line, wide = (cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (int(mm*PX) | 1,)*2) for mm in (LINE_MM, THING_MM))
    dark = cv2.morphologyEx(gray, cv2.MORPH_BLACKHAT, line)
    dark[:, :int(SEAM_MM*PX)] = 0
    mask = (dark > DARK).astype(np.uint8)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    long = np.hypot(stats[:, cv2.CC_STAT_WIDTH], stats[:, cv2.CC_STAT_HEIGHT]) >= LEAST_MM*PX
    long[0] = False
    mask = long[labels]
    ink = float(mask.sum()/PX**2)
    thing = cv2.morphologyEx((gray < board-THING).astype(np.uint8), cv2.MORPH_OPEN, wide).sum()/PX**2
    return Seen(ink >= LEAST_INK, bool(thing >= THING_MM2), ink, float((gray > board+GLARE).mean()), mask)


def main():
    parser = argparse.ArgumentParser(formatter_class=argparse.RawDescriptionHelpFormatter, description=__doc__)
    parser.add_argument('photos', nargs='+', type=Path)
    for path in parser.parse_args().photos:
        shot = json.loads(path.with_suffix('.json').read_text())
        seen = look(flatten(cv2.imread(str(path)), shot['tcp_mm_deg'], np.reshape(shot['camera']['k'], (3, 3)), shot['camera']['d']))
        print(f'{path}: {"물건이 놓임" if seen.covered else "글씨 있음" if seen.written else "깨끗함"}, 글씨 {seen.ink:.0f} mm², 조명 비침 {seen.glare:.0%}')


if __name__ == '__main__':
    main()
