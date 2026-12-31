"""문장으로 된 문제에서 학생이 쓴 마지막 답만 사진에서 따로 잘라 읽는다. ROS와 OCR 모델을 직접 부르지 않는다.

문제를 통째로 읽으면 두 줄로 쓴 '소:8마리 닭:5마리'를 분수로 읽는 일이 있어, 마지막 물음부터 아래만 키워 다시 읽는다.
"""
import re

import cv2

from assistant_ai.choices import fix_marks
from assistant_ai.problems import find_ink, find_rows
from assistant_ai.vote import pick_shots, tidy
from assistant_ai.written import ASKED, drop_printed, read_values, say_values

LONG_LINE = 12  # 한글이 이만큼 있는 줄은 답이 아니라 문제 글로 본다. '어머니의 나이는 46세'도 8자다


def find_top(ink, start, digit, config):
    """줄 start부터 아래를 읽으려고 자를 높이를 반환한다. 선에 글씨가 걸려 반만 남으면 잘못 읽으므로 그 글씨 위의 빈 곳까지 올린다."""
    low, high = config['tail_top']
    top, least, gap = start - low * digit, start - high * digit, config['tail_gap'] * digit
    spans = [(y, y + h) for _, y, w, h, area in cv2.connectedComponentsWithStats(ink)[2][1:].tolist()
             if area >= 8 and h <= config['written_height'][1] * digit and w <= config['line_width'] * digit]  # 상자의 테두리는 글씨가 아니다
    while top > least and (tops := [y for y, foot in spans if y - gap < top < foot]):
        top = min(min(tops) - gap, top - 1)
    return max(int(top), int(least), 0)


def read_tail(shot, read, config):
    """문제 사진 한 장에서 마지막 물음 뒤에 학생이 쓴 글을 반환한다. read는 자른 사진을 읽는 함수다.

    마지막 물음을 못 찾거나 그 뒤에 긴 문장이 있으면 None이다. 긴 문장은 번호를 놓친 아래 문제의 글일 수 있다.
    """
    x0, y0, x1, y1 = shot.box
    # 단의 마지막 문제는 빈 줄에서 잘려 있어 그 아래에 쓴 답이 빠진다. 아래에 다른 문제가 없으면 더 내려가 본다
    image = shot.photo[y0:max(y1, min(int(y1 + config['tail_room'] * shot.digit), shot.floor)), x0:x1]
    ink = find_ink(image, config)
    for start, _ in find_rows(ink, shot.digit)[::-1][:config['tail_rows']]:
        part = image[find_top(ink, start, shot.digit, config):]
        text = read(cv2.resize(part, None, fx=config['tail_scale'], fy=config['tail_scale'], interpolation=cv2.INTER_CUBIC))
        text = tidy(fix_marks(re.sub(r'(?<=\d)[ \t]+(?=[-+]?\d)', ',', text)), 0)  # '24 26 28'이 한 수로 붙지 않게 한다
        if asked := list(ASKED.finditer(text)):
            final = text[asked[-1].end():].strip()
            return None if any(len(re.findall('[가-힣]', line)) >= LONG_LINE for line in final.split('\n')) else drop_printed(final).strip()
    return None


def read_final(shots, read, config):
    """같은 문장 문제의 Shot 목록에서 사진마다 읽은 마지막 답의 목록을 반환한다. ''은 쓴 것이 없고, None은 읽을 수 없는 것이다."""
    answers = []
    for index, shot in enumerate([shot for shot in pick_shots(shots, config) if shot.photo is not None][:config['max_photos']], 1):
        text = read_tail(shot, read, config)
        answers.append(None if text is None else say_values(read_values(text)) or (None if text else ''))
        if index >= config['read_photos'] and answers[0] and len(set(answers)) == 1:
            break  # 모두 같게 읽혔다
    return answers
