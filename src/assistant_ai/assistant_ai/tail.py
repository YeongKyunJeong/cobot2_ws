"""문장으로 된 문제에서 학생이 쓴 마지막 답만 사진에서 따로 잘라 읽는다. ROS와 OCR 모델을 직접 부르지 않는다.

문제를 통째로 읽으면 두 줄로 쓴 '소:8마리 닭:5마리'를 분수로 읽는 일이 있어, 마지막 물음부터 아래만 키워 다시 읽는다.
"""
import re

import cv2

from assistant_ai.choices import fix_marks
from assistant_ai.problems import find_ink, find_rows
from assistant_ai.vote import pick_shots, tidy
from assistant_ai.written import ASKED, drop_given, drop_printed, read_values, say_values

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


def find_given(text, asked=ASKED):
    """정리한 문제 글에서 마지막 물음 아래에 인쇄된 글을 반환한다. 없으면 빈 글이다. 예: '다음 수의 합을 구하시오.\\n3, 5, 7' → '3, 5, 7'"""
    ends = list(asked.finditer(text))
    return text[ends[-1].end():].strip() if ends else ''


def read_tail(shot, read, config, asked=ASKED, given=''):
    """문제 사진 한 장에서 마지막 물음 뒤에 학생이 쓴 글을 반환한다. read는 자른 사진을 읽는 함수, asked는 인쇄된 물음의 끝을 찾는 꼴, given은 물음 아래에 인쇄된 글이다.

    마지막 물음을 못 찾거나, 인쇄된 글을 가려낼 수 없거나, 그 뒤에 긴 문장이 있으면 None이다. 긴 문장은 번호를 놓친 아래 문제의 글일 수 있다.
    """
    x0, y0, x1, y1 = shot.box
    # 단의 마지막 문제는 빈 줄에서 잘려 있어 그 아래에 쓴 답이 빠진다. 아래에 다른 문제가 없으면 더 내려가 본다
    image = shot.photo[y0:max(y1, min(int(y1 + config['tail_room'] * shot.digit), shot.floor)), x0:x1]
    ink = find_ink(image, config)
    for start, _ in find_rows(ink, shot.digit)[::-1][:config['tail_rows']]:
        part = image[find_top(ink, start, shot.digit, config):]
        text = read(cv2.resize(part, None, fx=config['tail_scale'], fy=config['tail_scale'], interpolation=cv2.INTER_CUBIC))
        text = tidy(fix_marks(re.sub(r'(?<=\d)[ \t]+(?=[-+]?\d)', ',', text)), 0)  # '24 26 28'이 한 수로 붙지 않게 한다
        if ends := list(asked.finditer(text)):
            final = drop_given(text[ends[-1].end():].strip(), given)
            return None if final is None or any(len(re.findall('[가-힣]', line)) >= LONG_LINE for line in final.split('\n')) else drop_printed(final).strip()
    return None


def read_final(shots, read, config, text=''):
    """같은 문장 문제의 Shot 목록에서 사진마다 마지막 물음 뒤에 쓴 글을 읽어 [(답으로 볼 수, 쓴 글 그대로)]를 반환한다. text는 인쇄된 문제다.

    둘 다 ''이면 쓴 것이 없고 None이면 읽을 수 없는 것이다. 수로 답하지 않은 것('y=5x', '제4사분면')은 수가 None이거나 믿을 수 없어 글로 채점한다.
    """
    answers = []
    for index, shot in enumerate([shot for shot in pick_shots(shots, config) if shot.photo is not None][:config['max_photos']], 1):
        final = read_tail(shot, read, config, given=find_given(text))
        answers.append((None if final is None else say_values(read_values(final)) or (None if final else ''), final))
        if index >= config['read_photos'] and any(same[0] and len(set(same)) == 1 for same in zip(*answers)):
            break  # 모두 같게 읽혔다
    return answers
