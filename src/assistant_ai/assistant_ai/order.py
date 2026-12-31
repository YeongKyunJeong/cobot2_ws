"""'다음 ○ 안에 >, < 중 알맞은 것을 써넣으시오' 문제에서 칸에 쓴 부등호를 읽고, 두 수를 계산해 맞는 부등호를 구한다. ROS와 OCR 모델을 직접 부르지 않는다.

글자를 읽는 모델은 동그라미 안의 '>'를 '≥'로 읽기도 하고(동그라미의 아랫선이 붙는다), 네모 안의 글씨는 빈칸으로 읽기도 한다.
그래서 부등호는 두 획이 어느 쪽으로 벌어졌는지를 직접 재고, 모델에게는 칸 안을 지운 사진에서 두 수만 읽힌다.
글씨가 칸보다 크면 칸, 글씨, 옆의 숫자가 한 덩어리로 이어지므로, 칸은 덩어리가 아니라 테두리의 모양으로 찾는다.
"""
import re
from collections import Counter, namedtuple
from functools import lru_cache
from math import lcm

import cv2
import numpy as np

from assistant_ai.boxes import Box, empty_boxes, wipe_ink
from assistant_ai.equation import measure
from assistant_ai.marking import measure_dark
from assistant_ai.problems import find_ink
from assistant_ai.reading import add_particle
from assistant_ai.vote import UNREAD, Reading, pick_shots, tidy

BOX = '□'
SIDE = 20  # 칸을 찾을 때는 번호의 높이가 이만큼(픽셀)이 되게 사진을 맞춘다
# 인쇄된 칸. circle은 동그라미인지, x와 y는 가운데, wide와 tall은 폭과 높이의 절반이다. 크기를 맞춘 사진의 픽셀이다
Frame = namedtuple('Frame', 'circle x y wide tall')
NAMES = ((r'\\g(?:eq|e|t)(?:slant)?(?![a-z])|&gt;|[≥≧＞]', '>'), (r'\\l(?:eq|e|t)(?:slant)?(?![a-z])|&lt;|[≤≦＜]', '<'), (r'\\bigcirc|\\circ|[☐○◯〇]', BOX))  # 부등호와 빈칸이 읽히는 여러 이름


def split_order(text):
    """tidy한 글을 (왼쪽 글, 부등호, 오른쪽 글)로 나눈다. 칸이 비었으면 부호가 빈 글이다. 칸이 하나이고 양쪽이 수인 글이 아니면 None이다."""
    text = re.sub(r'\s', '', text)
    for pattern, sign in NAMES:
        text = re.sub(pattern, sign, text)
    found = re.fullmatch(rf'([^<>=]+?)\(?([<>=]|{BOX})\)?([^<>={BOX}]+)', text)
    if not found:
        return None
    left, right = (re.sub(r'^[1lI|]([+-][\d./]+)[1lI|]$', r'|\1|', side) for side in found.group(1, 3))  # |-8|의 절댓값 기호는 1로도 읽힌다
    try:
        return measure(left) is not None and measure(right) is not None and (left, found[2].replace(BOX, ''), right)
    except (ValueError, ZeroDivisionError, IndexError):
        return None


def find_order(text):
    """칸에 들어갈 부등호를 구한다. text는 '-7□-2'처럼 칸이 하나 있는 글이다."""
    left, _, right = split_order(text)
    return '=' if measure(left) == measure(right) else '<' if measure(left) < measure(right) else '>'


def explain_order(text):
    """두 수의 크기를 견주는 풀이를 (답, 해설 문장들, 보드 줄)로 반환한다. 답은 칸에 들어갈 부등호다. '-|3|'처럼 절댓값에 다른 것이 붙은 수면 ValueError다."""
    left, _, right = split_order(text)
    one, two, sign, steps, lines = measure(left), measure(right), find_order(text), [], []
    for side, value in ((left, one), (right, two)):
        if '|' in side:
            inside = re.fullmatch(r'\|([^|]+)\|', side)
            if not inside:
                raise ValueError('절댓값에 다른 것이 붙은 수')
            steps.append(f'{inside[1]}의 절댓값은 {value}입니다.')
    if one * two < 0:
        steps.append('양수는 음수보다 항상 큽니다.')
    elif one * two == 0 and one != two:
        steps.append(f'0은 {"양수보다 작습니다" if max(one, two) > 0 else "음수보다 큽니다"}.')
    elif one != two:
        base = lcm(one.denominator, two.denominator)
        shown = [str(abs(value)) if '|' in side else side.lstrip('+-') for side, value in ((left, one), (right, two))]
        if any('/' in side for side in shown):  # 분모를 같게 하거나 소수를 분수로 고쳐야 견줄 수 있다
            shown = [f'{abs(value) * base}/{base}' for value in (one, two)]
            lines.append(f'{"-" * (one < 0)}{shown[0]}{sign}{"-" * (two < 0)}{shown[1]}')
        if one < 0 or lines:
            steps.append(f'{"분모를 같게 고치면 " if lines else ""}두 {"수의 절댓값은" if one < 0 else "수는"} {add_particle(shown[0], "과", "와")} {shown[1]}입니다.')
        steps.append(f'{"음수" if one < 0 else "양수"}끼리는 절댓값이 큰 수가 더 {"작습니다" if one < 0 else "큽니다"}.')
    steps.append('따라서 두 수는 같고, 칸에는 등호를 씁니다.' if sign == '=' else f'따라서 왼쪽 수가 더 {"작고" if sign == "<" else "크고"}, 부등호는 큰 수 쪽이 벌어지게 씁니다.')
    lines.append(f'{one if "|" in left else left}{sign}{two if "|" in right else right}')
    return sign, steps, lines


@lru_cache(maxsize=None)
def trace_frame(circle, wide, tall):
    """테두리를 따라 평균을 내는 틀과, 그 안쪽과 바깥쪽(4픽셀 떨어진 곳)을 따라 평균을 내는 틀을 반환한다."""
    size = max(wide, tall) + 7
    y, x = np.mgrid[-size:size + 1, -size:size + 1]
    far = np.hypot(x, y) - wide if circle else np.maximum(np.abs(x) - wide, np.abs(y) - tall)
    line, inner, outer = ((np.abs(far - shift) <= 0.8).astype(np.float32) for shift in (0, -4, 4))
    return line / line.sum(), 0.5 * (inner / inner.sum() + outer / outer.sum())


def find_frame(ink, config):
    """글씨 픽셀이 참인 사진(번호 높이 SIDE)에서 칸의 테두리를 찾아 (뚜렷한 정도, Frame)을 반환한다. 못 찾으면 (0, None)이다.

    테두리를 따라서는 끊기지 않고 그 안팎은 대부분 빈 곳을 찾는다. 획이 테두리를 넘어도 넘는 곳은 몇 군데뿐이라 찾을 수 있다. 크기를 두 픽셀씩 바꿔 찾은 뒤 다듬는다.
    """
    raw = ink.astype(np.float32)
    near, (low, high) = cv2.GaussianBlur(raw, (0, 0), 1.2), (round(part * SIDE / 2) for part in config['order_box'])

    def score(circle, wide, tall):
        """이 크기의 테두리와 가장 닮은 곳의 (닮은 정도, Frame)이다."""
        line, beside = trace_frame(circle, wide, tall)
        cover = cv2.filter2D(near, -1, line, borderType=cv2.BORDER_CONSTANT)
        points = np.where(cover < config['order_cover'], 0, cover - cv2.filter2D(raw, -1, beside, borderType=cv2.BORDER_CONSTANT))
        y, x = np.unravel_index(points.argmax(), points.shape)
        return float(points[y, x]), Frame(circle, int(x), int(y), wide, tall)

    def fits(wide, tall):
        """칸이 될 수 있는 크기인지 본다. 정사각형에 가까운 것만 찾는다."""
        return low <= min(wide, tall) and max(wide, tall) <= min(high, 1.3 * min(wide, tall))
    sides = range(low, high + 1, 2)
    best = max([score(True, side, side) for side in sides] + [score(False, wide, tall) for wide in sides for tall in sides if fits(wide, tall)])
    _, (circle, _, _, wide, tall) = best
    around = [(wide + more, tall + taller) for more in (-1, 0, 1) for taller in (-1, 0, 1) if not circle or more == taller]
    best = max([best] + [score(circle, *size) for size in around if fits(*size)])
    return best if best[0] >= config['order_frame'] else (0, None)


def fit_sign(x, y, tips):
    """획의 점들을 '<'처럼 오른쪽으로 벌어진 두 직선과 '>'처럼 왼쪽으로 벌어진 두 직선에 각각 맞추어 [(평균 거리(픽셀), 꼭짓점의 높이, 기울기, 절편)] 둘을 반환한다.

    두 획은 꼭짓점의 높이에서 위아래로 멀어진다. 꼭짓점의 높이를 tips로 바꿔 가며, 멀어진 거리와 x를 직선에 맞춘다. 한쪽 획이 테두리에 가려져도 잴 수 있다.
    """
    best = [(np.inf, 0, 0, 0)] * 2
    for tip in tips:
        away = np.abs(y - tip)
        slope = ((x - x.mean()) * away).sum() / max(((x - x.mean()) ** 2).sum(), 1e-6)
        base = away.mean() - slope * x.mean()
        if abs(slope) >= 0.15:  # 등호나 가로획은 어느 쪽으로도 벌어지지 않는다
            best[int(slope < 0)] = min(best[int(slope < 0)], (np.abs(away - base - slope * x).mean() / np.hypot(1, slope), tip, slope, base))
    return best


def look_order(image, digit, config):
    """인쇄된 동그라미나 네모 칸의 자리(boxes.Box), 칸에 쓴 부등호, 테두리에 걸치거나 칸 밖으로 넘친 획을 반환한다. 칸을 못 찾았으면 (None, None, None)이다.

    부등호는 비었으면 빈 글, 부등호로 보이지 않으면 None이다. 넘친 획은 사진과 크기가 같은 참/거짓 배열이다.
    """
    size, reach = SIDE / digit, config['order_line'] * SIDE

    def shrink(mask):
        """번호의 높이가 SIDE가 되게 크기를 맞춘다."""
        return cv2.resize(mask.astype(np.float32), None, fx=size, fy=size, interpolation=cv2.INTER_AREA) > 0.3

    def grow(mask):
        """원래 사진의 크기로 되돌린다."""
        return cv2.resize(mask.astype(np.uint8), image.shape[1::-1], interpolation=cv2.INTER_NEAREST) > 0
    ink = shrink(find_ink(image, config))
    _, frame = max(find_frame(ink, config), find_frame(shrink(measure_dark(image) > config['box_dark']), config), key=lambda found: found[0])  # 테두리는 글씨보다 연할 때가 많다
    if not frame:
        return None, None, None
    circle, x, y, wide, tall = frame
    rows, columns = np.mgrid[:ink.shape[0], :ink.shape[1]]
    across, down = np.abs(columns - x), np.abs(rows - y)
    far = np.hypot(across, down) - wide if circle else np.maximum(across - wide, down - tall)
    box = Box(*(round(spot / size) for spot in (x - wide, y - tall, x + wide, y + tall)))
    inside, outside = ink & (far < -reach), (ink & (far > reach)).astype(np.uint8)
    _, label = cv2.connectedComponents(outside)
    outside = np.isin(label, np.setdiff1d(label[(outside > 0) & (far <= reach + 2)], 0))  # 테두리에 닿은 획만 칸에서 넘친 것이다
    spill, edge = outside & (across <= 1.35 * wide) & (down <= 2.4 * tall), ink & (np.abs(far) <= reach + 1)
    share = inside.sum() / (far < -reach).sum()
    if share < config['order_ink'][0]:
        return box, None if spill.sum() > SIDE else '', grow(spill | edge)
    spots = np.nonzero(inside | spill & (across <= 1.1 * wide))
    if share > config['order_ink'][1] or np.ptp(spots[1]) < 0.45 * wide:
        return box, None, grow(spill | edge)
    drawn, tips = [spot.astype(float) for spot in spots[::-1]], np.arange(y - 0.45 * tall, y + 0.45 * tall + 1)
    fits = fit_sign(*drawn, tips)
    (miss, _, slope, _), other = min(fits), max(fits)[0]
    # 옆의 숫자에 닿은 획은 꼭짓점을 지나지 않은 직선 위에 있는 것만 넘친 것으로 본다. 획이 휘므로 칸의 왼쪽과 오른쪽에서 직선을 따로 맞춘다
    for half in (-1, 1):
        part = (drawn[0] - x) * half > 0
        _, tip, lean, base = fit_sign(drawn[0][part], drawn[1][part], tips)[int(slope < 0)] if part.sum() > SIDE / 2 else (0, 0, 0, 0)
        opened = base + lean * columns
        spill |= outside & ((columns - x) * half > 0) & (across <= 2.8 * wide) & (opened > 0) & (np.abs(np.abs(rows - tip) - opened) <= 0.1 * SIDE * np.hypot(1, lean))
    rest = cv2.morphologyEx((ink & (far > reach) & ~spill).astype(np.uint8), cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8)) > 0  # 넘친 획이 가로지른 숫자의 획은 남긴다
    spill &= ~rest
    sure = miss <= config['order_miss'] * SIDE and other >= config['order_sure'] * miss
    return box, ('<' if slope > 0 else '>') if sure else None, grow(spill | edge)


def read_order(shots, number, read, config):
    """같은 문제를 찍은 사진들을 읽어 Reading을 반환한다. text는 '-7□-2', answer는 칸에 쓴 부등호('' 이면 안 풂)다. read는 vote.read_shots와 같다.

    두 수는 칸 안을 지운 사진에서 읽는다. 글씨가 있으면 분수 '5/4'를 5로 읽기도 하기 때문이다. 두 수가 같게 읽힌 사진끼리만 부등호를 견준다.
    틀린 답으로 보이면 지우지 않은 사진도 읽는다. 부등호가 거꾸로 읽히거나, 읽은 수대로면 맞는 답인 사진이 하나라도 있으면 정하지 않는다.
    칸이 비었는지는 획만 보고 정하므로, 수를 못 읽은 사진도 센다.
    """
    picked, looks, seen, pairs = pick_shots(shots, config)[:config['max_photos']], [], [], []
    for shot in picked:
        box, drawn, spilled = look_order(shot.image, shot.digit, config)
        found = split_order(tidy(read(empty_boxes(wipe_ink(shot.image, spilled, shot.digit), [box], shot.digit) if box else shot.image, shot.digit), number))
        looks.append(drawn if box else found and found[1] or None)
        if not found:
            continue
        left, _, right = found
        seen.append(((measure(left), measure(right)), looks[-1]))
        pairs.append((f'{left}{BOX}{right}', seen[-1][1]))
        key, count = Counter(sides for sides, _ in seen).most_common(1)[0]
        text, signs = pairs[[sides for sides, _ in seen].index(key)][0], [sign for sides, sign in seen if sides == key]
        written = {sign for sign in signs if sign}
        if count < config['read_photos'] or count <= len(seen) / 2 or len(written) != 1 or sum(map(bool, signs)) < 2:
            continue
        answer = written.pop()
        if answer != find_order(text):
            again = [split_order(tidy(read(shot.image, shot.digit), number)) for shot in picked[:config['read_photos']]]
            others = [(f'{one[0]}{BOX}{one[2]}', one[1]) for one in again if one]
            if any(sign not in ('', answer) or find_order(other) == answer for other, sign in [*others, *((other, answer) for other, _ in pairs)]):
                return Reading(text, None, UNREAD, pairs)
        return Reading(text, answer, '', pairs)
    if seen and looks.count('') >= config['blank_photos'] and looks.count('') > len(looks) / 2 and not any(looks):
        return Reading(text, '', '', pairs)
    return Reading(text if seen else '', None, UNREAD, pairs)
