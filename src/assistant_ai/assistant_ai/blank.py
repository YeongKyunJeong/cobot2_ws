"""풀이 과정의 네모 칸(□)을 채우는 문제에서 칸마다 쓴 것을 읽고, 들어갈 값을 계산해 견준다. ROS와 OCR 모델을 직접 부르지 않는다.

예: 130쪽 01번 '-2×□+1=9-a×□, 2a=□ ∴ a=□'. 인쇄된 식은 칸 안을 지운 사진에서 읽는다. 칸에 쓴 글씨는 두 가지로 잘라 읽는다.
칸을 그대로 자르면 테두리를 넘어간 6을 7로 읽고, 테두리를 지우고 글씨만 남기면 오른쪽 아래로 넘친 -3이 깨진다. 서로 다른 글씨에서 틀리므로 견주어 정한다.
"""
import re
import unicodedata
from collections import Counter, defaultdict, namedtuple
from itertools import accumulate
from os.path import commonprefix

import cv2
import numpy as np

from assistant_ai.boxes import DIGIT, SCALE, Box, empty_boxes, find_boxes, gather_boxes, split_rows, take_writing, wipe_writing
from assistant_ai.equation import evaluate, find_phases, gap, put, root
from assistant_ai.marking import measure_dark
from assistant_ai.merge import carry_spots, clear_shots
from assistant_ai.multiple import is_same
from assistant_ai.vote import tidy

# right는 칸에 들어갈 값, value는 학생이 쓴 값(비었으면 '', 정하지 못했으면 None), mark는 맞음 'O', 틀림 'X', 빔 '', 알 수 없음 None이다
Blank = namedtuple('Blank', 'right value mark')
ALIKE = {'b': '6', 'l': '1', 'I': '1', '|': '1', 'O': '0', 'o': '0', 'S': '5', 's': '5', 'z': '2', 'Z': '2', 'q': '9', 'g': '9'}  # 손으로 쓴 숫자가 글자로 읽힌 것


def find_known(problem):
    """문제에 나오는 문자마다의 값을 {문자: 값}으로 구한다. 풀 수 없으면 ValueError다. 예: 'x-2=3x+4, x-a=4' → {'x': -3, 'a': -7}"""
    text = re.sub(r'\s', '', problem).rstrip('.')
    known = {letter: root(gap(equation), letter) for _, letter, equation in find_phases(text)}
    if given := re.search(r'해가x=([-+\d./]+)일때', text):
        known['x'] = evaluate(given[1])
    return known


def find_steps(text):
    """칸 안을 지운 사진에서 읽은 글에서 □가 있는 식만 차례로 뽑아 (식들, 그 식의 □가 글 전체에서 몇 번째 □인지, 글 전체의 □의 수)를 반환한다.

    예: '2a=□ ∴a=□' → (('2a=□', 'a=□'), (0, 1), 2)
    등호 뒤의 칸에 붙은 숫자는 칸 밖으로 넘친 글씨라 뺀다. 예: 'a=□7' → 'a=□'
    """
    text = re.sub(r'[☐▢◻◽⬜❏❑⊆⊂⊏⊑]|\\(?:Box|square)(?![a-z])', '□', text)  # 글씨가 닿은 네모는 ⊆로도 읽힌다
    text = tidy(re.sub(r'(?<==)(\s*□)\s+(?=[a-z])', r'\1\n', text), 0).replace('∴', '\n')
    text = re.sub(r'(?<![=×x])□\s+(?=[a-z]\s*=)', '□', text)  # 넘친 글씨와 함께 지워진 기호의 자리다. '□ a=4' → '□a=4'
    text = re.sub(r'(?<==□)\s*(?=[a-z]\s*=)', '\n', text)  # 한 줄에 나란히 적힌 두 식을 나눈다
    steps, spots = [], []
    for found in re.finditer(r'[^\s가-힣,，、:①-⑳]+', text):
        if '□' in found[0] and '=' in found[0]:
            first, step = text[:found.start()].count('□'), re.sub(r'(?<==□)\d+$|(?<==)\d+(?=□$)', '', found[0].rstrip('.'))
            steps.append(re.sub('x(?=□)', '×', step))  # 칸 바로 앞의 ×는 x로 읽히기도 한다
            spots += range(first, first + step.count('□'))
    return tuple(steps), tuple(spots), text.count('□')


def mend_step(step, problem, known):
    """주어진 해나 앞에서 구한 해를 넣는 줄이면, 넘친 글씨 때문에 빠지거나 더 읽힌 기호 하나를 문제의 식을 보고 바로잡는다. 예: 문제에 x-a=4가 있으면 '□a=4' → '□-a=4'"""
    for name, _, equation in find_phases(re.sub(r'\s', '', problem).rstrip('.')):
        goal = equation.replace(f'({known["x"]})', '□') if name in ('substitute', 'put') else ''
        one, other = step.replace('×', ''), goal
        same = len(commonprefix([one, other]))
        same += min(len(commonprefix([one[same:][::-1], other[same:][::-1]])), min(len(one), len(other)) - same)
        if '□' in goal and max(len(one), len(other)) - same <= 1:
            return re.sub(r'(?<=[\da-z)])□', '×□', goal)
    return step


def fill_step(step, problem, known):
    """식의 칸마다 들어갈 값을 계산해 목록으로 반환한다. 정할 수 없으면 ValueError다.

    칸이 하나면 문자의 값을 넣어 푼다. 여러 개면 모두 같은 수를 넣는 식(주어진 해를 대입하는 줄)일 때만 다룬다.
    칸에 숫자가 바로 붙은 식은 사이의 기호가 지워졌거나 넘친 글씨가 읽힌 것이다.
    """
    if re.search(r'□\d|\d□', step):
        raise ValueError('칸에 숫자가 붙은 식')
    letter = next(letter for letter in 'bcdefgh' if letter not in step and letter not in known)
    value = gap(step.replace('□', letter))
    for name, number in known.items():
        value = put(value, name, number)
    right, count = root(value, letter), step.count('□')
    if count > 1:
        phases = [equation for _, _, equation in find_phases(re.sub(r'\s', '', problem).rstrip('.'))]
        if not any(is_same(step.replace('□', f'({right})'), equation) for equation in phases):
            raise ValueError('칸마다 다른 것이 들어갈 수 있음')
    return [right] * count


def find_rights(problem, steps):
    """칸마다 들어갈 값을 차례로 계산한다. 하나라도 정할 수 없으면 빈 목록이다."""
    try:
        known = find_known(problem)
        return [right for step in steps for right in fill_step(step, problem, known)]
    except (ValueError, ZeroDivisionError, StopIteration):
        return []


def read_value(text, dash, config):
    """칸 하나를 읽은 글을 값으로 바꾼다. 수가 아니면 None이다. 부호는 글이 아니라 맨 앞 가로획의 길이 dash로 정한다.

    음의 부호가 테두리나 숫자에 붙으면 읽는 모델이 자주 빠뜨린다. 거꾸로 부호로 읽었는데 가로획이 없으면 어느 쪽인지 알 수 없다.
    """
    text = unicodedata.normalize('NFKC', tidy(text, 0))  # ②나 ⑵로 읽힌 것도 2다
    text = re.sub(r'\\|circled|[\s()\[\]□.]', '', text).lstrip('=:×÷')
    plus, minus, text = text.startswith('+'), text[:1] in ('-', '−'), text.lstrip('+-−')
    text = ALIKE.get(text, text)
    low, high = config['blank_dash']
    if not re.fullmatch(r'\d+(?:/\d+)?', text) or not plus and (low if not minus else -1) < dash < high:
        return None
    try:
        return evaluate(text) * (-1 if dash >= high and not plus else 1)
    except (ValueError, ZeroDivisionError):
        return None


def settle(values, config):
    """여러 사진에서 읽은 값에서 하나를 정한다. 못 읽은 것(None)을 빼고 셋보다 적거나 갈리면 None이다.

    테두리에 붙은 획은 빠지기만 하고 생기지는 않는다. 그래서 12와 2가 섞여 읽히면 2는 12에서 1을 놓친 것으로 본다. -3과 3이 섞여도 같다.
    """
    counts = Counter(value for value in values if value is not None)
    known = sum(counts.values())
    for value, count in counts.most_common():
        if 3 * count >= known:
            count += sum(other for short, other in counts.items() if len(str(short)) < len(str(value)) and str(value).endswith(str(short).lstrip('-')))
        if known >= 3 and count >= config['blank_share'] * known:
            return value
    return None


def judge(right, whole, bare, config, front=0):
    """칸 하나를 채점해 Blank를 반환한다. whole과 bare는 칸을 그대로 자른 사진과 글씨만 떼어 낸 사진에서 읽은 값의 목록이다.

    둘이 다르면 테두리에 가려지지 않은 bare를 믿는다. 틀렸다고 하려면 둘이 같은 값이고, 맞는 값은 한 번도 안 읽혀야 한다.
    front는 boxes.Writing의 값이다. 부호만 다르고 칸의 왼쪽이 글씨만큼 진하면, 부호를 등호 위에 겹쳐 써서 안 보인 것일 수 있다.
    """
    seen, alone = settle(whole, config), settle(bare, config)
    if None not in (seen, alone) and seen != alone and str(seen).endswith(str(alone).lstrip('-')):
        alone = None  # 테두리에 겹쳐 쓴 12의 1을 테두리와 함께 지운 것일 수 있다
    if right == alone or alone is None and right == seen and right in bare:
        return Blank(right, right, 'O')
    hidden = alone == -right and front >= config['blank_front']
    return Blank(right, alone, 'X') if None is not alone == seen and right not in (*whole, *bare) and not hidden else Blank(right, None, None)


def look_boxes(shots, config):
    """사진마다 칸을 찾아 [(Shot, Box 목록)]을 반환한다. 칸이 많이 보인 사진이 앞이고, 같으면 크고 선명한 것이 앞이다."""
    ranked = sorted((shot for shot in shots if shot.mark), key=lambda shot: -shot.sharp * shot.digit ** 2)
    seen = [(shot, find_boxes(shot.image, shot.digit, shot.mark[2] - shot.box[0] + 0.3 * shot.digit, config)) for shot in ranked]
    return sorted((one for one in seen if one[1]), key=lambda one: -len(one[1]))


def cut_row(photo, row, slope, digit, scale):
    """줄 하나의 칸들(row)이 있는 띠만 잘라 scale배로 키운다. slope는 줄의 기울기다. 기울어진 채로 자르면 윗줄이나 아랫줄이 끼어든다."""
    level, tall = np.mean([box.y0 + box.y1 - slope * (box.x0 + box.x1) for box in row]) / 2, max(box.y1 - box.y0 for box in row) / 2 + 0.3 * digit
    flat = cv2.warpAffine(photo, np.float32([[1, 0, 0], [-slope, 1, 0]]), photo.shape[1::-1], flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    return cv2.resize(flat[max(int(level - tall), 0):int(level + tall) + 1], None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)


def cut_rows(shot, boxes, spans, config):
    """사진 하나에서 줄마다 칸을 비우고 잘라 [(줄, 지운 방법들, 자른 사진)]을 반환한다. spans는 {줄: 그 줄에 있는 칸의 범위}다.

    글씨가 칸 밖으로 넘쳤으면 칸 안만 지운 것(0)과 넘친 것까지 지운 것(1)을 따로 만든다. 넘치지 않았으면 둘이 같으므로 한 장만 만든다.
    """
    rows = [row for row in split_rows(boxes, shot.digit) if len(row) > 1]
    slope = np.median([(row[-1].y0 + row[-1].y1 - row[0].y0 - row[0].y1) / (row[-1].x0 + row[-1].x1 - row[0].x0 - row[0].x1) for row in rows]) if rows else 0
    spilled = wipe_writing(shot.image, boxes, shot.digit)
    photos = [((0, 1), shot.image)] if spilled is None else [((0,), shot.image), ((1,), spilled)]
    return [(row, ways, cut_row(empty_boxes(photo, boxes, shot.digit, boxes[span]), boxes[span], slope, shot.digit, config['read_scale']))
            for row, span in spans.items() for ways, photo in photos]


def read_rows(ready, problem, read, config):
    """칸이 있는 줄을 읽어 (□가 있는 식들, 그 식의 □가 몇 번째 칸인지)를 반환한다. 정하지 못한 줄이 하나라도 있으면 ((), [])다.

    ready는 [(Shot, Box 목록)]이고 칸의 차례는 사진마다 같다. 줄마다 사진 두 장에서 똑같이 읽히고 그 줄의 칸이 모두 식에 있어야 한다. 식이 없는 줄은 말풍선이나 캐릭터를 칸으로 잘못 찾은 것이다.
    글씨가 칸 밖으로 넘쳤으면 넘친 것까지 지운 사진과 칸 안만 지운 사진에서도 똑같이 읽혀야 한다.
    앞의 것은 '□+2a=7'의 +까지 지울 수 있고, 뒤의 것은 넘친 획이 글자로 읽힐 수 있다. 하나만 믿으면 맞은 답을 틀렸다고 하게 된다.
    """
    known, rows = find_known(problem), split_rows(ready[0][1], ready[0][0].digit)
    spans = {row: slice(end - len(rows[row]), end) for row, end in enumerate(accumulate(len(boxes) for boxes in rows))}
    votes, equal, settled = defaultdict(set), set(), {}  # settled는 {줄: (□가 있는 식들, 그 식의 □가 그 줄의 몇 번째 칸인지)}
    for first, last in ((0, 2), *((index, index + 1) for index in range(2, config['max_photos']))):  # 두 장은 언제나 필요하므로 한 번에 읽는다
        if not (left := {row: span for row, span in spans.items() if row not in settled}):
            break
        parts = [(index, *part) for index, (shot, boxes) in enumerate(ready[first:last], first) for part in cut_rows(shot, boxes, left, config)]
        for (index, row, ways, _), text in zip(parts, read([picture for *_, picture in parts])):
            found, spots, count = find_steps(text)
            equal |= {row} if '=' in text else set()
            if text and (count == len(rows[row]) == len(spots) or not found):
                steps = tuple(mend_step(step, problem, known) for step in found)
                votes[row, steps, spots] |= {(index, way) for way in ways}
                if all(len(set(sides)) > 1 for sides in zip(*votes[row, steps, spots])):
                    settled.setdefault(row, (steps, spots))
    found, places = (), []
    for row, span in spans.items():
        steps, spots = settled.get(row, ((), ()))
        if row in equal and not steps:
            return (), []
        found, places = found + steps, places + [span.start + spot for spot in spots]
    return found, places


def carry_boxes(base, boxes, shots):
    """base에서 찾은 칸들을 다른 사진들로 옮겨 사진마다 Box 목록을 차례로 구한다. 맞추지 못했거나 칸이 사진 밖으로 나간 사진은 빈 목록이다."""
    corners = [spot for box in boxes for spot in ((box.x0, box.y0), (box.x1, box.y0), (box.x1, box.y1), (box.x0, box.y1))]
    for shot, spots in zip(shots, carry_spots(base, corners, shots)):
        sides = [(four[[0, 3], 0].mean(), four[:2, 1].mean(), four[1:3, 0].mean(), four[2:, 1].mean()) for four in spots.reshape(-1, 4, 2)] if spots is not None else []
        inside = all(min(x0, y0) >= 0 and x1 < shot.image.shape[1] and y1 < shot.image.shape[0] and min(x1 - x0, y1 - y0) > 0.5 * shot.digit for x0, y0, x1, y1 in sides)
        yield [Box(*(int(round(float(side))) for side in four)) for four in sides] if inside else []


def read_blanks(problem, shots, read, config):
    """칸을 채우는 문제를 채점해 칸마다의 Blank를 차례로 반환한다. 그런 문제가 아니거나 들어갈 값을 모르면 빈 목록이다.

    read는 자른 사진의 목록을 한 번에 읽어 글 목록을 돌려주는 함수다. 세 장에서 맞게 읽힌 칸은 남은 사진에서 읽지 않는다.
    테두리는 흐려서 한 장에서는 칸을 다 찾지 못할 때가 많다. 그래서 여러 장을 겹친 사진에서 먼저 찾고, 찾은 자리를 다른 사진으로 옮긴다.
    """
    seen = look_boxes(shots, config)
    if len(seen) < 2:
        return []
    clear = clear_shots(shots, config)
    base, found = (clear[0], gather_boxes([boxes for _, boxes in look_boxes(clear, config)], clear[0].digit)) if clear else seen[0]
    if not found:  # 한 장씩에서만 보인 것은 획이 우연히 이룬 네모다
        return []
    own = {id(shot): boxes for shot, boxes in seen if len(boxes) == len(found)}
    photos = [*clear, *(shot for shot, _ in seen)][:config['blank_reads'] + 2]
    ready = [(shot, boxes) for shot, moved in zip(photos, carry_boxes(base, found, photos)) if (boxes := moved or own.get(id(shot)))][:config['blank_reads']]
    try:
        steps, places = read_rows(ready, problem, read, config) if len(ready) >= config['read_photos'] else ((), [])
    except ValueError:  # 푸는 차례를 모르는 문제다
        return []
    if not (rights := find_rights(problem, steps)):
        return []
    whole, bare, fronts, empty = [[] for _ in rights], [[] for _ in rights], [[] for _ in rights], Counter()
    blanks, left = [None] * len(rights), range(len(rights))  # left는 아직 맞다고 정하지 못한 칸이다
    for group in (ready[:config['read_photos']], ready[config['read_photos']:]):
        if not left:
            break
        parts = []  # (칸, 떼어 낸 글씨, 칸을 그대로 자른 사진)
        for shot, boxes in group:
            boxes = [boxes[place] for place in places]
            dark, scale = measure_dark(shot.image), DIGIT * SCALE / shot.digit
            for spot in left:
                writing = take_writing(dark, boxes[spot], shot.digit, boxes)
                if writing.picture is None:
                    empty[spot] += 1
                    continue
                x0, y0, x1, y1 = writing.area
                parts.append((spot, writing, cv2.resize(shot.image[y0:y1, x0:x1], None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)))
        texts = read([picture for _, writing, part in parts for picture in (part, writing.picture)])
        for (spot, writing, _), as_is, alone in zip(parts, texts[::2], texts[1::2]):
            whole[spot].append(read_value(as_is, writing.dash, config))
            bare[spot].append(read_value(alone, writing.dash, config))
            fronts[spot].append(writing.front)
        for spot in left:
            blanks[spot] = (judge(rights[spot], whole[spot], bare[spot], config, np.median(fronts[spot] or [0])) if empty[spot] <= len(bare[spot])
                            else Blank(rights[spot], '', ''))
        left = [spot for spot in left if blanks[spot].mark != 'O']
    return blanks
