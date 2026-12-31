"""'따라해'처럼 풀이가 인쇄되어 있고 네모 칸만 채우는 문제를 사진에서 읽는다. ROS와 OCR 모델을 직접 부르지 않는다.

인쇄된 글은 칸을 통째로 지우고 그 자리에 인쇄체 글자(A, B, …)를 그려 넣어 읽힌다. 빈 네모로 두면 모델이 분수나 거듭제곱에 있는 칸을 빠뜨리고 어느 칸인지도 알 수 없다.
칸에 쓴 글씨는 blank처럼 두 가지로 잘라 읽는다. 칸에 들어갈 값은 여기서 구하지 않는다(fill_value).
"""
import re
from collections import Counter, defaultdict, namedtuple

import cv2
import numpy as np

from assistant_ai.blank import carry_boxes, find_sign, read_value, read_written, settle
from assistant_ai.boxes import empty_boxes, find_boxes, gather_boxes, sort_boxes, wipe_ink, wipe_writing
from assistant_ai.compare import canon
from assistant_ai.fill_value import BOX
from assistant_ai.final import MOST_HANGUL, clean
from assistant_ai.marking import measure_dark
from assistant_ai.merge import clear_shots
from assistant_ai.vote import Reading, pick_shots, tidy, vote_answer
from assistant_ai.written import read_values, say_values

# seen과 alone은 칸에 쓴 것을 boxes.Writing의 photo와 picture로 읽은 글이다. 비었으면 둘 다 ''이고, 정하지 못했으면 None이다. others는 한 번이라도 읽힌 것들이다
# hidden은 앞부분(인쇄된 등호 위에 겹쳐 쓴 부호), full은 뒷부분(인쇄된 글자와 겹쳐 쓴 숫자)이 안 읽힌 것일 수 있는지다
Entry = namedtuple('Entry', 'seen alone others hidden full', defaults=[False, False])
EMPTY = Entry('', '', frozenset())
# text는 칸이 □인 문제와 풀이, entries는 칸마다의 Entry, final은 답을 적는 밑줄에 쓴 것만 답으로 보는 vote.Reading이다(쓴 것이 없으면 None)
Fill = namedtuple('Fill', 'text entries final', defaults=[None])
LETTERS = 'ABDEFGHLMNQRT'  # 칸 자리에 그려 넣을 글자. C, K, S처럼 소문자와 모양이 같은 것은 'c'로 읽혀서 뺐다
UNIT, SPREAD = 5, 27  # 색을 볼 때는 번호의 높이를 5픽셀로 줄이고, 둘레 27픽셀의 가운데 값을 종이의 색으로 본다
LONG = 400  # 문제 글과 풀이를 한 번에 읽을 때의 최대 글자 수
WORDS = re.compile(r'[가-힣]{1,8}')
ASK = re.compile(r'[시지][오요]\s*[.,]?|\?')  # 문제가 끝나는 곳
LOOSE = re.compile(rf'(?<![=+\-×÷/(^:,가-힣\s]){BOX}\s*$|(?:^|\n)\s*{BOX}\s*(?=\n|$)')  # 식이나 글에 이어지지 않는 네모. 답을 쓰는 칸이 아니라 학생이 그린 ○나 그림이다


def find_tinted(image, digit, config):
    """말풍선처럼 종이와 색이 다른 곳의 (x0, y0, x1, y1) 목록을 반환한다. 말풍선 속 글자와 옆의 캐릭터를 칸으로 잘못 찾는 것을 막는다.

    가장자리로 갈수록 천천히 변하는 색은 세지 않는다.
    """
    size, far = UNIT / digit, 0
    color = cv2.GaussianBlur(cv2.cvtColor(image, cv2.COLOR_BGR2LAB).astype(np.float32), (0, 0), 0.1 * digit)
    color = cv2.resize(color, None, fx=size, fy=size, interpolation=cv2.INTER_AREA)
    for layer in (color[..., 1], color[..., 2]):
        part = np.clip((layer - 108) * 6, 0, 255).astype(np.uint8)  # 종이의 색(128)에 가까운 값을 여섯 배로 벌려 정수로 다룬다
        paper = cv2.medianBlur(cv2.copyMakeBorder(part, *[SPREAD] * 4, cv2.BORDER_REPLICATE), SPREAD)[SPREAD:-SPREAD, SPREAD:-SPREAD]
        far = far + ((part.astype(np.float32) - paper) / 6) ** 2
    tinted = cv2.morphologyEx((np.sqrt(far) > config['fill_tint']).astype(np.uint8), cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
    return [tuple(int(round(side / size)) for side in (x, y, x + wide, y + tall)) for x, y, wide, tall, _ in cv2.connectedComponentsWithStats(tinted)[2][1:].tolist()
            if wide >= 2.5 * UNIT and tall >= 0.7 * UNIT]


def measure_corner(dark, box):
    """네 모서리 가운데 가장 덜 채워진 곳이 변의 진하기의 몇 배인지 잰다. 네모는 모서리까지 선이 있고, 학생이 크게 그린 ○는 모서리가 비어 있다."""
    reach = max(int(round(0.22 * min(box.x1 - box.x0, box.y1 - box.y0))), 3)
    flat, steep = cv2.dilate(dark, np.ones((3, 1))), cv2.dilate(dark, np.ones((1, 3)))
    usual = np.median([np.median(line) for line in (flat[box.y0, box.x0:box.x1 + 1], flat[box.y1, box.x0:box.x1 + 1], steep[box.y0:box.y1 + 1, box.x0], steep[box.y0:box.y1 + 1, box.x1])])
    least = [min(dark[max(y - 1, 0):y + 2, columns].max(0).min(), dark[rows, max(x - 1, 0):x + 2].max(1).min())
             for y, rows in ((box.y0, slice(box.y0, box.y0 + reach)), (box.y1, slice(box.y1 - reach + 1, box.y1 + 1)))
             for x, columns in ((box.x0, slice(box.x0, box.x0 + reach)), (box.x1, slice(box.x1 - reach + 1, box.x1 + 1)))]
    return min(least) / max(usual, 1e-6)


def find_place(dark, box, digit, config):
    """작은 네모가 지수 자리의 칸이면 '^', 분수 자리의 칸이면 '/', 칸이 아니면 빈 글을 반환한다. 글자의 'ㅁ', 'ㅇ'이나 ①은 둘레에 다른 획이 붙어 있거나 글줄에 나란히 놓여 있다.

    지수 자리의 칸은 위아래가 비었고, 왼쪽 글자보다 번호 높이의 fill_raised배만큼 위에 있다. 분수 자리의 칸은 이보다 크고, 위나 아래 한쪽에만 긴 가로선이 있다.
    """
    (x0, y0, x1, y1), ink = box, dark > config['part_dark']
    near, far, reach = max(int(round(0.1 * digit)), 2), max(int(round(0.22 * digit)), 4), int(0.5 * digit)
    above, below, beside = (part.any(axis=axis).mean() if part.size else 0 for part, axis in (
        (ink[max(y0 - far, 0):max(y0 - near + 1, 0), x0:x1 + 1], 0), (ink[y1 + near:y1 + far + 1, x0:x1 + 1], 0), (ink[y0:y1 + 1, x1 + near:x1 + far + 1], 1)))
    ends = (slice(max(y0 - far, 0), max(y0 - near + 1, 0)), slice(y1 + near, y1 + far + 1))
    if beside > 0.65 or min(above, below) > 0.35 or any(all(ink[rows, side].any() for rows in ends) for side in (slice(max(x0 - 1, 0), x0 + 3), slice(max(x1 - 2, 0), x1 + 2))):  # 칸의 옆 변이 위아래로 더 이어지면 'ㅏ', 'ㅣ'다
        return ''
    if max(above, below) > 0.35:
        flat = cv2.dilate((dark > config['box_dark']).astype(np.uint8), np.ones((3, 1), np.uint8))
        lines = flat[max(y0 - reach, 0):max(y0 - near, 0), x0:x1 + 1] if above > below else flat[y1 + near:y1 + reach, x0:x1 + 1]
        barred = y1 - y0 >= 0.55 * digit and max(above, below) >= 0.8 and beside <= 0.35 and lines.size > 0 and lines.mean(axis=1).max() >= 0.95  # '떤'의 받침 자리는 이보다 작다
        return '/' if barred else ''
    top = max(y0 - int(0.3 * digit), 0)
    part = ink[top:y1 + int(1.1 * digit), max(x0 - int(1.2 * digit), 0):max(x0 - 1, 0)].astype(np.uint8)
    lefts = [(part.shape[1] - x - wide, top + y + tall / 2) for x, y, wide, tall, _ in cv2.connectedComponentsWithStats(part)[2][1:].tolist() if tall >= 0.35 * digit] if part.size else []
    gap, middle = min(lefts, default=(digit, 0))
    low, high = config['fill_raised']
    return '^' if gap <= 0.35 * digit and low <= (middle - (y0 + y1) / 2) / digit <= high else ''


def look_fills(shot, config):
    """사진 한 장에서 답을 적는 네모 칸을 찾는다. 말풍선과 그 오른쪽의 캐릭터, 학생이 그린 ○는 뺀다. 지수나 분수 자리의 작은 칸도 찾는다."""
    start = shot.mark[2] - shot.box[0] + 0.3 * shot.digit
    boxes = find_boxes(shot.image, shot.digit, start, config)
    small = find_boxes(shot.image, shot.digit, start, {**config, 'box_height': config['fill_small'], 'box_width': [config['fill_small'][0], config['box_width'][1]]})
    if not boxes and not small:
        return []
    dark, tinted = measure_dark(shot.image), find_tinted(shot.image, shot.digit, config)

    def is_real(box):
        """모서리까지 선이 있고 말풍선과 나란하지 않은 네모인지 본다."""
        return measure_corner(dark, box) >= config['fill_corner'] and not any(min(box.y1, y1) - max(box.y0, y0) > 0.4 * (box.y1 - box.y0) and box.x1 > x0 for x0, y0, _, y1 in tinted)

    boxes = [box for box in boxes if is_real(box)]  # 분수의 가로선을 변으로 본 큰 네모를 먼저 빼야 그 안의 진짜 칸이 남는다
    boxes += [box for box in small if not any(min(box.x1, x1) > max(box.x0, x0) and min(box.y1, y1) > max(box.y0, y0) for x0, y0, x1, y1 in boxes) and find_place(dark, box, shot.digit, config) and is_real(box)]
    return sort_boxes(boxes, shot.digit)


def has_fills(shots, config):
    """칸을 채우는 문제일 수 있는지 선명한 사진 네 장만 보고 빠르게 판단한다. 두 장 넘게 칸이 보여야 한다."""
    return sum(bool(look_fills(shot, config)) for shot in [shot for shot in pick_shots(shots, config) if shot.mark][:4]) > 1


def find_fills(clear, config):
    """같은 자리에 겹쳐 놓은 사진들(merge.clear_shots)에서 칸을 찾는다. 두 장 넘게 같은 자리에 있어야 한다."""
    def beside(one, two):
        """두 칸이 거의 겹치는지 본다."""
        return all(min(one[far], two[far]) - max(one[near], two[near]) > 0.6 * max(one[far] - one[near], two[far] - two[near]) for near, far in ((0, 2), (1, 3)))

    found = [look_fills(shot, config) for shot in clear]
    return [box for box in gather_boxes(found, clear[0].digit) if sum(any(beside(box, other) for other in boxes) for boxes in found) > 1]


def draw_letters(image, boxes, digit, letters):
    """칸을 테두리까지 지우고 가운데에 인쇄체 글자를 하나씩 그린 사진을 반환한다.

    테두리 밖으로는 1픽셀만 지운다. 2픽셀이면 '3a'나 '(□)'처럼 붙어 있는 글자가 잘려 '(□)'가 '|□|'로 읽히기도 한다.
    """
    clean, fine = empty_boxes(image, boxes, digit, [], 1), 8
    for (x0, y0, x1, y1), letter in zip(boxes, letters):
        wide, high, tall = x1 - x0 + 1, y1 - y0 + 1, min(max(0.62 * (y1 - y0), min(0.85 * (y1 - y0), 0.5 * digit)), 0.95 * digit) * fine
        scale, thick = tall / cv2.getTextSize(letter, cv2.FONT_HERSHEY_COMPLEX, 1, 2)[0][1], max(int(round(0.11 * tall)), 1)
        (across, down), _ = cv2.getTextSize(letter, cv2.FONT_HERSHEY_COMPLEX, scale, thick)
        layer = np.zeros((high * fine, wide * fine), np.uint8)
        cv2.putText(layer, letter, ((wide * fine - across) // 2, (high * fine + down) // 2), cv2.FONT_HERSHEY_COMPLEX, scale, 255, thick, cv2.LINE_AA)
        ink = cv2.resize(cv2.GaussianBlur(layer, (0, 0), 0.5 * fine), (wide, high), interpolation=cv2.INTER_AREA).astype(np.float32)[..., None] / 255
        clean[y0:y1 + 1, x0:x1 + 1] = (clean[y0:y1 + 1, x0:x1 + 1] * (1 - 0.72 * ink)).astype(np.uint8)
    return clean


def find_answer(image, digit, config):
    """답을 적는 밑줄 위에 쓴 글씨만 참인 배열을 반환한다. 쓴 것이 없으면 None이다.

    밑줄은 번호 높이의 3.3~8.5배로 길고 양쪽 끝에 세로선이 없다. 상자의 테두리는 이보다 길고, 분수의 가로선은 짧거나 바로 아래에 분모가 있다.
    """
    dark = measure_dark(image)
    ink, spilled = dark > config['part_dark'], np.zeros(dark.shape, bool)
    flat = cv2.dilate((dark > config['box_dark']).astype(np.uint8), np.ones((3, 1), np.uint8))  # 조금 기운 선도 이어진 것으로 본다
    lines, side = cv2.morphologyEx(flat, cv2.MORPH_OPEN, np.ones((1, int(2.5 * digit)), np.uint8)), max(int(0.8 * digit), 1)
    rest = ink & ~(cv2.dilate(lines, np.ones((3, 3), np.uint8)) > 0)
    _, label, _, middles = cv2.connectedComponentsWithStats(rest.astype(np.uint8))
    for x, y, wide, tall, _ in cv2.connectedComponentsWithStats(lines)[2][1:].tolist():
        ends = [flat[max(y - side, 0):y, max(edge - 2, 0):edge + 3].any(axis=1) for edge in (x, x + wide - 1)]
        under = rest[y + tall + int(0.15 * digit):y + tall + side, x + wide // 4:x + wide - wide // 4]
        if not 3.3 * digit <= wide <= 8.5 * digit or tall > 0.4 * digit or any(end.size and end.mean() > 0.8 for end in ends) or under.sum() > 0.05 * digit ** 2:
            continue
        good = (middles[:, 0] > x - 0.2 * digit) & (middles[:, 0] < x + wide + 0.2 * digit) & (middles[:, 1] > y - 1.1 * digit) & (middles[:, 1] < y + tall + 0.3 * digit)
        good[0] = False
        spilled |= good[label]
    return spilled if spilled.sum() > 0.05 * digit ** 2 else None


def read_answer(shots, text, pairs, read, config):
    """답을 적는 밑줄에 쓴 글씨를 읽어, 그것만 답으로 쓴 것처럼 만든 Reading을 반환한다. 쓴 것이 없으면 None이다. text는 문제다.

    글씨만 남긴 사진과 둘레를 그대로 둔 사진 두 가지를 읽는다. 뒤의 것은 pairs(문제를 통째로 읽은 것들)에 더해, 맞는 답이 한 번이라도 읽혔으면 틀렸다고 하지 않게 한다.
    """
    parts, scale = [], config['read_scale']
    for shot in shots:
        if (spilled := find_answer(shot.image, shot.digit, config)) is None:
            continue
        rows, columns = np.flatnonzero(spilled.any(axis=1)), np.flatnonzero(spilled.any(axis=0))
        edge = int(0.5 * shot.digit)
        spot = slice(max(rows[0] - edge, 0), rows[-1] + edge), slice(max(columns[0] - edge, 0), columns[-1] + edge)
        keep = cv2.GaussianBlur(cv2.dilate(spilled.astype(np.float32), np.ones((5, 5))), (0, 0), 0.8)[..., None]
        paper = np.percentile(shot.image[spot].reshape(-1, 3), 75, axis=0)
        for picture in (shot.image * keep + paper * (1 - keep), shot.image):
            parts.append(cv2.resize(picture[spot].astype(np.uint8), None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC))
    if len(parts) <= len(shots):  # 절반이 안 되는 사진에서만 보인 것은 번진 자국이다
        return None
    finals = [tidy(final, 0) for final in read(parts, LONG)]
    values = [say_values(read_values(final)) or None for final in finals]
    return Reading(text, vote_answer(values[::2], True), '', [*((text, value) for value in values[1::2]), *pairs], finals=tuple((text, clean(final, 2 * MOST_HANGUL)) for final in finals[::2]))


def cut_printed(shot, boxes, letters, config):
    """사진 하나에서 칸 자리에 글자를 그린 문제 사진을 만들어 [(지운 방법들, 사진)]을 반환한다. 말풍선과 답 자리에 쓴 글씨는 지운다.

    글씨가 칸 밖으로 넘쳤으면 칸 안만 지운 것(0)과 넘친 것까지 지운 것(1)을 따로 만든다. 넘친 획은 글자로 읽히고, 지우다가 옆의 기호까지 지우기도 하기 때문이다.
    """
    answer = find_answer(shot.image, shot.digit, config)
    image = shot.image if answer is None else wipe_ink(shot.image, answer, shot.digit)
    spilled = wipe_writing(image, boxes, shot.digit)
    made = []
    for ways, photo in [((0, 1), image)] if spilled is None else [((0,), image), ((1,), spilled)]:
        photo = draw_letters(photo, boxes, shot.digit, letters)
        for x0, y0, x1, y1 in find_tinted(shot.image, shot.digit, config):
            photo[max(y0, 0):y1, max(x0, 0):x1] = np.percentile(photo[max(y0, 0):y1, max(x0, 0):x1].reshape(-1, 3), 75, axis=0)
        made.append((ways, cv2.resize(photo, None, fx=config['read_scale'], fy=config['read_scale'], interpolation=cv2.INTER_CUBIC)))
    return made


def take_formulas(text):
    """글에서 수와 식만 이어 붙인다. 한글 한두 글자는 사진마다 다르게 읽히므로 투표할 때는 이것이 같은지 본다."""
    return ''.join(re.findall(r'(?<=\d)\.(?=\d)|[0-9a-zA-Z+\-×÷=/^()<>≤≥|□]', text))


def mend_brackets(text):
    """칸 옆에서 1이나 |로 읽힌 괄호를 고친다. 그래도 칸이 있는 줄에서 등호 한쪽의 괄호가 짝이 맞지 않으면 빈 글을 반환한다. 예: '=+1□-3)' → '=+(□-3)'"""
    rows = text.split('\n')
    for index, row in enumerate(rows):
        sides = row.split('=') if BOX in row else []
        for place, side in enumerate(sides):
            extra = side.count('(') - side.count(')')
            side = re.sub(rf'[1l|](?={BOX})', '(', side, count=-extra) if extra < 0 else re.sub(rf'(?<={BOX})[1l|]', ')', side, count=extra) if extra else side
            if side.count('(') != side.count(')'):
                return ''
            sides[place] = side
        rows[index] = '='.join(sides) if sides else row
    return '\n'.join(rows)


def take_boxes(text, number, letters, raised=''):
    """칸 자리의 글자(letters)를 □로 바꾼 글을 반환한다. 글자가 모두 차례대로 한 번씩 읽히지 않았거나 식이 깨졌으면 빈 글이다.

    raised는 지수 자리의 칸에 그린 글자들이다. 작아서 '2^{A×3}B'나 '2A×3B'로 읽히므로 지수로 바로잡는다.
    칸 바로 뒤의 숫자나 줄 끝의 부호('=□6', '=□!')는 인쇄된 것이 아니라 넘친 글씨이므로 뗀다. 칸 바로 앞의 숫자는 기호가 안 읽힌 것이라('2□') 믿지 않는다.
    """
    if raised:
        text = re.sub(rf'\^\{{([^{{}}]*[{raised}][^{{}}]*)\}}', r'\1', text)
    text = tidy(text.replace('\\therefore', '∴'), number).replace('°C', '℃')
    text = re.sub(rf'{BOX}\s*안에', '빈칸에', text)  # '다음 □ 안에 알맞은 수를'의 □는 답을 쓰는 칸이 아니다
    if [letter for letter in text if letter in letters] != list(letters) or BOX in text:
        return ''
    text = re.sub(rf'\^?([{raised}])', r'^\1', text) if raised else text
    text = re.sub(r'\s*\n\s*\^', '^', re.sub(f'[{letters}]', BOX, text))
    text = re.sub(r'(?<=\d)0[1l|]\s*[으므]로', '이므로', text)  # '×5이므로'가 '×501으로'로 읽혔다
    if '절' not in text and text.count('|') == 2 * text.count(f'|{BOX}|'):  # 괄호가 절댓값 기호로 읽히면 '3×(-2)+10'의 값이 달라진다
        text = text.replace(f'|{BOX}|', f'({BOX})')
    text = re.sub(rf'(?<=[\d)])x(?=\(?{BOX})', '×', text)  # '3×(□)'의 ×가 문자 x로 읽히기도 한다. 이 책에 '3x(□)'라는 곱은 없다
    if '\\' in text or re.search(r'(?:^|[(=+\-×÷,:])\^', text, re.M):  # 모르는 표시가 있거나 지수의 밑이 빠졌다. '3a^2b'가 '3\uwave(^2)'로 읽힌 일이 있다
        return ''
    text = mend_brackets(re.sub(rf'(?<==){BOX}(?=[a-z]=)', f'{BOX}, ', text))  # 'a-3=□ ∴ a=□'에서 ∴가 안 읽히면 '□a'로 붙는다
    return '' if re.search(rf'\d{BOX}', text) else re.sub(rf'(?<={BOX})(?:\d+|[!?;:\'"`>]+(?=\s|$))', '', text)


def settle_printed(votes):
    """읽은 글마다의 {수와 식: {(사진, 지운 방법)}}에서 믿을 수 있는 것을 고른다. 없으면 None이다.

    수와 식이 똑같은 글이 두 장 넘게, 온전히 읽힌 사진의 절반 넘게 나와야 한다. 글씨가 칸 밖으로 넘친 사진에서는 지운 방법 두 가지에서 모두 그렇게 읽혀야 한다.
    한 가지 방법에서는 식이 모두 깨졌으면('3×(-2)+10'의 괄호까지 지운 것) 남은 방법의 글이 세 장 넘게 모두 같을 때만 믿는다.
    """
    if not votes:
        return None
    key = max(votes, key=lambda key: len(votes[key]))
    photos, ways = ({side[place] for side in votes[key]} for place in (0, 1))
    whole, tried = ({side[place] for sides in votes.values() for side in sides} for place in (0, 1))
    sure = 2 * len(photos) > len(whole) and len(photos) > 1 if len(ways) > 1 else len(tried) == len(votes) == 1 and len(photos) > 2
    return key if sure else None


def read_printed(ready, number, letters, raised, read, config):
    """인쇄된 글을 읽어 칸을 □로 바꾼 글을 반환한다. 정하지 못하면 빈 글이다. ready는 [(Shot, Box 목록)]이고, 앞의 fill_photos장으로 정하지 못할 때만 나머지도 읽는다."""
    votes, texts, first = defaultdict(set), defaultdict(list), min(config['fill_photos'], len(ready))
    for group in (range(first), range(first, len(ready))):
        parts = [(index, ways, picture) for index in group for ways, picture in cut_printed(*ready[index], letters, config)]
        for (index, ways, _), text in zip(parts, read([picture for *_, picture in parts], LONG) if parts else ()):
            if text := take_boxes(text, number, letters, raised):
                votes[take_formulas(text)] |= {(index, way) for way in ways}
                texts[take_formulas(text)].append(text)
        if (key := settle_printed(votes)) is not None:
            return max(texts[key], key=texts[key].count)
    return ''


def read_entry(text, dash, after, letters, config, clear=False):
    """칸 하나를 읽은 글을 '-3', '3x', '교환' 같은 글로 바꾼다. 수나 식, 짧은 말이 아니면 None이다. 부호는 blank.find_sign으로 정한다. dash와 clear도 그것과 같다.

    after는 칸 바로 뒤에 인쇄된 글이다. 글씨가 칸을 넘으면 '5이므로'의 '이'나 '6x'의 x까지 함께 읽히므로 뗀다.
    letters는 인쇄된 글에 나오는 문자다. 그 밖의 문자가 읽혔으면 숫자를 잘못 읽은 것이다('zi').
    """
    text = re.sub(r'[\s□.,]|\\\\|_(?=[(]?[a-z])|^[=:]+|[=:]+$', '', tidy(text, 0)).replace('l', '1')  # 이 책에 문자 l과 o는 나오지 않는다
    text = re.sub(r'(?<=\d)[oO]|[oO](?=\d)', '0', text)
    if WORDS.fullmatch(text):
        return text
    if re.match('[가-힣℃]', after):
        text = re.sub(r'(?<=[0-9a-z)])[가-힣°℃|]+$', '', text)
    elif re.match('[a-z]', after):
        text = re.sub(rf'(?<=[0-9a-z)])\(?{after[0]}\)?$', '', text)
    if (value := read_value(text, dash, config, clear)) is not None:
        return ('+' if text[:1] == '+' else '') + str(value)  # +를 남겨야 '+7'과 '47'로 갈렸을 때 어느 쪽인지 안다
    plain = text.lstrip('+-')
    found, sign = set(re.findall('[a-z]', plain)), find_sign(text[:1], plain, dash, config, clear)
    return ('-' if sign < 0 else '') + plain if found and found <= letters and sign and re.fullmatch(r'[0-9a-z+\-×÷/^()]+', plain) else None


def settle_entry(whole, bare, writings, after, config):
    """칸 하나를 여러 번 읽은 글로 Entry를 만든다. whole과 bare는 boxes.Writing의 photo와 picture에서 읽은 것이고, after는 칸 뒤에 인쇄된 글이다.

    칸 뒤의 글자가 '이다'처럼 ㅇ으로 시작하면 7이 70이나 701로 읽히기도 한다. 그런 끝자리를 뗀 것도 others에 넣어, 맞은 답을 틀렸다고 하지 않게 한다.
    """
    def pick(values):
        """같은 뜻인 것('0.5'와 '1/2')을 한 가지로 적어 투표한다."""
        names = {canon(value): value for value in reversed(values) if value is not None}
        return settle([value if value is None else names[canon(value)] for value in values], config)

    values, ringed = {value for value in (*whole, *bare) if value is not None}, re.match('[아-잏℃]', after)
    return Entry(pick(whole), pick(bare), frozenset(values | {re.sub(r'(?<=.)(?:01?|10?)$', '', value) for value in values if ringed}),
                 bool(np.median([writing.front for writing in writings]) >= config['blank_front']), 2 * sum(writing.full for writing in writings) >= len(writings))


def read_entries(ready, text, read, config):
    """칸마다 쓴 것을 읽어 Entry 목록을 반환한다. 세 장에서 두 가지로 똑같이 읽힌 칸은 남은 사진에서 읽지 않는다. text는 칸이 □인 인쇄된 글이다."""
    afters, letters = re.split(BOX, re.sub(r'[ \t]', '', text))[1:], set(re.findall('[a-z]', text))
    followed = [None if after[:1] in tuple(',.:;∴') else after[:1] not in ('', '\n') for after in afters]  # 쉼표처럼 작은 것은 글씨에 붙어도 읽히지 않지만, 그 뒤에 다른 글자가 있다
    entries, left = [None] * len(afters), range(len(afters))
    whole, bare, writings, empty = ([[] for _ in afters] for _ in range(4))
    for group in (ready[:config['read_photos']], ready[config['read_photos']:]):
        for spot, clear, alone, writing in read_written(group, left, read, config, followed) if left else ():
            if writing.picture is None:
                empty[spot].append(True)
                continue
            whole[spot].append(read_entry(clear, writing.dash, afters[spot], letters, config, True))
            bare[spot].append(read_entry(alone, writing.dash, afters[spot], letters, config))
            writings[spot].append(writing)
        for spot in left:
            entries[spot] = settle_entry(whole[spot], bare[spot], writings[spot], afters[spot], config) if len(empty[spot]) <= len(bare[spot]) else EMPTY
        left = [spot for spot in left if entries[spot].seen is None or entries[spot].seen != entries[spot].alone]
    return entries


def is_supported(text, wholes):
    """인쇄된 글(text)의 물음에 나온 수들이 문제를 통째로 읽은 글들(wholes)에서도 가장 많이 읽혔는지 본다. 견줄 글이 없으면 참이다.

    칸을 지운 사진에서 'b=3일 때'가 모두 'b=300'으로 읽혀, 맞은 답을 틀렸다고 한 일이 있다.
    """
    def take_numbers(whole):
        """물음까지의 수를 차례대로 뽑는다. 맨 앞의 문제 번호('01')는 뺀다. 물음이 없으면 None이다."""
        ends = list(ASK.finditer(whole.split(BOX)[0]))
        return tuple(re.findall(r'\d+', re.sub(r'^\s*0\d', '', whole[:ends[-1].end()]))) if ends else None

    numbers, counts = take_numbers(text), Counter(filter(None, map(take_numbers, wholes)))
    return not numbers or not counts or counts[numbers] == max(counts.values())


def split_statement(text, wholes):
    """인쇄된 글(text)에서 (문제, 문제가 빠지지 않은 글)을 구한다. 예: '72의 약수의 개수를 구하시오.\n72=2^3×3^2이므로 (□+1)×(□+1)=□' → '72의 약수의 개수를 구하시오.'

    '빈칸에 알맞은 수를 써넣으시오'처럼 칸이 문제의 일부면 모두 문제다. 묻는 말이 없으면('x-2=3x+4, x-a=4') 한글이나 칸이 나오기 전까지다.
    모델이 첫 줄을 빠뜨리기도 한다. 그러면 문제를 통째로 읽은 글들(wholes)에서 두 장 넘게 똑같이 읽힌 물음을 앞에 붙인다.
    """
    head = text.split(BOX)[0]
    if '빈칸' in head:
        return text, text
    if ends := list(ASK.finditer(head)):
        return head[:ends[-1].end()].strip(), text
    asked = Counter(whole[:ends[-1].end()].strip() for whole in wholes if BOX not in whole and (ends := list(ASK.finditer(whole)))).most_common(1)
    if asked and asked[0][1] > 1:
        return asked[0][0], f'{asked[0][0]}\n{text}'
    rows = text.split('\n')
    first = next((index for index, row in enumerate(rows) if re.search(f'[가-힣{BOX}]', row)), len(rows))
    return '\n'.join(rows[:first]).strip() or text, text


def read_fill(shots, number, reading, read, config):
    """칸을 채우는 문제를 읽어 Reading을 반환한다. text는 문제, fills는 인쇄된 풀이까지 있는 Fill이다. 그런 문제가 아니거나 글을 정하지 못하면 None이다.

    reading은 문제를 통째로 읽은 Reading이고, read는 (사진 목록, 최대 글자 수)를 받아 글 목록을 돌려주는 함수다.
    """
    if not (clear := clear_shots(shots, config)) or not (boxes := find_fills(clear, config)):
        return None
    letters = ''.join(letter for letter in LETTERS if not any(letter in text for text, _ in reading.pairs))[:len(boxes)]  # 문제에 나오는 점 A, B와 헷갈리지 않게 한다
    if len(letters) < len(boxes):
        return None
    photos = [*clear, *(shot for shot in pick_shots(shots, config) if shot.mark)][:config['blank_reads'] + 2]
    ready = [(shot, moved) for shot, moved in zip(photos, carry_boxes(clear[0], boxes, photos)) if moved][:config['blank_reads']]
    raised = ''.join(letter for letter, box in zip(letters, boxes) if box.y1 - box.y0 < config['fill_small'][1] * clear[0].digit
                     and any(find_place(measure_dark(shot.image), box, shot.digit, config) == '^' for shot in clear))
    if len(ready) < config['read_photos'] or not (text := read_printed(ready, number, letters, raised, read, config)):
        return None
    real = [index for index, after in enumerate(text.split(BOX)[1:]) if not after.lstrip().startswith('안에')]  # '□ 안에 알맞은 수'의 □는 답을 쓰는 칸이 아니다
    text = re.sub(rf'{BOX}\s*안에', '빈칸에', text)
    if not real or LOOSE.search(text):
        return None
    entries = read_entries([(shot, [boxes[index] for index in real]) for shot, boxes in ready], text, read, config)
    written = ', '.join('?' if entry.seen is None else entry.seen for entry in entries) if any(entry != EMPTY for entry in entries) else ''
    wholes = [whole for whole, _ in reading.pairs]
    supported, (statement, text) = is_supported(text, wholes), split_statement(text, wholes)
    pairs = () if written else reading.pairs  # 칸에도 썼으면 통째로 읽은 글의 답은 칸에 쓴 것이다. 밑줄의 답이 틀려도 맞는 답이 읽힌 것으로 보게 된다
    final = read_answer([shot for shot, _ in ready[:config['fill_photos']]], statement, pairs, read, config)
    if (written or final) and not supported:  # 모두 비었으면 글을 잘못 읽었어도 안 푼 것이다
        return None
    return Reading(statement, written, '', reading.pairs, fills=Fill(text, tuple(entries), final))
