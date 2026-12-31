"""풀이 과정의 네모 칸(□)을 채우는 문제에서 칸마다 쓴 것을 읽고, 들어갈 값을 계산해 견준다. ROS와 OCR 모델을 직접 부르지 않는다.

예: 130쪽 01번 '-2×□+1=9-a×□, 2a=□ ∴ a=□'. 인쇄된 식은 칸 안을 지운 사진에서 읽는다. 칸에 쓴 글씨는 두 가지로 잘라 읽는다.
칸을 그대로 자르면 테두리를 넘어간 6을 7로 읽고, 테두리를 지우고 글씨만 남기면 오른쪽 아래로 넘친 -3이 깨진다. 서로 다른 글씨에서 틀리므로 견주어 정한다.
"""
import re
import unicodedata
from collections import Counter, namedtuple

import cv2
import numpy as np

from assistant_ai.boxes import DIGIT, SCALE, empty_boxes, find_boxes, take_writing
from assistant_ai.equation import evaluate, find_phases, gap, put, root
from assistant_ai.marking import measure_dark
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
    """칸 안을 지운 사진에서 읽은 글에서 □가 있는 식만 차례로 뽑는다. 예: '2a=□ ∴a=□' → ['2a=□', 'a=□']"""
    text = re.sub(r'(?<=□)\s*(?=[a-z]\s*=)', '\n', tidy(text, 0).replace('∴', '\n'))  # 한 줄에 나란히 적힌 두 식을 나눈다
    steps = [step for step in re.findall(r'[^\s가-힣,:①-⑳]+', text) if '□' in step and '=' in step]
    return tuple(re.sub('x(?=□)', '×', step).rstrip('.') for step in steps)  # 칸 바로 앞의 ×는 x로 읽히기도 한다


def fill_step(step, problem, known):
    """식의 칸마다 들어갈 값을 계산해 목록으로 반환한다. 정할 수 없으면 ValueError다.

    칸이 하나면 문자의 값을 넣어 푼다. 여러 개면 모두 같은 수를 넣는 식(주어진 해를 대입하는 줄)일 때만 다룬다.
    """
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


def match_count(boxes, count, config):
    """칸을 count개로 맞춘다. 하나 많으면 칸이 아닐 것 같은 것을 뺀다. 맞출 수 없으면 빈 목록이다."""
    if len(boxes) == count + 1:
        odd = max(boxes, key=lambda box: box.odd)
        boxes = [box for box in boxes if box != odd] if odd.odd >= config['blank_odd'] else boxes
    return boxes if len(boxes) == count else []


def read_steps(seen, read, config):
    """칸이 있는 줄에 인쇄된 식을 정한다. 사진 두 장에서 똑같이 읽히고 □의 수가 찾은 칸의 수와 맞아야 한다. 없으면 빈 묶음이다."""
    votes = Counter()
    for shot, boxes in seen[:config['max_photos']]:
        top, bottom = min(box.y0 for box in boxes), max(box.y1 for box in boxes)  # 칸이 있는 줄만 읽는다
        photo = empty_boxes(shot.image, boxes, shot.digit)[max(int(top - 0.8 * shot.digit), 0):int(bottom + 0.8 * shot.digit)]
        steps = find_steps(read(cv2.resize(photo, None, fx=config['read_scale'], fy=config['read_scale'], interpolation=cv2.INTER_CUBIC)))
        if match_count(boxes, ''.join(steps).count('□'), config):
            votes[steps] += 1
            if votes[steps] > 1:
                return steps
    return ()


def read_blanks(problem, shots, read, config):
    """칸을 채우는 문제를 채점해 칸마다의 Blank를 차례로 반환한다. 그런 문제가 아니거나 들어갈 값을 모르면 빈 목록이다.

    read는 자른 사진을 읽는 함수다. 모든 칸이 맞게 읽히면 남은 사진은 읽지 않는다.
    """
    seen = look_boxes(shots, config)
    steps = read_steps(seen, read, config) if len(seen) > 1 else ()
    if not (rights := find_rights(problem, steps)):
        return []
    ready = [(shot, found) for shot, boxes in seen if (found := match_count(boxes, len(rights), config))][:config['blank_reads']]
    whole, bare, fronts, empty, blanks = [[] for _ in rights], [[] for _ in rights], [[] for _ in rights], Counter(), []
    for index, (shot, boxes) in enumerate(ready, 1):
        dark, scale, edge = measure_dark(shot.image), DIGIT * SCALE / shot.digit, int(0.3 * shot.digit)
        for spot, box in enumerate(boxes):
            writing = take_writing(dark, box, shot.digit)
            if writing.picture is None:
                empty[spot] += 1
                continue
            part = shot.image[max(box.y0 - edge, 0):box.y1 + edge + 1, max(box.x0 - edge, 0):box.x1 + edge + 1]
            whole[spot].append(read_value(read(cv2.resize(part, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)), writing.dash, config))
            bare[spot].append(read_value(read(writing.picture), writing.dash, config))
            fronts[spot].append(writing.front)
        blanks = [judge(right, whole[spot], bare[spot], config, np.median(fronts[spot] or [0])) if 2 * empty[spot] <= index else Blank(right, '', '')
                  for spot, right in enumerate(rights)]
        if index >= config['read_photos'] and all(blank.mark == 'O' for blank in blanks):
            break
    return blanks if len(ready) >= config['read_photos'] else []
