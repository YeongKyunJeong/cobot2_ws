"""( )보다 크게 그린 ○, ×를 획의 모양으로 읽는다. ROS와 OCR 모델을 부르지 않는다.

글자를 읽는 모델은 괄호보다 큰 표시를 그림으로 보고 건너뛴다. 그대로 두면 답을 쓴 문제를 안 풀었다고 말하게 된다.
"""
from collections import Counter

import cv2
import numpy as np

from assistant_ai.marking import measure_dark

ROOM = 1.5  # 표시가 문제 칸 밖으로 넘칠 수 있어 칸의 둘레를 번호 높이의 이만큼 더 본다
HOLE = 0.12  # 획 안쪽에 갇힌 종이가 획을 둘러싼 네모의 이만큼이면 ○다. 131쪽의 손글씨 ○는 0.20~0.30, ×는 괄호와 겹쳐도 0이었다
RING, TURN = 0.9, 0.8  # 덜 닫힌 ○는 획의 앞의 몫이 가운데에서 비슷한 거리에 있고, 한 바퀴에서 뒤의 몫을 넘게 돈 것이다
CROSS = 0.7  # 서로 엇갈린 두 직선 위에 획의 이만큼이 놓여 있으면 ×다


def fit_line(rows, columns, slopes, size):
    """점들을 가장 많이 지나는 직선 하나를 찾아 (그 직선 위의 점이 참인 배열, 각도)를 반환한다. slopes는 살펴볼 각도(도)다."""
    best = None
    for slope in slopes:
        far = columns * np.sin(np.radians(slope)) - rows * np.cos(np.radians(slope))
        middle = np.median(far) + np.linspace(-0.4, 0.4, 33)[:, None] * size
        close = np.abs(far - middle) < 0.07 * size
        count = close.sum(axis=1)
        if best is None or count.max() > best[0].sum():
            best = close[count.argmax()], slope
    return best


def read_shape(stroke):
    """획 덩어리 하나(참/거짓 배열)가 ○면 'O', ×면 'X', 둘 다 아니면 None을 반환한다."""
    size = max(stroke.shape)
    gap = max(int(0.12 * size), 1)
    solid = cv2.morphologyEx(np.pad(stroke, 2 * gap).astype(np.uint8), cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * gap + 1, 2 * gap + 1)))
    areas = cv2.connectedComponentsWithStats(1 - solid, connectivity=4)[2][1:, cv2.CC_STAT_AREA]  # 1번은 획의 바깥이다
    if len(areas) > 1 and np.sort(areas)[-2] >= HOLE * stroke.size:
        return 'O'
    rows, columns = np.nonzero(stroke)
    y, x = (2 * spots / max(length - 1, 1) - 1 for spots, length in zip((rows, columns), stroke.shape))
    far, turned = np.hypot(x, y), len(set((np.arctan2(y, x) // (np.pi / 18)).astype(int))) / 36
    if ((far > 0.7) & (far < 1.2)).mean() >= RING and turned >= TURN:
        return 'O'
    (down, _), (up, _) = (fit_line(rows, columns, slopes, size) for slopes in (range(20, 75, 5), range(110, 165, 5)))
    both = down & up
    if (down | up).mean() < CROSS or not both.any():
        return None
    arms = [np.hypot(rows[line & side] - rows[both].mean(), columns[line & side] - columns[both].mean()).max(initial=0)
            for line in (down, up) for side in (rows < rows[both].mean(), rows > rows[both].mean())]
    return 'X' if min(arms) > 0.25 * size else None  # 네 팔이 모두 뻗어 있어야 한다


def find_sign(shot, config):
    """문제 사진 하나에서 괄호보다 크게 그린 표시를 찾는다. 'O'나 'X'이고, 큰 획이 없으면 '', 있는데 모양을 알 수 없으면 None이다."""
    digit, (_, y0, x1, y1) = shot.digit, shot.box
    left, top = int(shot.mark[2] + 0.5 * digit), max(int(y0 - ROOM * digit), 0)
    dark = measure_dark(shot.photo[top:int(y1 + ROOM * digit), left:int(x1 + ROOM * digit)])
    if not (dark > 0.1).any():
        return ''
    ink = (dark > max(0.3 * np.percentile(dark[dark > 0.1], 80), 0.06)).astype(np.uint8)
    _, label, stats, _ = cv2.connectedComponentsWithStats(ink)
    signs, (high, broad, most) = [], (size * digit for size in config['sign_size'])
    for index, (x, y, wide, tall, _) in enumerate(stats[1:], 1):
        inside = left + x + wide / 2 < x1 and y0 < top + y + tall / 2 < y1 and y + tall < len(ink)  # 칸 밖에 있는 것은 책상이나 다른 문제에 쓴 것이다
        if inside and tall >= high and wide >= broad and max(tall, wide) <= most:
            signs.append(read_shape(label[y:y + tall, x:x + wide] == index))
    return '' if not signs else signs[0] if len(set(signs)) == 1 else None


def read_sign(shots, config):
    """같은 문제를 찍은 사진들에서 크게 그린 표시를 읽는다. 'O'나 'X'이고, 큰 표시가 없으면 '', 정하지 못하면 None이다.

    흐린 사진에서는 인쇄된 분수와 글자가 붙어 큰 획처럼 보인다. 그래서 사진의 절반이 넘게 보여야 표시가 있는 것으로 본다.
    """
    signs = [find_sign(shot, config) for shot in shots if shot.mark and shot.photo is not None]
    seen, known = [sign for sign in signs if sign != ''], Counter(sign for sign in signs if sign)
    if 2 * len(seen) <= len(signs):
        return ''
    sign, count = known.most_common(1)[0] if known else (None, 0)
    return sign if count >= config['read_photos'] and count >= config['sign_share'] * len(seen) and len(known) == 1 else None
