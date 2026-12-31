"""문제를 읽은 글에서 선택지 ①~⑤가 다 있는지 세고, 빠졌으면 선택지만 잘라 다시 읽는다. ROS와 OCR 모델을 직접 부르지 않는다."""
import re

import cv2

from assistant_ai.problems import find_ink, find_rows

MARKS = '①②③④⑤'
ROOT = re.compile(r'\\sqrt\{((?:[^{}]|\{[^{}]*\})*)\}|√')  # 이 책에는 제곱근이 없다


def fix_marks(text):
    """동그라미 번호를 ①~⑤로 맞춘다. 다섯 개 중 하나만 다르면 체크에 덮여 잘못 읽힌 것으로 보고 빠진 번호로 고친다.

    번호에 겹친 체크(✓)는 제곱근으로 읽히기도 한다. '(1)'이 있는 문제의 ②는 소문항 (2)를 잘못 읽은 것이다.
    """
    text = re.sub(r'\\textcircled\{([1-5])\}', lambda found: MARKS[int(found[1]) - 1], text)
    seen = re.findall('[⓪①-⑳]', text)
    lost = [mark for mark in MARKS if mark not in seen]
    if '(1)' in text and '①' in lost:
        return re.sub('[②-⑤]', lambda found: f'({MARKS.index(found[0]) + 1})', text)
    if len(seen) == 4 and len(lost) == len(ROOT.findall(text)) == 1:
        return ROOT.sub(lambda found: lost[0] + (found[1] or ''), text)
    if len(seen) != 5 or len(lost) != 1:
        return text
    if odd := [one for one in seen if one not in MARKS]:
        return text.replace(odd[0], lost[0])
    if sum(one == mark for one, mark in zip(seen, MARKS)) == 4:  # 같은 번호가 두 번 읽혔다. 순서대로 다시 적는다
        marks = iter(MARKS)
        return re.sub(f'[{MARKS}]', lambda _: next(marks), text)
    return text


def split_choices(text):
    """읽은 글을 (문제 글, 선택지 글)로 나눈다. 선택지는 마지막 ①부터 끝까지이고 없으면 빈 글이다. 뒤에 쓴 손글씨도 선택지 글에 남는다."""
    text = fix_marks(text).strip()
    start = re.search(r'(?:\\\(|\$|[ \t])*①(?!.*①)', text, re.S) or re.search(rf'^(?:\\\(|\$|[ \t])*[{MARKS}]', text, re.M)
    return (text[:start.start()].rstrip('\n'), text[start.start():]) if start else (text, '')


def is_steps(text):
    """①이 선택지가 아니라 인쇄된 풀이의 순서인지 판단한다. 130쪽 06번은 ① 바로 뒤에 문제의 첫 식을 다시 적고 네 칸을 채우게 한다."""
    flat = re.sub(r'\\[()]|[\s$]', '', fix_marks(text))
    step = re.search(r'①([-+×÷/().\da-z]+=[-+×÷/().\da-z]+)', flat)
    return bool(step) and step[1] in flat[:step.start()] and '?' not in flat[:step.start()]


def count_lost(choices):
    """①~⑤ 가운데 빠진 것을 센다."""
    return sum(mark not in choices for mark in MARKS)


def sort_choices(choices):
    """선택지 글의 줄을 번호 순서로 놓는다. 번호가 없는 줄은 앞 선택지에서 이어진 것이므로 함께 옮긴다."""
    blocks = re.split(rf'\n(?=(?:\\\(|\$|[ \t])*[{MARKS}])', choices)
    return '\n'.join(sorted(blocks, key=lambda block: min(MARKS.index(mark) for mark in re.findall(f'[{MARKS}]', block))))


def read_problem(image, digit, read, config):
    """자른 문제 사진을 읽어 (글, 온전히 읽었는지)를 반환한다. 선택지가 없는 문제는 온전한 것으로 본다.

    read는 사진(BGR)을 받아 글을 돌려주는 함수, digit은 문제 번호 글자의 높이(픽셀)다. 객관식은 빠진 곳만 잘라 다시 읽는다.
    선택지: 둘 이상 빠졌으면 맨 아래 줄부터 한 줄씩 넓혀 가며 ①~⑤가 모두 나올 때까지 읽는다. 하나만 빠진 것은 대개
    체크에 가려서이고, 다시 읽어도 안 나온다. 그 선택지는 다른 사진과 나머지 넷으로 정한다(multiple.find_right).
    물음: 교재의 객관식은 모두 '?'로 묻는다. 없으면 인쇄된 줄을 빠뜨린 것이므로 맨 위 줄부터 넓혀 가며 '?'가 나올 때까지 읽는다.
    """
    def read_part(part):
        """잘라 낸 부분을 키워 읽은 글을 반환한다."""
        scale = config['read_scale']
        return read(cv2.resize(part, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC))

    def look(part):
        """잘라 낸 부분에서 읽은 선택지를 반환한다."""
        return split_choices(read_part(part))

    text = read_part(image)
    if is_steps(text):
        return fix_marks(text).strip(), True
    body, choices = split_choices(text)
    if not choices or count_lost(choices) < 2 and '?' in body:
        return '\n'.join(filter(None, (body, choices))), True
    rows = find_rows(find_ink(image, config), digit)
    if count_lost(choices) >= 2:
        parts = (look(image[max(int(start - 0.5 * digit), 0):])[1] for start, _ in rows[:0:-1][:config['choice_rows']])
        choices = next((sort_choices(part) for part in parts if not count_lost(part)), choices)
    if count_lost(choices) < 2 and '?' not in body:
        parts = (look(image[:int(end + 0.3 * digit)])[0] for _, end in rows[:config['choice_rows']])
        body = next((part for part in parts if '?' in part), body)
    return '\n'.join(filter(None, (body, choices))), count_lost(choices) < 2 and '?' in body
