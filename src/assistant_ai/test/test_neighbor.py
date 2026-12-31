"""위아래 문제 사이에 쓴 글씨를 제 문제에 돌려주는 계산을 OCR 없이 확인한다. 사진은 글씨를 그려 만든 것이다."""
from pathlib import Path

import cv2
import numpy as np
import pytest
import yaml

from assistant_ai.neighbor import find_parts, follow_line, keep_own
from assistant_ai.problems import Problem

DIGIT, PAPER = 23, 200  # 그린 번호 글자의 높이(픽셀)와 종이의 밝기


@pytest.fixture
def config():
    """실제 설정 파일을 읽는다."""
    return yaml.safe_load((Path(__file__).parents[1] / 'vision/problems.yaml').read_text())


def draw(*writings, lean=0):
    """위 문제(06)와 아래 문제(07)의 번호와 식을 그리고 (글, x, 밑줄 y, 크기)마다 손글씨를 더한 사진이다. lean은 줄이 기운 정도다."""
    big = np.full((360 * 3, 640 * 3, 3), PAPER, np.uint8)
    printed = [('06', 60, 80, 0.93), ('2x+4=0', 120, 80, 0.7), ('07', 60, 200, 0.93), ('3x-5=2(x+1)+x', 120, 200, 0.7), ('08', 60, 320, 0.93), ('x=1', 120, 320, 0.7)]
    for text, x, y, size, *_ in [*printed, *writings]:
        dark = 60 if (text, x, y, size) in writings else 100
        for index, letter in enumerate(text):
            place = x + index * 15 * size / 0.7
            cv2.putText(big, letter, (int(place * 3), int((y + lean * (place - 60)) * 3)), cv2.FONT_HERSHEY_SIMPLEX, size * 3, (dark, dark, dark), 6, cv2.LINE_AA)
    return cv2.GaussianBlur(cv2.resize(big, (640, 360), interpolation=cv2.INTER_AREA), (0, 0), 0.6)


def problems():
    """그린 사진의 세 문제다. 칸은 다음 번호 바로 위까지다."""
    tops, ends = (59, 179, 299), (177, 297, 350)
    return [Problem(number, 0, (50, top - 6, 600, end), (60, top, 98, top + DIGIT), True) for number, top, end in zip((6, 7, 8), tops, ends)]


def is_dark(photo, box):
    """그 자리에 글씨가 남아 있는지 본다."""
    x0, y0, x1, y1 = box
    return photo[y0:y1, x0:x1].min() < PAPER - 40


def test_nothing_to_fix(config):
    """사이에 쓴 글씨가 없거나 답이 가운데에 있으면 받은 사진과 칸 그대로인지 확인한다."""
    image = draw(('x=-2', 300, 130, 0.8))
    for problem, (photo, box) in zip(problems(), keep_own(image, problems(), config)):
        assert photo is image and box == problem.box


def test_answer_above_next_number(config):
    """아래 문제의 식 바로 위에 쓴 답은 위 문제에 온전히 남고, 아래 문제에서는 지워지는지 확인한다. 132쪽 06번에서 생긴 일이다."""
    image = draw(('x=-2', 250, 178, 0.8))
    (upper, box), (lower, below), (last, _) = keep_own(image, problems(), config)
    assert box[3] > 180 and is_dark(upper, (250, 165, 320, 180))  # 답이 다 보이게 칸을 넓혔다
    assert not is_dark(lower, (250, below[1], 320, 181)) and is_dark(lower, (120, 184, 330, 202))  # 인쇄된 식은 남는다
    assert last is image


def test_answer_beside_line(config):
    """식과 같은 줄 오른쪽에 쓴 답은 그 문제의 것으로 두는지 확인한다."""
    image = draw(('x=-2', 360, 200, 1.0))
    (_, box), (lower, _), _ = keep_own(image, problems(), config)
    assert box[3] == 177 and lower is image


def test_fraction_is_not_answer(config):
    """식의 첫 줄에 있는 분자는 위 문제의 답으로 보지 않는지 확인한다."""
    image = draw(('3', 420, 186, 0.6), ('4', 420, 212, 0.6))
    cv2.line(image, (416, 191), (436, 191), (90, 90, 90), 1, cv2.LINE_AA)
    _, (lower, _), _ = keep_own(image, problems(), config)
    assert is_dark(lower, (418, 172, 434, 188))


@pytest.mark.parametrize('lean', [-0.03, 0, 0.03])
def test_follow_line(config, lean):
    """줄이 기울어도 번호부터 이어진 식을 따라가고, 위에 쓴 글씨는 넣지 않는지 확인한다."""
    image = draw(('x=9', 420, 170, 0.8), lean=lean)
    _, boxes, _, _ = find_parts(image, config)
    member, _ = follow_line(boxes, (60, 179, 98, 202), DIGIT, 600)
    middle = (boxes[:, 0] + boxes[:, 2]) / 2, (boxes[:, 1] + boxes[:, 3]) / 2 - lean * ((boxes[:, 0] + boxes[:, 2]) / 2 - 60)
    printed = (boxes[:, 0] >= 0) & (middle[1] > 178) & (middle[1] < 206)
    assert printed.sum() >= 12 and member[printed].all() and not member[(boxes[:, 0] >= 0) & ~printed].any()
