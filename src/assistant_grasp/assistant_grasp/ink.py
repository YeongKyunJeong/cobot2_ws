"""아크릴판에 남은 보드마카 글씨를 사진에서 찾고, 지우개로 문지를 줄을 정한다.

사진을 판을 똑바로 내려다본 그림(1픽셀 = 1mm)으로 펴고, 둘레보다 어두운 획을 글씨로 본다. 여러 사진 가운데 한 장에서라도
깨끗하게 보인 곳은 깨끗하다고 본다. 반사와 그림자는 자세마다 자리가 달라지고 글씨는 그대로이기 때문이다. 로봇에는 접근하지 않는다.
"""
import cv2
import numpy as np

MARGIN = 12                # 판 가장자리에서 이만큼 안쪽만 본다(mm).
DARK = 38                  # 둘레보다 이만큼 어두우면 획이다(0~255).
SHINE = 248                # 이보다 밝으면 조명이 반사된 곳이라 글씨가 있어도 보이지 않는다.
SMALL = 25                 # 이보다 작은 얼룩(mm²)은 글씨로 보지 않는다.


def flatten(image, lens, camera, board):
    """사진을 (판 그림, 보인 곳)으로 편다. 그림의 가로는 베이스의 x, 세로는 y 방향이고 첫 픽셀이 판의 가장 작은 (x, y)다."""
    center, size = np.array(board['center'], float), np.array(board['size'], float)
    wide, high = int(size[0]), int(size[1])
    low = [center[0] - size[0] / 2, center[1] - size[1] / 2, center[2] + size[2] / 2]
    onto = np.array([[1, 0, low[0]], [0, 1, low[1]], [0, 0, low[2]], [0, 0, 1.0]])
    view = lens @ (np.linalg.inv(camera) @ onto)[:3]
    flat = cv2.warpPerspective(image, view, (wide, high), flags=cv2.INTER_AREA | cv2.WARP_INVERSE_MAP)
    seen = cv2.warpPerspective(np.full(image.shape[:2], 255, np.uint8), view, (wide, high),
                               flags=cv2.INTER_NEAREST | cv2.WARP_INVERSE_MAP) > 0
    return flat, seen


def strokes(flat, seen):
    """편 그림에서 획인 픽셀을 찾는다. 획보다 굵은 닫기 연산으로 판의 밝기를 짐작하고 그보다 어두운 곳을 고른다."""
    gray = cv2.cvtColor(flat, cv2.COLOR_BGR2GRAY)
    ground = cv2.morphologyEx(gray, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (31, 31)))
    dark = ((ground.astype(int) - gray > DARK) & seen).astype(np.uint8)
    dark[:MARGIN], dark[-MARGIN:], dark[:, :MARGIN], dark[:, -MARGIN:] = 0, 0, 0, 0
    count, labels, stats, _ = cv2.connectedComponentsWithStats(dark, connectivity=8)
    return np.isin(labels, [one for one in range(1, count) if stats[one, cv2.CC_STAT_AREA] >= SMALL])


def find_ink(shots, board, hidden=None):
    """사진들에서 (글씨, 한 번이라도 보인 곳)을 찾는다. shots는 scan.merge가 받는 모양이다.

    hidden은 사진마다 손에 쥔 지우개나 손가락이 가린 곳을 표시하는 함수다. (사진 번호, 사진)을 받아 가린 픽셀을 참으로 준다.
    """
    ink = clean = None
    for number, (image, _, lens, _, camera) in enumerate(shots):
        flat, seen = flatten(image, lens, camera, board)
        if hidden is not None:
            cover = hidden(number, image).astype(np.uint8) * 255
            seen &= flatten(cv2.cvtColor(cover, cv2.COLOR_GRAY2BGR), lens, camera, board)[0][..., 0] < 10
        shine = (cv2.cvtColor(flat, cv2.COLOR_BGR2GRAY) > SHINE).astype(np.uint8)
        seen &= cv2.dilate(cv2.morphologyEx(shine, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8)), np.ones((7, 7), np.uint8)) == 0
        found = strokes(flat, seen)
        near = cv2.dilate(found.astype(np.uint8), np.ones((5, 5), np.uint8)) > 0       # 사진끼리 1~2mm 어긋난다.
        ink = near if ink is None else ink | near
        clean = seen & ~near if clean is None else clean | (seen & ~near)
    inner = np.zeros(ink.shape, bool)
    inner[MARGIN:-MARGIN, MARGIN:-MARGIN] = True
    return ink & ~clean & inner, ink | clean | ~inner


def rows(ink, board, size, overlap=15):
    """글씨를 덮는 문지르기 줄 [(x, 시작 y, 끝 y)]을 베이스 좌표(mm)로 반환한다. 지우개의 긴 변은 x, 문지르는 방향은 y다.

    지우개가 판 밖으로 나가지 않게 양 끝을 줄인다.
    """
    if not ink.any():
        return []
    center, whole = np.array(board['center'], float)[:2], np.array(board['size'], float)[:2]
    low, high = center - whole / 2, center + whole / 2
    columns = np.flatnonzero(ink.any(0)) + low[0]
    first, last, step = columns.min(), columns.max(), size[0] - overlap
    count = int(np.ceil(max(last - first - size[0] + overlap, 0) / step)) + 1
    middles = (first + last) / 2 + (np.arange(count) - (count - 1) / 2) * step
    result = []
    for x in np.clip(middles, low[0] + size[0] / 2 + 3, high[0] - size[0] / 2 - 3):
        left, right = (int(np.clip(x + side * size[0] / 2 - low[0], 0, whole[0])) for side in (-1, 1))
        lines = np.flatnonzero(ink[:, left:right].any(1))
        if len(lines):
            ends = np.clip([lines.min() + low[1] - size[1] / 2, lines.max() + low[1] + size[1] / 2],
                           low[1] + size[1] / 2 + 3, high[1] - size[1] / 2 - 3)
            result.append((float(x), float(ends[0]), float(ends[1])))
    return result
