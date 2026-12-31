"""문제 사진에서 답을 적는 네모 칸(□)을 찾고, 칸 안에 쓴 글씨만 떼어 낸다. ROS와 OCR 모델을 부르지 않는다.

글씨가 칸의 테두리를 넘어가면 글자를 읽는 모델이 6을 7로 읽고(130쪽 01번), 왼쪽 테두리에 걸친 음의 부호는 놓친다.
그래서 테두리 선만 지우고 끊긴 획을 이은 사진을 따로 만들고, 맨 앞의 가로획은 길이를 재어 부호인지 알 수 있게 한다.
"""
from collections import namedtuple

import cv2
import numpy as np

from assistant_ai.marking import measure_dark

Box = namedtuple('Box', 'x0 y0 x1 y1')  # 네 변의 선이 지나는 곳(픽셀)
# picture는 흰 종이 가운데에 놓은 글씨 사진(쓴 것이 없으면 None), dash는 맨 앞 가로획의 길이(번호 높이의 배),
# front는 칸의 왼쪽 바깥이 칸 안의 글씨에 견주어 얼마나 진한지다. 인쇄된 등호만 있으면 글씨보다 흐리다
# photo는 칸 안쪽과 넘친 획만 사진 그대로 두고 테두리와 옆의 인쇄된 글을 종이색으로 덮은 사진, full은 칸 밖에 이어서 쓴 숫자가 인쇄된 글자와 겹쳐 빠졌을 수 있는지다
Writing = namedtuple('Writing', 'picture dash front photo full', defaults=[False])
DIGIT, SCALE = 21, 4  # 떼어 낸 글씨는 번호의 높이를 21픽셀로 맞추고 네 배로 키워서 다룬다
OPEN, OPENS = 0.35, 2.6  # 칸의 바깥이 선보다 밝은 곳의 몫. 앞은 변마다, 뒤는 네 변을 더한 값이 이만큼 되어야 한다
BESIDE = 0.33  # 칸의 오른쪽으로 번호 높이의 0.33배보다 멀리 이어진 글씨에는 인쇄된 글자가 붙어 있다. 칸과 다음 글자의 사이는 0.1배쯤이다
LOOSE = 0.7  # 칸의 오른쪽이 빈 종이면 앞 숫자에서 이만큼까지 떨어진 숫자도 이어서 쓴 것으로 본다. '-12'를 크게 쓰면 1과 2가 번호 높이의 0.4배쯤 벌어진다
PALE, REACH = 0.35, 0.15  # 글씨로 보는 진하기의 0.35배까지 옅은 획도, 진한 획에서 번호 높이의 0.15배 안에 이어져 있으면 모델에게 보여 준다
FAINT = 0.7  # 가장 연한 변의 진하기의 0.7배보다 연한 봉우리는 테두리가 아니라 종이의 얼룩이다
JOINED = 5.6  # 겹친 네모에서 하나를 고를 때, 네 변이 이어진 정도(0~4)를 넓이(번호 높이의 제곱의 배)보다 얼마나 무겁게 보는지


def add_up(flags, axis):
    """줄을 따라 참인 픽셀을 차례로 더한 배열을 반환한다. 두 자리의 값을 빼면 그 사이에 몇 픽셀이 참인지 바로 안다."""
    return np.pad(np.cumsum(flags, axis=axis, dtype=np.float32), ((1, 0), (0, 0)) if axis == 0 else ((0, 0), (1, 0)))


def pair_sides(lefts, rights, narrow, wide):
    """같은 줄에 있고 사이가 narrow~wide픽셀인 왼쪽 변과 오른쪽 변의 짝을 모두 찾아 (줄, 왼쪽, 오른쪽) 배열로 반환한다."""
    size = lefts.shape[1]
    starts, ends = np.flatnonzero(lefts), np.flatnonzero(rights)
    first = np.searchsorted(ends, starts + narrow)
    last = np.searchsorted(ends, np.minimum(starts + wide, (starts // size + 1) * size - 1), 'right')
    count = np.maximum(last - first, 0)
    order = np.arange(count.sum()) - np.repeat(np.cumsum(count) - count, count)
    start, end = np.repeat(starts, count), ends[np.repeat(first, count) + order]
    return start // size, start % size, end % size


def find_boxes(image, digit, start, config):
    """문제 사진에서 네모 칸을 찾아 읽는 순서대로 Box 목록을 반환한다. digit은 문제 번호의 높이, start는 번호의 오른쪽 끝(픽셀)이다.

    네 변에 가는 선이 모두 이어지고 그 바깥이 선보다 밝은 곳이다. 칸보다 크게 쓴 획이 변을 덮으면 바깥도 어두우므로, 변의 일부만 밝아도 된다.
    글자의 획이나 말풍선, 캐릭터가 우연히 네모를 이루기도 하므로 선이 글씨만큼 진하거나 안쪽 종이가 어두운 것은 뺀다.
    겹친 것은 끊긴 곳이 적고 큰 것만 남긴다. 숫자의 획으로 이루어진 가짜 네모는 진하지만 어딘가 끊겨 있다.
    """
    dark = measure_dark(image)
    if not (dark > 0.1).any():
        return []
    text, (height, width) = float(np.percentile(dark[dark > 0.1], 80)), dark.shape
    limit, cover, step = config['box_dark'], config['box_cover'], max(int(round(0.18 * digit)), 3)
    flat, steep, near = (cv2.dilate(dark, np.ones(size)) for size in ((3, 1), (1, 3), (3, 3)))  # 선이 한 픽셀쯤 휘어도 이어진 것으로 본다

    def fades(layer, down, across):
        """선에서 (down, across)만큼 바깥으로 나간 자리가 선보다 밝은지 자리마다 본다."""
        moved = cv2.warpAffine(dark, np.float32([[1, 0, -across], [0, 1, -down]]), (width, height), borderMode=cv2.BORDER_REPLICATE)
        return layer - moved > config['box_edge']

    rows, columns = add_up(flat > limit, 1), add_up(steep > limit, 0)
    above, below = add_up(fades(flat, -step, 0), 1), add_up(fades(flat, step, 0), 1)
    before, after = add_up(fades(steep, 0, -step), 0), add_up(fades(steep, 0, step), 0)
    stained = cv2.integral((dark > config['box_paper']).astype(np.uint8))
    found, (low, high), (narrow, wide) = [], config['box_height'], (int(round(size * digit)) for size in config['box_width'])
    for tall in range(int(low * digit), int(high * digit) + 1):
        lined, room = columns[tall + 1:] - columns[:-tall - 1] >= cover * (tall + 1), OPEN * (tall + 1)
        lefts, rights = (lined & (side[tall + 1:] - side[:-tall - 1] >= room) for side in (before, after))
        lefts[:, :int(start)] = False
        top, left, right = pair_sides(lefts, rights, narrow, wide)

        def across(layer, row):
            """그 줄의 왼쪽 변부터 오른쪽 변까지의 평균이다. 참과 거짓을 더한 배열이면 참인 픽셀의 비율이다."""
            return (layer[row, right + 1] - layer[row, left]) / (right + 1 - left)

        for layer, down, least in ((rows, 0, cover), (rows, tall, cover), (above, 0, OPEN), (below, tall, OPEN)):
            good = across(layer, top + down) >= least
            top, left, right = top[good], left[good], right[good]
        foot = top + tall
        clear = across(above, top) + across(below, foot) + (before[foot + 1, left] - before[top, left] + after[foot + 1, right] - after[top, right]) / (tall + 1)
        joined = across(rows, top) + across(rows, foot) + (columns[foot + 1, left] - columns[top, left] + columns[foot + 1, right] - columns[top, right]) / (tall + 1)
        inner = stained[foot - 1, right - 1] - stained[top + 2, right - 1] - stained[foot - 1, left + 2] + stained[top + 2, left + 2]
        good = (np.min([near[row, side] for row in (top, foot) for side in (left, right)], axis=0) > limit) & (clear >= OPENS)
        good &= inner <= 0.75 * (tall - 3) * (right - left - 3)  # 칸 안은 대부분 빈 종이다
        found.append(np.column_stack([left, top, right, foot, (right - left) * tall / digit ** 2 + JOINED * joined])[good])
    found, kept = np.concatenate(found), []
    found = found[np.argsort(-found[:, 4], kind='stable')]
    while len(found):
        x0, y0, x1, y1 = found[0, :4].astype(int)
        lines = [np.percentile(line, 30) for line in (flat[y0, x0:x1 + 1], flat[y1, x0:x1 + 1], steep[y0:y1 + 1, x0], steep[y0:y1 + 1, x1])]  # 획이 덮지 않은 곳의 진하기
        if np.median(lines) > config['box_thin'] * text or max(lines) > 5 * min(lines):
            found = found[1:]
            continue
        kept.append(Box(int(x0), int(y0), int(x1), int(y1)))
        shared = [np.minimum(found[:, far], found[0, far]) - np.maximum(found[:, close], found[0, close]) for close, far in ((0, 2), (1, 3))]
        beside = shared[0] < 0.25 * np.minimum(found[:, 2] - found[:, 0], x1 - x0)
        found = found[beside | (shared[1] < 0.25 * np.minimum(found[:, 3] - found[:, 1], y1 - y0))]
    return sort_boxes(kept, digit)


def split_rows(boxes, digit):
    """칸을 줄마다 나누어 위에서 아래로, 한 줄은 왼쪽부터 놓는다. 가운데 높이의 차이가 번호 높이의 0.6배보다 작으면 같은 줄이다."""
    rest, rows = sorted(boxes, key=lambda box: box.y0 + box.y1), []
    while rest:
        rows.append(sorted(box for box in rest if abs(box.y0 + box.y1 - rest[0].y0 - rest[0].y1) < 1.2 * digit))
        rest = [box for box in rest if box not in rows[-1]]
    return rows


def sort_boxes(boxes, digit):
    """칸을 읽는 순서로 놓는다."""
    return [box for row in split_rows(boxes, digit) for box in row]


def gather_boxes(found, digit):
    """같은 자리를 찍은 사진들에서 찾은 Box 목록들을 하나로 모은다. 겹치는 것끼리는 가운데 값을 쓰고, 한 사진에서만 찾은 칸도 넣는다."""
    groups = []
    for box in (box for boxes in found for box in boxes):
        same = [group for group in groups if all(
            min(box[far], group[0][far]) - max(box[near], group[0][near]) > 0.25 * min(box[far] - box[near], group[0][far] - group[0][near]) for near, far in ((0, 2), (1, 3)))]
        same[0].append(box) if same else groups.append([box])
    middles = [np.median(group, axis=0) for group in groups]
    return sort_boxes([Box(*(int(round(side)) for side in middle)) for middle in middles], digit)


def empty_boxes(image, boxes, digit, lined=None, margin=None):
    """칸 안에 쓴 글씨를 지우고 빈 네모를 다시 그린 사진을 반환한다. 이 사진을 읽으면 인쇄된 글과 □의 자리만 남는다.

    lined를 주면 그 칸들만 네모를 그리고 나머지는 종이색으로 가린다. margin은 테두리 밖으로 몇 픽셀까지 지우는지다.
    """
    clean, edge, papers = image.copy(), max(int(0.12 * digit), 2), []
    margin = edge if margin is None else margin
    for x0, y0, x1, y1 in boxes:
        around = image[max(y0 - 3 * edge, 0):y1 + 3 * edge, max(x0 - 3 * edge, 0):x1 + 3 * edge].reshape(-1, 3)
        papers.append(np.percentile(around, 75, axis=0))
        cv2.rectangle(clean, (x0 - margin, y0 - margin), (x1 + margin, y1 + margin), papers[-1].tolist(), -1)
    for box, paper in zip(boxes, papers):  # 다 가린 뒤에 그린다. 아랫줄의 칸을 가리다가 윗줄 네모의 밑변을 덮으면 ⊆로 읽힌다
        if lined is None or box in lined:
            cv2.rectangle(clean, box[:2], box[2:], (0.45 * paper).tolist(), 1)
    return clean


def find_peaks(profile, spot, reach):
    """어림한 자리 spot의 앞뒤 reach 안에서 테두리일 수 있는 진한 봉우리의 자리들을 찾는다. 종이의 얼룩뿐이면 가장 진한 줄이다(테두리가 끝에 걸린 것이다)."""
    start = max(spot - reach, 0)
    part = profile[start:spot + reach + 1]
    return [start + index for index in range(1, len(part) - 1) if part[index - 1] <= part[index] > part[index + 1] and part[index] > 0.25 * part.max()] or [start + int(part.argmax())]


def find_band(profile, peak, spot, reach):
    """봉우리 peak에 있는 테두리 선이 번진 줄까지 넣어 범위(시작, 끝)를 정한다. spot과 reach는 find_peaks와 같다."""
    first = last = peak
    while first > max(spot - reach, 0) and profile[first - 1] > 0.35 * profile[peak]:
        first -= 1
    while last < min(spot + reach, len(profile) - 1) and profile[last + 1] > 0.35 * profile[peak]:
        last += 1
    return max(first - 1, 0), last + 2


def wipe_border(part, x0, y0, x1, y1, reach):
    """크게 편 칸에서 테두리 선을 지운 배열과, 테두리 안쪽의 (x0, y0, x1, y1)을 반환한다. 선에 겹친 획은 선 양옆의 진하기로 잇는다. reach는 find_peaks와 같다.

    획을 겹쳐 쓴 변은 진하게만 된다. 그래서 가장 연한 변을 테두리의 진하기로 보고 그만큼만 뺀다.
    테두리 옆에 분수의 가로선이나 글자의 획이 나란히 있으면 봉우리가 둘이다. 그중 연한 것이 테두리다. 진한 것을 고르면 진짜 테두리가 글씨로 남는다.
    """
    clean, wiped = part.copy(), []
    level, upright = np.percentile(part[:, x0 + SCALE:x1 - SCALE], 35, axis=1), np.percentile(part[y0 + SCALE:y1 - SCALE], 35, axis=0)
    sides = [(profile, spot, find_peaks(profile, spot, reach)) for profile, spot in ((level, y0), (level, y1), (upright, x0), (upright, x1))]
    usual = min(profile[peaks].max() for profile, _, peaks in sides)
    bands = [find_band(profile, min(peaks, key=lambda peak: (profile[peak] < FAINT * usual, profile[peak])), spot, reach) for profile, spot, peaks in sides]
    usual = 1.4 * min(profile[first:last].max() for (profile, *_), (first, last) in zip(sides, bands))
    for layer, profile, (first, last) in zip((part, part, part.T, part.T), (level, level, upright, upright), bands):
        beside = np.minimum(layer[max(first - 2, 0)], layer[min(last + 1, len(layer) - 1)])
        wiped.append(np.maximum(layer[first:last] - np.minimum(profile[first:last], usual)[:, None], beside))
    (top, high), (low, bottom), (left, inner), (outer, right) = bands
    clean[top:high], clean[low:bottom] = wiped[0], wiped[1]
    rows = slice(y0 - reach, y1 + reach)
    clean[rows, left:inner], clean[rows, outer:right] = wiped[2].T[rows], wiped[3].T[rows]
    for first, last in bands[2:]:
        clean[top:high, first:last] = clean[low:bottom, first:last] = 0  # 모서리는 두 선이 겹쳐 진하다
    clean = np.where(part > 1.6 * usual, part, clean)  # 선보다 훨씬 진한 곳은 선에 겹쳐 쓴 획이다
    return np.clip(clean, 0, 1), (inner, high, outer, low)


def find_ink(clean, inside, share=1.0):
    """글씨만큼 진한 곳이 참인 배열을 반환한다. share를 1보다 작게 주면 그만큼 옅은 획까지 참이다."""
    x0, y0, x1, y1 = inside
    return cv2.GaussianBlur(clean, (0, 0), 0.35 * SCALE) > share * max(0.35 * np.percentile(clean[y0:y1, x0:x1], 99), 0.09)


def keep_inside(clean, inside, free=False):
    """칸에 쓴 글씨 덩어리만 참인 배열을 반환한다. 위아래 줄의 글씨와 티끌은 뺀다. free는 칸의 오른쪽이 빈 종이인지다.

    칸보다 크게 쓴 숫자는 획이 칸의 둘레에 있어 칸 안에는 거의 없다. 그래서 칸 안에 든 몫이 적어도, 가로로 칸에 걸치고 가운데 높이가 칸 안이면 남긴다.
    티끌만큼 작아도 옆으로 납작한 것은 음의 부호일 수 있어 남긴다. 크게 쓴 부호는 칸의 아래로 조금 벗어나기도 한다.
    오른쪽에 인쇄된 글과 이어진 덩어리는 삐져나온 획만큼만 남긴다. 오른쪽이 빈 종이면 '-40'의 0처럼 칸 밖에 이어서 쓴 숫자까지 남긴다.
    칸 밖에만 있고 칸만큼 긴 가로줄은 부호가 아니라 분수의 가로선이나 답을 적는 밑줄이다.
    """
    x0, y0, x1, y1 = inside
    size, room = DIGIT * SCALE, 0.3 * (y1 - y0)
    count, label, stats, _ = cv2.connectedComponentsWithStats(find_ink(clean, inside).astype(np.uint8))
    left, top, wide, tall, area = stats.T
    within = np.bincount(label[y0:y1, x0:x1].ravel(), minlength=count)
    flat = (wide >= 0.12 * size) & (wide >= 2 * tall)
    middle, over = top + tall / 2, np.minimum(left + wide, x1) - np.maximum(left, x0)
    level = (middle > y0 - room * flat) & (middle < y1 + room * flat) & (flat | (tall >= 0.5 * (y1 - y0))) & ~(flat & (within == 0) & (wide >= 0.9 * (x1 - x0)))
    good = ((within >= 0.2 * area) | level & (over >= 0.12 * wide)) & ((area >= 0.012 * size ** 2) | flat)
    good[0] = False
    if good.any() and flat[good].all():  # 부호만 남았으면 숫자를 칸의 오른쪽 바깥에 쓴 것이다. 바로 옆의 것 하나를 더한다
        beside = np.flatnonzero(level & ~flat & (left > x0) & (left < x1 + 0.3 * size))
        good[beside[np.argsort(left[beside])][:1]] = True
    for index in np.argsort(left) if free and good.any() else ():
        good[index] |= level[index] and tall[index] < 1.7 * (y1 - y0) and x0 < left[index] < (left + wide)[good].max() + LOOSE * size
    kept = good[label]
    if kept[:, -SCALE:].any() and not free:
        kept[:, x1 + int(0.3 * size):] = False
    return kept


def join_pale(clean, ink, inside):
    """진한 획 ink에 이어진 옅은 획을 더해 반환한다. 테두리와 겹친 획은 선을 지우면 옅어져서, 6의 고리가 끊기고 b나 t로 읽힌다."""
    pale, joined = find_ink(clean, inside, PALE), ink
    pale[:, :inside[0]] = False  # 왼쪽 바깥에는 인쇄된 등호가 있다
    for _ in range(int(REACH * DIGIT * SCALE)):
        joined = (cv2.dilate(joined.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0) & pale | ink
    return joined


def measure_dash(ink):
    """맨 앞에 있는 음의 부호의 길이(번호 높이의 배)를 잰다. 앞에서부터 가로획 하나만 있는 세로줄이 같은 높이로 이어진 만큼이다.

    7의 윗획이나 2의 아랫획도 앞으로 나와 있다. 부호는 뒤에 오는 숫자의 가운데쯤에 있으므로 높이가 맞지 않으면 0이다.
    """
    columns = np.flatnonzero(ink.any(axis=0))
    run, levels = 0, []
    for column in ink.T[columns[0]:]:
        spots = np.flatnonzero(column)
        if not spots.size or spots[-1] - spots[0] >= 0.27 * DIGIT * SCALE or levels and abs(spots[[0, -1]].mean() - levels[0]) > 0.22 * DIGIT * SCALE:
            break
        levels.append(spots[[0, -1]].mean())
        run += 1
    rest = np.flatnonzero(ink[:, columns[0] + run:].any(axis=1))
    if not run or not rest.size or not 0.2 <= (np.mean(levels) - rest[0]) / max(rest[-1] - rest[0], 1) <= 0.9:
        return 0
    return run / (DIGIT * SCALE)


def wipe_equal(clean, edge):
    """왼쪽 테두리(edge) 바깥에 인쇄된 등호나 부호를 지운다. 잘린 사진의 왼쪽 끝에 걸친 줄을, 두 줄이 함께 끝나거나 다른 획이 나타나는 곳까지 지운다.

    숫자나 음의 부호가 등호에 닿으면 한 덩어리가 되어 4가 -4로 보인다.
    """
    ink = clean[:, :edge] > 0.09
    count, label = cv2.connectedComponents(ink[:, :SCALE].any(axis=1).astype(np.uint8)[:, None])
    bars = [cv2.dilate((label[:, :1] == index).astype(np.uint8), np.ones((2 * SCALE + 1, 1)))[:, 0] > 0 for index in range(1, count)]
    if not bars:
        return clean
    lined = np.all([ink[bar].any(axis=0) for bar in bars], axis=0)  # 등호의 두 줄이 모두 있는 세로줄
    ends = np.flatnonzero(~lined) if count == 2 else np.flatnonzero(lined)[-1:] + SCALE
    rows = np.any(bars, axis=0)
    others = np.flatnonzero((ink & ~rows[:, None]).sum(axis=0) > SCALE)
    clean = clean.copy()
    clean[rows, :min([edge, *ends[:1], *others[:1]])] = 0
    return clean


def cut_front(ink, edge):
    """왼쪽 테두리(edge)를 넘어간 글씨에서 숫자가 아닌 것을 떼고, (글씨, 뗀 가로획의 길이)를 반환한다.

    넘어간 부분이 키가 크면 숫자의 획이므로 그대로 둔다. 납작하면 음의 부호다.
    """
    outside = ink[:, :edge]
    rows = np.flatnonzero(outside.any(axis=1))
    if not rows.size or rows[-1] - rows[0] >= 0.45 * DIGIT * SCALE:
        return ink, 0
    inside = ink.copy()
    inside[:, :edge] = False
    return inside, outside.any(axis=0).sum() / (DIGIT * SCALE)


def reach_box(box, rows, columns):
    """자리마다 칸에서 떨어진 거리(픽셀)를 반환한다. 칸 안은 음수다."""
    return np.maximum(np.maximum(box.x0 - columns, columns - box.x1), np.maximum(box.y0 - rows, rows - box.y1))


def find_unit(box, digit):
    """칸에 쓴 글씨를 잴 단위(픽셀)를 반환한다. 보통은 번호의 높이다. 지수 자리처럼 작은 칸에는 글씨도 작게 쓰므로 칸의 높이에 맞춰 줄인다."""
    tall = box.y1 - box.y0
    return digit if tall >= 0.7 * digit else tall / 0.85  # 보통 칸의 높이는 번호 높이의 0.85배쯤이다


def part_writing(dark, box, digit, others, free=False):
    """칸의 둘레를 크게 편 뒤 (테두리를 지운 배열, 칸에 쓴 글씨만 참인 배열, 테두리 안쪽의 (x0, y0, x1, y1), 사진의 자리를 편 자리로 옮기는 행렬)을 반환한다. free는 keep_inside와 같다."""
    full, digit = digit, find_unit(box, digit)
    grow, around = DIGIT / digit * SCALE, int(0.6 * DIGIT * SCALE)
    x1, y1 = around + int((box.x1 - box.x0) * grow), around + int((box.y1 - box.y0) * grow)
    place = np.float32([[grow, 0, around - box.x0 * grow], [0, grow, around - box.y0 * grow]])
    part = cv2.warpAffine(dark, place, (x1 + int((2.5 if free else 1.5) * around), y1 + around), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    clean, inside = wipe_border(part, around, around, x1, y1, int(1.9 * SCALE * full / digit))  # 작은 칸은 더 크게 폈으므로 자리의 어긋남도 그만큼 크다
    clean = wipe_equal(clean, inside[0])
    rows, columns = (spot / grow + start for spot, start in zip(np.mgrid[:clean.shape[0], :clean.shape[1]], (box.y0 - around / grow, box.x0 - around / grow)))
    for other in others:
        if other != box:
            clean[reach_box(other, rows, columns) < reach_box(box, rows, columns)] = 0
    return clean, keep_inside(clean, inside, free), inside, place


def wipe_ink(image, spilled, digit):
    """spilled(사진과 크기가 같은 참/거짓 배열)가 참인 획을 종이색으로 지운 사진을 반환한다."""
    paper = cv2.GaussianBlur(cv2.morphologyEx(image, cv2.MORPH_CLOSE, np.ones((digit, digit), np.uint8)), (0, 0), 0.5 * digit)
    cover = cv2.GaussianBlur(cv2.dilate(spilled.astype(np.float32), np.ones((5, 5))), (0, 0), 0.8)[..., None]
    return (image * (1 - cover) + paper * cover).astype(np.uint8)


def wipe_writing(image, boxes, digit):
    """칸에 쓴 글씨를 칸 밖으로 넘친 것까지 지운 사진을 반환한다. 테두리는 남는다. 넘친 글씨가 없으면 None이다.

    넘친 획에 붙은 인쇄된 글자까지 지워지기도 한다. 그래서 이것을 읽은 것은 지우지 않은 사진에서 읽은 것과 견주어야 한다.
    """
    dark, spilled, edge = measure_dark(image), np.zeros(image.shape[:2], bool), max(int(0.12 * digit), 2)
    for box in boxes:
        _, ink, _, place = part_writing(dark, box, digit, boxes)
        spilled |= cv2.warpAffine(ink.astype(np.uint8), place, image.shape[1::-1], flags=cv2.INTER_NEAREST | cv2.WARP_INVERSE_MAP) > 0
    outside = spilled.copy()
    for x0, y0, x1, y1 in boxes:
        outside[max(y0 - edge, 0):y1 + edge + 1, max(x0 - edge, 0):x1 + edge + 1] = False
    return wipe_ink(image, spilled, digit) if outside.sum() > 0.02 * digit ** 2 else None


def keep_natural(image, ink, inside, place):
    """칸 안쪽과 칸에 쓴 글씨(ink)만 사진 그대로 두고 나머지를 종이색으로 덮어 자른 사진을 반환한다. inside와 place는 part_writing과 같다.

    칸을 그대로 자르면 테두리와 옆의 '(', '+'까지 읽히고, 글씨만 떼면 획이 거칠어져 3이 ')'로 읽힌다. 자세한 비교는 README에 있다.
    """
    (height, width), (x0, y0, x1, y1), size = ink.shape, inside, DIGIT * SCALE
    photo = cv2.warpAffine(image, place, (width, height), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE).astype(np.float32)
    paper = np.percentile(photo[y0:y1, x0:x1].reshape(-1, 3), 75, axis=0)
    keep = cv2.dilate(ink.astype(np.float32), np.ones([int(0.1 * size) | 1] * 2))
    keep[y0:y1, x0:x1] = 1
    keep = cv2.GaussianBlur(keep, (0, 0), 0.4 * SCALE)
    (top, bottom), (left, right) = ((spots[0], spots[-1]) for spots in (np.flatnonzero(keep.max(axis=axis) > 0.5) for axis in (1, 0)))
    edge = int(0.3 * size)
    mixed = photo * keep[..., None] + paper * (1 - keep[..., None])
    mixed = np.clip(mixed, 0, 255).astype(np.uint8)[max(top - edge, 0):bottom + edge, max(left - edge, 0):right + edge]
    return cv2.copyMakeBorder(mixed, *[2 * SCALE] * 4, cv2.BORDER_CONSTANT, value=paper.tolist())


def find_beside(clean, ink, inside):
    """칸의 바로 오른쪽에 인쇄된 글자가 글씨(ink)에 붙었으면 자를 세로줄을, 아니면 끝을 반환한다. 테두리 둘레에서 가장 옅은 곳에서 자른다."""
    size = DIGIT * SCALE
    first, last = inside[2] - int(0.05 * size), inside[2] + int(BESIDE * size)
    if not ink[:, last:].any():
        return ink.shape[1]
    level = cv2.GaussianBlur((clean * ink).sum(axis=0, dtype=np.float32)[None], (0, 0), 0.4 * SCALE)[0]
    return first + int(level[first:last].argmin())


def take_writing(image, dark, box, digit, others=(), followed=None):
    """칸 하나에 쓴 글씨만 떼어 Writing으로 반환한다. image는 문제 사진, dark는 그것을 marking.measure_dark로 잰 것이다.

    others는 같은 사진의 다른 칸들이다. 크게 쓴 글씨는 아랫줄의 글씨와 이어지므로, 두 칸 사이의 획은 더 가까운 칸의 것으로 본다.
    followed는 칸 바로 뒤에 글자가 인쇄되어 있는지다. '5이다'의 ㅇ이 5에 붙으면 50으로 읽혀서 떼어 낸다. 줄의 끝이어서 False이면 칸 밖에 이어서 쓴 숫자까지 본다. 모르면 None이다.
    """
    clean, whole, inside, place = part_writing(dark, box, digit, others, followed is False)
    edge = find_beside(clean, whole, inside) if followed else whole.shape[1]
    whole[:, edge:] = False
    ink, dash = cut_front(whole, inside[0])
    if not ink.any():
        return Writing(None, 0, 0, None)
    shown = join_pale(clean, ink, inside)
    shown[:, edge:] = False
    (top, bottom), (left, right) = ((spots[0], spots[-1] + 1) for spots in (np.flatnonzero(shown.any(axis=axis)) for axis in (1, 0)))
    soft = cv2.GaussianBlur(cv2.dilate(shown.astype(np.float32), np.ones((SCALE + 1, SCALE + 1))), (0, 0), 0.3 * SCALE)
    glyph = (clean * soft)[top:bottom, left:right] / max(np.percentile(clean[ink], 85), 0.08)
    paper = np.pad(glyph * 0.8, int(0.8 * DIGIT * SCALE))
    reach = 0.75 * find_unit(box, digit)
    beside, middle = dark[box.y0 + 2:box.y1 - 1, max(int(box.x0 - reach), 0):box.x0 - 1], dark[box.y0 + 3:box.y1 - 2, box.x0 + 3:box.x1 - 2]
    front = np.percentile(beside, 97) / max(np.percentile(middle, 97), 0.01) if beside.size else 0
    picture = cv2.cvtColor((255 * (1 - np.clip(paper, 0, 0.9))).astype(np.uint8), cv2.COLOR_GRAY2BGR)
    full = followed is not False and bool(ink[:, inside[2] - int(BESIDE * DIGIT * SCALE):].any())
    return Writing(picture, dash + measure_dash(ink), front, keep_natural(image, whole, inside, place), full)
