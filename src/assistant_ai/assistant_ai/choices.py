"""문제를 읽은 글에서 선택지 ①~⑤가 다 있는지 세고, 빠졌으면 선택지만 잘라 다시 읽는다. ROS와 OCR 모델을 직접 부르지 않는다."""
import re

import cv2

from assistant_ai.problems import find_ink, find_rows

MARKS = '①②③④⑤'


def split_choices(text):
    """읽은 글을 (문제 글, 선택지 글)로 나눈다. 선택지는 ①~⑤로 시작하는 줄이 끝까지 이어진 곳이며 없으면 빈 글이다."""
    text = re.sub(r'\\textcircled\{([1-5])\}', lambda found: MARKS[int(found[1]) - 1], text)
    lines = text.strip().split('\n')
    first = len(lines)
    while first and re.match(rf'(\\\(|\s)*[{MARKS}]', lines[first - 1]):
        first -= 1
    return '\n'.join(lines[:first]), '\n'.join(lines[first:])


def has_all(choices):
    """①~⑤가 모두 있는지 반환한다."""
    return all(mark in choices for mark in MARKS)


def read_problem(image, digit, read, config):
    """자른 문제 사진을 읽어 (글, 선택지가 온전한지)를 반환한다. 선택지가 없는 문제도 온전한 것으로 본다.

    read는 사진(BGR)을 받아 글을 돌려주는 함수, digit은 문제 번호 글자의 높이(픽셀)다.
    빠진 선택지가 있으면 맨 아래 줄부터 한 줄씩 넓혀 가며 ①~⑤가 모두 나올 때까지 다시 읽는다.
    """
    def look(part):
        scale = config['read_scale']
        return split_choices(read(cv2.resize(part, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)))

    body, choices = look(image)
    if not choices or has_all(choices):
        return '\n'.join(filter(None, (body, choices))), True
    for start, _ in find_rows(find_ink(image, config), digit)[:0:-1][:config['choice_rows']]:
        _, again = look(image[max(int(start - 0.5 * digit), 0):])
        if has_all(again):
            lines = sorted(again.split('\n'), key=lambda line: min(MARKS.index(mark) for mark in MARKS if mark in line))
            return '\n'.join([body, *lines]), True
    return f'{body}\n{choices}', False
