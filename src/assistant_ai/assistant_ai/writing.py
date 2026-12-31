"""식이나 수만 인쇄된 문제(계산, 역수, 절댓값, 소인수분해 …)의 사진을 인쇄된 식과 학생이 쓴 글씨로 가른다. ROS와 OCR 모델을 직접 부르지 않는다.

통째로 읽으면 '÷5' 옆의 밑줄에 쓴 7이 붙어 '÷57'이라는 다른 문제가 된다. 연필 글씨는 인쇄된 글씨와 진하기가 비슷해서 진하기로는 가를 수 없고 자리로 가른다.
인쇄된 식은 문제 번호와 같은 줄에 있고 번호부터 처음으로 넓게 비는 곳까지다. 그 오른쪽과 아래에 있는 것이 학생이 쓴 것이다.
"""
from collections import namedtuple

import cv2
import numpy as np

from assistant_ai.problems import compare_paper, find_ink

# printed는 글씨를 지운 인쇄된 식의 사진, minus는 그 식이 '-'로 시작하는지, pieces는 학생이 쓴 글씨 덩어리(Piece)를 위에서 아래로 늘어놓은 것이다
Halves = namedtuple('Halves', 'printed minus pieces')
# image는 이 덩어리만 남긴 사진, on_line은 답을 쓰라고 인쇄된 밑줄 위에 있는지, top과 bottom은 문제 칸에서의 자리(픽셀)다
# fraction은 분수 하나를 쓴 덩어리이면 분자와 분모만 남긴 사진 둘이고, 아니면 빈 목록이다
Piece = namedtuple('Piece', 'image on_line top bottom fraction')
# 사진 속 글씨 덩어리 하나. red는 어두운 정도에 견준 붉은 정도다
Part = namedtuple('Part', 'left top right bottom name red')


def find_lines(light, paper, digit, config):
    """답을 쓰라고 인쇄된 밑줄의 픽셀을 1로 표시한 배열을 반환한다. light는 사진의 밝기, paper는 둘레 종이의 밝기다.

    밑줄은 글씨보다 훨씬 옅어 find_ink로는 끊겨 보인다. 위아래보다 조금이라도 어두운 가는 선이 길게 이어진 곳을 찾는다. 책이 휘어 기운 선도 찾는다.
    """
    light, step, length = cv2.GaussianBlur(light.astype(np.float32), (0, 0), config['ink_blur']), max(int(0.18 * digit), 3), int(config['line_least'] * digit)
    thin = np.minimum(np.roll(light, step, 0), np.roll(light, -step, 0)) - light > config['line_dark'] * paper
    near = cv2.dilate(thin.astype(np.uint8), np.ones((3, 1), np.uint8))
    near = cv2.copyMakeBorder(near, *[length] * 4, cv2.BORDER_CONSTANT, value=0)  # 이렇게 하지 않으면 사진 밖을 선으로 본다
    found = np.zeros_like(near)
    for slope in np.arange(-0.35, 0.36, 0.05):
        height = int(abs(slope) * length) + 1
        kernel = np.zeros((height, length), np.uint8)
        cv2.line(kernel, (0, 0 if slope > 0 else height - 1), (length - 1, height - 1 if slope > 0 else 0), 1, 1)
        found |= cv2.morphologyEx(near, cv2.MORPH_OPEN, kernel)
    return found[length:-length, length:-length]


def drop_lines(ink, lines, digit):
    """글씨 배열에서 인쇄된 선을 지운다. 선을 가로질러 쓴 획은 끊어지지 않게 위아래로 이어지는 곳을 남긴다."""
    thick = cv2.dilate(lines, np.ones((3, 3), np.uint8))
    rest, reach = ink & (1 - thick), int(0.25 * digit) + 3
    above = cv2.dilate(rest, np.vstack([np.ones((reach, 1), np.uint8), np.zeros((reach - 1, 1), np.uint8)]))
    below = cv2.dilate(rest, np.vstack([np.zeros((reach - 1, 1), np.uint8), np.ones((reach, 1), np.uint8)]))
    return rest | (ink & thick & above & below)


def find_parts(ink, soft, digit, config):
    """글씨 배열의 덩어리를 (이름 배열, Part 목록)으로 반환한다. soft는 둘레 종이와의 Lab 차이다. 얼룩은 뺀다."""
    count, names, stats, _ = cv2.connectedComponentsWithStats(ink)
    parts = []
    for name in range(1, count):
        x, y, w, h, area = stats[name].tolist()
        if area >= config['speck'] * digit * digit:
            light, red, _ = np.median(soft[y:y + h, x:x + w][names[y:y + h, x:x + w] == name], axis=0)
            parts.append(Part(x, y, x + w, y + h, name, float(red / max(-light, 1))))
    return names, parts


def find_end(row, faint, start, gap):
    """식의 덩어리들(왼쪽부터)에서 인쇄된 식에 드는 것과 식의 오른쪽 끝을 찾는다. 처음으로 gap보다 넓게 비는 곳에서 식이 끝난다.

    faint는 자리마다 옅은 글씨라도 있는지다. 흐린 사진에서는 '-'가 글씨로 안 보여 식이 중간에 끊긴 것처럼 보인다.
    """
    end, known = start, []
    for part in row:
        if part.left - end - int(faint[end:max(part.left, end)].sum()) > (gap if known else 1.8 * gap):
            break
        end, known = max(end, part.right), [*known, part]
    return known, end


def is_minus(row, digit):
    """식의 덩어리들(왼쪽부터)이 '-'로 시작하는지 모양으로 본다. 첫 덩어리가 납작하고 위아래에 분자와 분모가 없으면 그렇다. 글자를 읽는 모델은 '-(-5)^2'의 맨 앞 '-'를 빠뜨린다."""
    first, *rest = row
    return first.bottom - first.top < 0.3 * digit < first.right - first.left and all(part.left > first.right - 0.1 * digit for part in rest)


def drop_drawn(parts, known, digit, config):
    """계산 순서를 그린 붉은 선과 번호(80쪽 11번의 ①, ②)를 뺀다. known은 인쇄된 식의 덩어리들이다.

    그 그림에는 식의 첫 수에서 곧게 내려오는 긴 세로선이 있다. 있으면 식 아래의 그림 전체를 뺀다. 연필도 조금 붉게 찍혀 색만으로는 가를 수 없다.
    """
    left, right = min(part.left for part in known) - digit, max(part.right for part in known) + digit
    drawn = [part.bottom for part in parts if part.red >= config['drawn_red'] and part.right - part.left <= 0.3 * digit
             and part.bottom - part.top >= config['drawn_least'] * digit and left < part.left < right]
    return [part for part in parts if not (left < (part.left + part.right) / 2 < right and (part.top + part.bottom) / 2 < max(drawn) + digit)] if drawn else parts


def find_floor(lines, digit, config):
    """단을 가로지르는 긴 선 바로 위의 줄을 반환한다. 그 아래에는 점수 칸이 있고 학생이 쓰지 않는다. 없으면 사진의 아래 끝이다."""
    long = [y for _, y, w, _, _ in cv2.connectedComponentsWithStats(cv2.dilate(lines, np.ones((3, 5), np.uint8)))[2][1:].tolist() if w >= config['rule_least'] * digit]
    return min(long, default=len(lines) + digit) - digit


def join_parts(parts, digit):
    """덩어리들을 가까이 쓴 것끼리 묶는다. 옆으로 digit의 두 배, 위아래로 0.6배 안에 있으면 함께 쓴 것이다. 분수의 분자와 분모가 나뉘지 않는다."""
    groups = []
    for part in sorted(parts):
        near = [group for group in groups if any(part.left - other.right < 2 * digit and part.top < other.bottom + 0.6 * digit and part.bottom > other.top - 0.6 * digit for other in group)]
        groups = [group for group in groups if group not in near] + [[part, *(other for group in near for other in group)]]
    return sorted(groups, key=lambda group: min(part.top for part in group))


def find_foot(shot, config):
    """문제 칸의 아래쪽 끝(사진의 줄)을 반환한다. 단의 마지막 문제는 빈 줄에서 잘려 있어 아래에 다른 문제가 없으면 더 내려가 본다."""
    return max(shot.box[3], min(int(shot.box[3] + config['tail_room'] * shot.digit), shot.floor))


def find_down(shot, config):
    """사진을 여기까지 자른다(사진의 줄). 칸의 끝에 걸쳐 쓴 분모가 잘리지 않게 문제 칸보다 조금 더 내려간다."""
    return min(find_foot(shot, config) + int(0.6 * shot.digit), shot.photo.shape[0])


def is_below(part, others, digit):
    """part가 분수의 가로선(위에 분자가 있는 납작한 선) 바로 아래에 있는 분모인지 본다. others는 그 선이 있을 수 있는 덩어리들이다."""
    middle = (part.left + part.right) / 2
    bars = [bar for bar in others if bar.bottom - bar.top < 0.35 * digit < bar.right - bar.left and bar.left < middle < bar.right and -0.1 * digit < part.top - bar.bottom < 0.6 * digit]
    return any(-0.1 * digit < bar.top - over.bottom < 0.6 * digit and bar.left < (over.left + over.right) / 2 < bar.right for bar in bars for over in others)


def split_fraction(group, digit):
    """덩어리가 분수 하나이면 [분자의 Part들, 분모의 Part들]을, 아니면 빈 목록을 반환한다. 납작한 가로선이 하나이고 바로 위아래에 글씨가 있으면 분수다."""
    found = []
    for bar in group:
        if bar.bottom - bar.top < 0.35 * digit < bar.right - bar.left:
            over = [part for part in group if part is not bar and bar.left - 0.2 * digit < (part.left + part.right) / 2 < bar.right + 0.2 * digit]
            above, below = [part for part in over if part.bottom < bar.bottom], [part for part in over if part.top > bar.top]
            if above and below and max(bar.top - max(part.bottom for part in above), min(part.top for part in below) - bar.bottom) < 0.6 * digit:
                found.append([above, below])
    return found[0] if len(found) == 1 else []


def split_cut(shot, picture, config):
    """Shot 하나를 Halves로 가른다. 번호 옆에서 식을 찾지 못하면 None이다.

    picture는 문제 칸의 위쪽부터 find_down까지를 merge가 키운 사진이다. 자리는 원래 크기에서 찾고 조각은 키운 사진에서 자른다.
    """
    x0, y0, x1, _ = shot.box
    digit, size = shot.digit, (x1 - x0, find_down(shot, config) - y0)
    image, scale = cv2.resize(picture, size, interpolation=cv2.INTER_AREA), picture.shape[0] / size[1]
    ink, (lab, paper, _) = find_ink(image, config), compare_paper(image, config)
    soft = cv2.GaussianBlur(lab, (0, 0), 1).astype(np.float32) - paper
    lines = find_lines(lab[..., 0], paper[..., 0], digit, config)
    names, parts = find_parts(drop_lines(ink, lines, digit), soft, digit, config)
    top, bottom, right = shot.mark[1] - y0, shot.mark[3] - y0, shot.mark[2] - x0
    height, width = find_foot(shot, config) - y0, ink.shape[1]
    parts = [part for part in parts if part.right > right + 0.05 * digit or part.top > bottom]  # 문제 번호는 뺀다
    row = sorted(part for part in parts if top - 0.6 * digit < (part.top + part.bottom) / 2 < bottom + config['row_below'] * digit)
    line = slice(max(int(top - 0.3 * digit), 0), int(bottom + 0.3 * digit))
    known, end = find_end(row, (soft[line, :, 0] < -config['min_faint'] * paper[line, :, 0]).sum(axis=0) >= 0.06 * digit, right, config['expression_gap'] * digit)
    if not known:
        return None
    known += [part for part in parts if part not in known and is_below(part, known, digit)]  # 식에 붙여 쓴 '=-15/8'의 분모는 식보다 아래에 있다
    floor = min(find_floor(lines, digit, config), height - 1)
    inside = [part for part in parts if part not in known and part.bottom > top - 0.6 * digit  # 옆에 쓴 분수의 분자는 번호보다 높이 올라간다
              and part.top > 1 and part.left > 1 and part.right < width - 1 and part.top < floor]
    others = [part for part in inside if part.bottom < floor]  # 가장자리에 걸린 것은 옆 문제의 조각이다
    others = drop_drawn(others + [part for part in inside if part.bottom >= floor and is_below(part, others, digit)], known, digit, config)
    blank = cv2.resize(cv2.cvtColor(np.clip(paper, 0, 255).astype(np.uint8), cv2.COLOR_LAB2BGR), picture.shape[1::-1], interpolation=cv2.INTER_LINEAR)
    spread, pad = np.ones((5, 5), np.uint8), 0.4 * digit

    def show(wipe, group, least=0):
        """wipe인 픽셀을 종이색으로 덮고, group의 덩어리들이 있는 곳을 둘레까지 잘라 반환한다. least보다 왼쪽은 넣지 않는다."""
        gone = cv2.resize(cv2.dilate(wipe.astype(np.uint8), spread), picture.shape[1::-1], interpolation=cv2.INTER_LINEAR)
        clean = np.where(gone[..., None] > 0, blank, picture)
        left, upper = (int(scale * max(min(part[side] for part in group) - pad, low)) for side, low in ((0, least), (1, 0)))
        far, lower = (int(scale * (max(part[side] for part in group) + pad)) for side in (2, 3))
        return clean[upper:lower, left:far]

    def only(group):
        """group의 덩어리들만 남기고 다른 글씨와 선을 지운 사진을 반환한다."""
        return show((ink | lines) & (1 - cv2.dilate(np.isin(names, [part.name for part in group]).astype(np.uint8), spread)), group)

    ys, xs = np.nonzero(lines[:int(bottom + 2 * digit)])  # 답 쓰는 밑줄은 식과 같은 줄에 있다. 더 아래의 선은 점수 칸의 테두리다
    pieces = []
    for group in join_parts(others, digit):
        if max(part.bottom - part.top for part in group) < 0.35 * digit:  # 납작한 것뿐이면 글씨가 아니라 선이나 얼룩이다
            continue
        left, upper, far, foot = (pick(part[side] for part in group) for side, pick in enumerate((min, min, max, max)))
        under = ys[(xs > left) & (xs < far)] if left > end else ys[:0]
        on_line = bool(((under > foot - 0.6 * digit) & (under < foot + 0.9 * digit)).any())
        pieces.append(Piece(only(group), on_line, upper, foot, [only(part) for part in split_fraction(group, digit)]))
    return Halves(show(np.isin(names, [part.name for part in others]), known, right + 2), is_minus(known, digit), pieces)  # 문제 번호가 걸리지 않게 한다
