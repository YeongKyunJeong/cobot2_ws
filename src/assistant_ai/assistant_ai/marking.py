"""객관식 문제 사진에서 학생이 고른 선택지 번호를 찾는다. ROS와 OCR 모델을 직접 부르지 않는다.

글자를 읽는 모델은 체크(✓)에 덮인 ③도 그냥 ③으로 읽어, 글만 보면 어디에 표시했는지 알 수 없다. 그래서 사진에서
동그라미 번호 다섯 개의 자리를 찾아 그중 하나만 연필로 진해졌는지 본다. 빈 곳에 크게 적은 번호는 따로 잘라 읽는다.
"""
import re
from collections import Counter
from itertools import combinations

import cv2
import numpy as np

from assistant_ai.choices import MARKS
from assistant_ai.multiple import read_amount
from assistant_ai.vote import pick_shots

COLUMNS = (3, 2, 1, 5)  # 한 줄에 놓인 선택지의 수. 책에 많이 나오는 순서다
STICKS = tuple('1lI|/()（）ㅣ')  # 세로획 하나인 1이 읽히는 글자


def measure_dark(image):
    """바로 옆 종이보다 얼마나 어두운지(0~1)를 자리마다 잰 배열을 반환한다. 그림자에 덜 흔들린다."""
    gray = cv2.GaussianBlur(cv2.cvtColor(image, cv2.COLOR_BGR2GRAY), (0, 0), 0.6).astype(np.float32)
    small = cv2.resize(gray, None, fx=0.25, fy=0.25, interpolation=cv2.INTER_AREA).astype(np.uint8)
    paper = cv2.medianBlur(cv2.copyMakeBorder(small, 15, 15, 15, 15, cv2.BORDER_REPLICATE), 31)[15:-15, 15:-15]
    return np.clip(1 - gray / cv2.resize(paper, gray.shape[::-1]).astype(np.float32), 0, 1)


def score_rings(dark, digit):
    """자리마다 동그라미 번호의 테두리와 닮은 정도(-1~1)를 잰다. 책이 휘어 가로로 눌린 동그라미도 함께 본다.

    동그라미 안에는 숫자가 있으므로 가운데는 빼고 테두리 둘레만 비교한다.
    """
    def shrink(shape, size):
        """네 배 크게 그린 모양을 줄여 테두리를 부드럽게 한다."""
        return cv2.resize(shape.astype(np.float32), (size, size), interpolation=cv2.INTER_AREA)

    def spread(kernel, layer):
        """자리마다 kernel을 곱해 더한 값을 반환한다."""
        return cv2.filter2D(layer, -1, kernel, borderType=cv2.BORDER_REPLICATE)

    best = np.full(dark.shape, -1, np.float32)
    for radius in (0.34 * digit, 0.39 * digit):
        size = int(np.ceil(radius * 1.45)) * 2 + 1
        y, x = (np.mgrid[:size * 4, :size * 4] + 0.5) / 4 - size / 2
        for squeeze in (1.0, 0.86, 0.72):
            far = np.hypot(x / squeeze, y)
            ring = cv2.GaussianBlur(shrink(np.abs(far - radius) < 0.75, size), (0, 0), 0.7)
            around = shrink((far > radius * 0.66) & (far < radius * 1.45), size)
            around /= around.sum()
            ring = ring - (ring * around).sum()
            contrast = np.sqrt(np.maximum(spread(around, dark * dark) - spread(around, dark) ** 2, 1e-5))
            best = np.maximum(best, spread(ring * around, dark) / (contrast * np.sqrt((ring ** 2 * around).sum())))
    return best


def look(field, x, y, digit, part, beside=False):
    """동그라미 자리와 바로 둘레에서 field의 값을 작은 것부터 세어 part%에 있는 값을 반환한다. 글이 이어지는 오른쪽은 뺀다.

    beside면 동그라미가 아니라 그 왼쪽 빈자리를 본다. 번호에 크게 친 동그라미가 지나가는 곳이다.
    """
    reach = (1.3 if beside else 0.62) * digit
    top, left = max(int(y - reach), 0), max(int(x - reach), 0)
    piece = field[top:int(y + reach) + 2, left:int(x + reach) + 2]
    down, across = np.mgrid[top:top + piece.shape[0], left:left + piece.shape[1]]
    down, across = down - y, across - x
    far = np.hypot(across, down)
    keep = (far < reach) & ((far > 0.6 * digit) & (-across > 0.84 * np.abs(down)) if beside else ~((far > 0.45 * digit) & (across > np.abs(down))))
    return float(np.percentile(piece[keep], part)) if keep.any() else 0.0


def find_rings(dark, soft, digit, config):
    """동그라미 번호로 보이는 자리를 [(x, y, 점수)] 목록 두 개로 반환한다. 왼쪽이 빈 것과 비지 않은 것이고 점수가 높은 순서다.

    선택지가 아닌 것도 섞여 있다. 왼쪽이 비지 않은 것은 대개 본문의 글자이고, 학생이 동그라미를 크게 친 번호도 여기에 든다.
    """
    scores, rings, crowded = score_rings(dark, digit), [], []
    for _ in range(30):
        y, x = np.unravel_index(scores.argmax(), scores.shape)
        score = float(scores[y, x])
        if score < config['ring_score']:
            break
        cv2.circle(scores, (int(x), int(y)), int(digit * 0.55), -1, -1)
        before = dark[max(int(y - 0.2 * digit), 0):int(y + 0.2 * digit) + 1, max(int(x - 1.3 * digit), 0):max(int(x - 0.55 * digit), 0)]
        if y > (config['margin_above'] + 1.2) * digit:  # 문제 번호와 같은 줄에는 선택지가 없다. 05의 0은 ①과 닮았다
            (rings if before.size == 0 or before.mean() < 0.05 else crowded).append((float(x), float(y), score))
    if len(rings) < 4:
        return [], []
    levels = [look(soft, x, y, digit, 97) for x, y, _ in rings]
    usual = np.median(levels[:4])  # 뒷면이 비친 글씨는 이보다 훨씬 흐리다
    return [ring for ring, level in zip(rings, levels) if level > 0.55 * usual][:11], crowded


def measure_bend(rings):
    """세로로 놓인 동그라미 하나가 나머지를 이은 직선에서 옆으로 벗어난 거리(픽셀) 중 가장 큰 것을 반환한다. 셋보다 적으면 0이다."""
    if len(rings) < 3:
        return 0
    x, y = np.array(rings)[:, :2].T
    others = [np.arange(len(rings)) != index for index in range(len(rings))]
    return max(abs(x[index] - np.polyval(np.polyfit(y[rest], x[rest], 1), y[index])) for index, rest in enumerate(others))


def fit(rings, digit, columns, missing, bend):
    """동그라미들을 한 줄에 columns개씩 놓인 ①~⑤에 맞춰 {번호: 동그라미}를 반환한다. 모양이 안 맞으면 None이다.

    missing은 안 보이는 번호, bend는 세로줄에서 벗어나도 되는 거리(배)다. 본문의 'ㅇ'도 동그라미로 보이지만 세로줄이 맞지 않는다.
    """
    cells = {number: divmod(number - 1, columns) for number in range(1, 6) if number != missing}
    rest, slots, lefts = sorted(rings), {}, []
    for column in range(columns):
        numbers = [number for number, cell in cells.items() if cell[1] == column]
        group, rest = sorted(rest[:len(numbers)], key=lambda ring: ring[1]), rest[len(numbers):]
        if group:
            across = [ring[0] for ring in group]
            if max(across) - min(across) > 0.9 * digit:
                return None
            slots.update(zip(numbers, group))
            lefts.append(np.mean(across))
    gaps = np.diff(lefts)
    if (gaps < 2.2 * digit).any() or columns == len(gaps) + 1 == 3 and not 0.6 < gaps[1] / gaps[0] < 1.6:
        return None
    for one, other in combinations(sorted(slots), 2):
        (row, column), (below, beside) = cells[one], cells[other]
        across, down = slots[other][0] - slots[one][0], slots[other][1] - slots[one][1]
        if row == below and abs(down) > 0.14 * across + 0.35 * digit or column == beside and down < 0.95 * digit * (below - row):
            return None
    straight = all(measure_bend([ring for number, ring in slots.items() if cells[number][1] == column]) <= bend * digit for column in range(columns))
    return slots if straight else None


def measure_gaps(slots, columns):
    """같은 세로줄에 있는 번호들의 간격이 얼마나 고르지 않은지 잰다. 모두 같으면 0, 하나가 두 배 넓으면 1이다."""
    gaps = [(slots[below][1] - slots[above][1]) * columns / (below - above) for above in slots for below in slots
            if below > above and (below - above) % columns == 0 and not any(above < number < below and (number - above) % columns == 0 for number in slots)]
    return max(gaps) / min(gaps) - 1 if gaps else 0


def guess(slots, missing, columns):
    """안 보이는 번호가 있을 자리 (x, y)를 나머지 네 개의 배치로 짐작한다."""
    if columns == 1:
        across, down = zip(*(slots[number][:2] for number in sorted(slots)))
        step = (down[-1] - down[0]) / (max(slots) - min(slots))
        y = down[0] - step if missing == 1 else down[-1] + step if missing == 5 else (slots[missing - 1][1] + slots[missing + 1][1]) / 2
        return float(np.polyval(np.polyfit(down, across, 1), y)), y
    row, column = divmod(missing - 1, columns)
    places = {divmod(number - 1, columns): ring for number, ring in slots.items()}
    lefts = {one: np.mean([ring[0] for (_, other), ring in places.items() if other == one]) for one in sorted({cell[1] for cell in places})}
    first, last = min(lefts), max(lefts)
    x = lefts[column] if column in lefts else lefts[last] + (lefts[last] - lefts[first]) / (last - first) * (column - last)
    beside = [ring for (other, _), ring in places.items() if other == row]
    if beside:  # 같은 줄에서 가까운 것의 높이를 쓰되 줄이 기운 만큼 고친다
        leans = [(two[1] - one[1]) / (two[0] - one[0]) for (up, front), one in places.items() for (down, back), two in places.items() if up == down and front < back]
        near = min(beside, key=lambda ring: abs(ring[0] - x))
        return x, near[1] + (np.mean(leans) if leans else 0) * (x - near[0])
    down = sorted(ring[1] for (_, other), ring in places.items() if other == column)
    return x, down[-1] + (down[-1] - down[0]) / max(len(down) - 1, 1)


def find_check(image, digit, left, config, columns=0):
    """문제 사진 한 장에서 (체크한 선택지 번호 1~5, {번호: 동그라미 가운데 (x, y)})를 찾는다. 체크가 없으면 0이다. 알 수 없으면 (None, {})이다.

    digit은 문제 번호 글자의 높이, left는 그 번호의 왼쪽 끝(픽셀)이다. columns는 한 줄에 놓인 선택지 수이고 0이면 모른다.
    번호 자리가 다른 번호보다 뚜렷이 진하거나, 빈 종이여야 할 번호 왼쪽에 획이 지나가면 표시한 것이다.
    체크에 덮이면 동그라미가 안 보이므로 네 개만 보이는 배치도 살피고, 빈자리가 아주 진할 때만 거기에 체크한 것으로 본다.
    """
    dark = measure_dark(image)
    soft = cv2.GaussianBlur(dark, (0, 0), 0.08 * digit)  # 뭉개면 굵은 연필 획은 진하게 남고 가는 인쇄 글씨는 흐려진다
    (rings, crowded), best = find_rings(dark, soft, digit, config), (-np.inf, None, {})
    for group in [*combinations(rings, 5), *combinations(rings, 4)]:
        if abs(min(ring[0] for ring in group) - left - 0.37 * digit) > 1.1 * digit:
            continue  # 선택지는 문제 번호와 왼쪽 줄이 맞는다
        for count in [columns] if columns else COLUMNS:
            for missing in (None,) if len(group) == 5 else range(1, 6):
                if not (slots := fit(group, digit, count, missing, config['ring_bend'])):
                    continue
                if missing:
                    x, y = guess(slots, missing, count)
                    if y < (config['margin_above'] + 1.2) * digit:
                        continue
                    if beside := [ring for ring in crowded if np.hypot(ring[0] - x, ring[1] - y) < 0.4 * digit]:
                        slots, missing = {**slots, missing: beside[0]}, None  # 번호는 보이는데 동그라미를 쳐서 왼쪽이 비지 않은 것이다
                spots = {number: ring[:2] for number, ring in slots.items()}
                if missing:
                    near = [(x + across * digit, y + down * digit) for across in (-0.25, 0, 0.25) for down in (-0.25, 0, 0.25)]
                    spots[missing] = max(near, key=lambda spot: look(soft, *spot, digit, 90))
                levels = {number: look(soft, *spot, digit, 97) for number, spot in spots.items()}
                usual = np.median([level for number, level in levels.items() if number != missing])
                circled = [number for number in slots if look(soft, *spots[number], digit, 90, True) >= config['check_side'] * usual]
                marked = [number for number, level in levels.items() if level >= config['check_hidden' if number == missing else 'check_dark'] * usual or number in circled]
                unsure = len(marked) > 1 or missing and marked != [missing] or any(
                    level > config['check_calm'] * usual and number not in marked for number, level in levels.items())
                # 뚜렷한 동그라미를 배치에 쓰지 않고 남겼으면 본문 글자를 선택지로 잘못 본 것일 수 있다
                left_over = sum(ring[2] for ring in rings if ring[2] >= 0.5 and not any(
                    abs(ring[0] - x) + abs(ring[1] - y) < 0.6 * digit for x, y in spots.values()))
                score = sum(ring[2] for ring in slots.values()) - left_over
                if missing:  # 어느 번호가 가려졌는지는 간격이 고른 쪽과 진한 쪽을 고른다. 다섯 개가 다 보이면 두 줄짜리 선택지 때문에 고르지 않아도 된다
                    score += 0.1 * levels[missing] / usual - 0.5 * measure_gaps(slots, count)
                best = max(best, (score, None if unsure else marked[0] if marked else 0, spots), key=lambda one: one[0])
    return best[1], {} if best[1] is None else best[2]  # 번호를 알 수 없으면 배치도 믿을 수 없다. 옆에 쓴 답 번호를 선택지로 본 적이 있다


def read_check(image, digit, left, config, columns=0):
    """find_check에서 체크한 번호만 반환한다."""
    return find_check(image, digit, left, config, columns)[0]


def find_written(image, digit, left, config):
    """빈 곳에 따로 떨어져 크게 쓴 글자를 (x0, y0, x1, y1) 목록으로 반환한다. 인쇄 글씨보다 진한 덩어리다. 동그라미 안에 쓴 것도 하나로 본다.

    풀이에 쓴 글자는 왼쪽에 다른 손글씨가 있어 빠진다. 왼쪽에 인쇄된 글씨가 있는 것('…것은? 3')은 괜찮다. 옅게 쓴 등호와 음의 부호는
    인쇄 글씨만큼 옅으므로 낮은 키로 가린다. 130쪽 05번의 '-4a=4'에서 4를 답 번호로 본 적이 있다.
    """
    dark = measure_dark(image)
    ink = cv2.GaussianBlur(dark, (0, 0), 0.7) > 0.10
    soft = cv2.GaussianBlur(dark, (0, 0), 0.08 * digit)
    if not ink.any():
        return []
    printed = float(np.percentile(soft[ink], 80))
    count, names, stats, _ = cv2.connectedComponentsWithStats(cv2.morphologyEx(ink.astype(np.uint8), cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8)))
    height, width = ink.shape
    low, high = (value * digit for value in config['written_height'])
    (across, down), found = (0.55 * digit, 0.35 * digit), []
    for x, y, w, h, area in stats[1:].tolist():
        if not low <= h <= high or not 0.08 * digit <= w <= high or area < 0.03 * digit * digit:
            continue
        if y + h < 2.7 * digit and x < left + 3.25 * digit or x <= 1 or y <= 1 or x + w >= width - 1 or y + h >= height - 1:
            continue  # 문제 번호이거나 잘린 글자다
        around = np.s_[max(int(y - down), 0):int(y + h + down) + 1, max(int(x - across), 0):int(x + w + across) + 1]
        near = [name for name, size in zip(*np.unique(names[around], return_counts=True)) if name and size >= 0.03 * digit * digit]
        # 획이 떨어진 5나 4의 조각은 같은 글자다
        if any(stats[name, 0] < x - 0.35 * digit or stats[name, 0] + stats[name, 2] > x + w + 0.45 * digit
               or stats[name, 1] < y - 0.3 * digit or stats[name, 1] + stats[name, 3] > y + h + 0.2 * digit for name in near):
            continue
        x0, y0 = stats[near, :2].min(axis=0).tolist()
        x1, y1 = (stats[near, :2] + stats[near, 2:4]).max(axis=0).tolist()
        beside = np.s_[y0:y1, max(int(x0 - config['written_blank'] * digit), 0):x0]
        if (np.where(np.isin(names[beside], near), 0, soft[beside]) >= config['written_dark'] * printed).any():
            continue
        others = [name for name in np.unique(names[beside][soft[beside] >= 0.5 * printed]) if name and name not in near]
        if others:  # 바로 왼쪽에 있는 것 하나의 키를 잰다. 뒷면이 비친 글씨는 인쇄 글씨의 절반보다 옅다
            ends = stats[others, 0] + stats[others, 2]
            if stats[others, 3][ends >= min(ends.max(), x0) - 0.15 * digit].max() < 0.45 * digit:
                continue
        if np.percentile(cv2.GaussianBlur(dark[y0:y1, x0:x1], (0, 0), 0.08 * digit), 97) >= config['written_dark'] * printed:
            found.append((x0, y0, x1, y1))
    return found


def find_cover(box, spots):
    """box(x0, y0, x1, y1)가 덮은 선택지의 번호를 반환한다. 없으면 None이다. spots는 find_check가 찾은 동그라미의 가운데다."""
    x0, y0, x1, y1 = box
    return next((number for number, (x, y) in spots.items() if x0 <= x <= x1 and y0 <= y <= y1), None)


def cut_wide(shot):
    """문제를 왼쪽으로 조금 더 넓게 자른 사진과 그 안에서 문제 번호의 왼쪽 끝을 반환한다. 책이 휘면 ①이 번호보다 왼쪽에 있다."""
    x0, y0, x1, y1 = shot.box
    start = max(int(x0 - shot.digit), 0)
    return shot.photo[y0:y1, start:x1], shot.mark[0] - start


def vote_check(checks, config):
    """사진마다 찾은 번호에서 하나를 정한다. 두 장보다 적거나 셋 중 둘이 안 되면 None이다. 0(체크 없음)은 사진이 더 많아야 믿는다."""
    known = [check for check in checks if check is not None]
    number, count = Counter(known).most_common(1)[0] if known else (None, 0)
    return number if count >= (config['blank_photos'] if number == 0 else 2) and count >= 2 / 3 * len(known) else None


def wipe_written(shot, config):
    """빈 곳에 크게 쓴 답 번호를 종이색으로 지운 문제 사진을 반환한다. 지울 것이 없으면 받은 사진 그대로다.

    선택지 오른쪽에 쓴 번호는 선택지 글에 붙어 읽힌다. 139쪽 02번의 '⑤ 5x=2x-7 [1]' 옆에 쓴 2가 '[1]2'가 되어 풀 수 없는 문제가 되었다.
    체크가 옆의 인쇄된 글씨에 닿으면 그 선택지도 함께 지워진다(141쪽 13번의 '② 3'). 체크 자국이 없어야 나머지가 잘 읽히고, 선택지 하나는
    빠져도 채점할 수 있다. 그대로 읽은 글에 선택지가 더 많으면 vote.read_one이 그것을 쓴다.
    """
    image, digit = shot.image, shot.digit
    found = find_written(image, digit, shot.mark[0] - shot.box[0], config) if shot.mark else []
    clean, edge = image.copy() if found else image, max(int(0.15 * digit), 1)
    for x0, y0, x1, y1 in found:
        around = image[max(y0 - 3 * edge, 0):y1 + 3 * edge, max(x0 - 3 * edge, 0):x1 + 3 * edge].reshape(-1, 3)
        cv2.rectangle(clean, (x0 - edge, y0 - edge), (x1 + edge, y1 + edge), np.percentile(around, 75, axis=0).tolist(), -1)
    return clean


def read_number(text, narrow):
    """따로 쓴 글자 하나를 읽은 글에서 번호 1~5를 찾는다. 다른 숫자 하나면 0, 숫자가 아니면 None이다.

    narrow는 글자의 폭이 좁은지다. 세로로 그은 1은 'l'이나 괄호로 읽힌다. 괄호를 쓴 것이면 옆에 다른 글자가 있어 find_written이 고르지 않는다.
    """
    if narrow and text.strip() in STICKS:
        return 1
    text = re.sub(r'[\s\\()\[\].$]|circled|text|[{}]', '', text)
    if text and text in MARKS:
        return MARKS.index(text) + 1
    return (int(text) if text in '12345' else 0) if re.fullmatch(r'\d', text) else None


def read_written(shots, read, config, places=()):
    """빈 곳에 크게 쓴 번호를 읽어 1~5를 반환한다. 쓴 것이 없으면 0, 사진마다 다르거나 번호가 아니면 None이다. read는 자른 사진을 읽는 함수다.

    한 장에서만 보인 것은 믿지 않고, 읽은 것의 셋 중 둘이 같아야 정한다. 모두 같게 두 번 읽히면 남은 사진은 읽지 않는다.
    places는 사진마다 find_check가 찾은 선택지의 자리다. 선택지를 덮은 것은 그 번호로 읽힐 때만 쓴다. ②에 한 체크와 옆에 인쇄된 3이
    붙어 '3'으로 읽히기도 한다(141쪽 13번). 쓴 것은 보이는데 한 번도 숫자로 읽히지 않으면 안 쓴 것으로 보지 않는다.
    """
    said, unread = Counter(), 0
    for shot, spots in zip(shots, places or [{}] * len(shots)):
        image, left = cut_wide(shot)
        pad, found = int(0.35 * shot.digit), set()
        for box in find_written(image, shot.digit, left, config):
            x0, y0, x1, y1 = box
            patch = image[max(y0 - pad, 0):y1 + pad, max(x0 - pad, 0):x1 + pad]
            number = read_number(read(cv2.resize(patch, None, fx=4, fy=4, interpolation=cv2.INTER_CUBIC)), x1 - x0 < 0.5 * shot.digit)
            if find_cover(box, spots) in (None, number):
                found.add(number)
        said.update(found - {None})
        unread += found == {None}
        if len(said) == 1 and max(said.values()) > 1:
            break
    number, count = said.most_common(1)[0] if said else (0, 0)
    if count > 1 and count >= 2 / 3 * sum(said.values()):
        return number or None
    return None if said or unread > 1 else 0


def pick_choice(check, side, problems):
    """체크한 번호와 빈 곳에 적은 답 번호로 학생이 고른 것(1~5)을 정한다. 안 풀었으면 0, 정할 수 없으면 None이다. problems는 사진마다의 Multiple이다.

    둘이 같거나 하나만 뚜렷하면 그 번호다. 둘이 다르면 정하지 않지만, 적은 수가 체크한 선택지의 값이면('⑤ 4'에 체크하고 4를 적음) 체크를 따른다.
    체크가 뚜렷하지 않은데 적은 수가 다른 선택지의 값이면 번호를 적은 것인지 값을 적은 것인지 몰라 정하지 않는다. 체크 자국에 붙은
    인쇄된 값을 적은 것으로 볼 때도 이 규칙으로 걸러진다('② 3'에 체크한 것이 3으로 읽힘).
    """
    values = {number: {read_amount(problem.choices[number - 1]) for problem in problems} for number in range(1, 6)}
    if check:
        return check if side in (check, 0, None) or side in values[check] else None
    if side:
        return None if any(side in values[number] for number in values if number != side) else side
    return 0 if check == side == 0 and not any(problem.written for problem in problems) else None


def find_choice(shots, read, config, problems):
    """같은 문제의 Shot 목록에서 (학생이 고른 번호, 사진마다 찾은 체크)를 반환한다. 번호는 pick_choice와 같다. problems는 사진마다의 Multiple이다."""
    picked = [shot for shot in pick_shots(shots, config) if shot.photo is not None][:config['check_photos']]
    known = [problem.columns for problem in problems if problem.columns]
    columns, checks, places = Counter(known).most_common(1)[0][0] if known else 0, [], []
    for shot in picked:
        image, left = cut_wide(shot)
        check, spots = find_check(image, shot.digit, left, config, columns)
        checks.append(check)
        places.append(spots)
    count = config['max_photos']
    return pick_choice(vote_check(checks, config), read_written(picked[:count], read, config, places[:count]), problems), checks
