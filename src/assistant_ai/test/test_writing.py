"""인쇄된 식과 손으로 쓴 글씨를 자리로 가르는지, 직접 그린 사진으로 확인한다. OCR 모델을 쓰지 않는다."""
from pathlib import Path

import cv2
import numpy as np
import pytest
import yaml

from assistant_ai.vote import Shot
from assistant_ai.writing import find_down, find_foot, split_cut

DIGIT, LEFT, TOP = 20, 20, 60  # 번호 글자의 높이와, 번호의 왼쪽 위 자리


@pytest.fixture
def config():
    """실제 설정 파일을 읽는다."""
    return yaml.safe_load((Path(__file__).parents[1] / 'vision/problems.yaml').read_text())


def write(photo, text, x, y, high=14, dark=70):
    """숫자의 왼쪽 위가 (x, y), 높이가 high인 글을 쓴다. '~'는 분수의 가로선이나 빼기로 쓰는 짧은 선이다."""
    for letter in text:
        if letter == '~':
            cv2.line(photo, (x, y + high // 2), (x + 12, y + high // 2), (dark,) * 3, 2)
            x += 18
            continue
        cv2.putText(photo, letter, (x, y + high), cv2.FONT_HERSHEY_SIMPLEX, high / 21, (dark,) * 3, 2, cv2.LINE_AA)
        x += int(cv2.getTextSize(letter, cv2.FONT_HERSHEY_SIMPLEX, high / 21, 2)[0][0]) + 1
    return x


def shot(draw=lambda photo, end: None, printed='3+4x5'):
    """번호 11과 식이 인쇄된 문제 사진 하나를 만든다. draw(photo, 식의 오른쪽 끝)가 학생의 글씨를 쓴다."""
    photo = np.full((320, 460, 3), 190, np.uint8)
    right = write(photo, '11', LEFT, TOP, DIGIT)
    draw(photo, write(photo, printed, right + 20, TOP + 3))
    box = (0, 30, 460, 230)
    return Shot(photo[30:230], DIGIT, right - LEFT, 40, '1', None, photo, box, (LEFT, TOP, right, TOP + DIGIT), 320)


def split(one, config):
    """사진을 세 배로 키워 가른다."""
    x0, y0, x1, _ = one.box
    return split_cut(one, cv2.resize(one.photo[y0:find_down(one, config), x0:x1], None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC), config)


def dark(image):
    """사진에서 글씨로 보이는 픽셀의 수를 센다."""
    return int((image[..., 0] < 130).sum())


def test_blank(config):
    """아무것도 쓰지 않은 문제는 글씨 덩어리가 없고, 식의 사진에는 번호가 들어가지 않는지 확인한다."""
    halves = split(shot(), config)
    assert halves.pieces == [] and not halves.minus and halves.printed.shape[1] < 3 * 150 and dark(halves.printed) > 100


def test_beside_and_below(config):
    """식의 오른쪽에 쓴 답과 아래에 쓴 풀이를 따로 자르고, 식의 사진에는 넣지 않는지 확인한다."""
    blank = split(shot(), config)
    beside = split(shot(lambda photo, end: write(photo, '23', end + 60, TOP, 22)), config)
    assert len(beside.pieces) == 1 and not beside.pieces[0].on_line and beside.pieces[0].image.shape[1] < 3 * 70
    assert abs(beside.printed.shape[1] - blank.printed.shape[1]) <= 3

    def work(photo, _):
        """두 줄로 푼다."""
        write(photo, '3+20', 90, TOP + 50, 22)
        write(photo, '23', 90, TOP + 95, 22)
    below = split(shot(work), config)
    assert [piece.top < 100 for piece in below.pieces] == [True, False]


def test_line(config):
    """답을 쓰라고 인쇄된 옅은 밑줄은 글씨로 보지 않고, 그 위에 쓴 답을 알아보는지 확인한다."""
    def rule(photo, end):
        """밑줄만 긋는다."""
        cv2.line(photo, (end + 60, TOP + 36), (end + 190, TOP + 36), (165,) * 3, 1)

    def fill(photo, end):
        """밑줄 위에 답을 쓴다."""
        rule(photo, end)
        write(photo, '23', end + 90, TOP + 4, 22)
    assert split(shot(rule), config).pieces == []
    piece, = split(shot(fill), config).pieces
    assert piece.on_line


def test_fraction(config):
    """분수로 쓴 답은 하나로 묶고, 분자와 분모의 사진을 따로 주는지 확인한다."""
    def fraction(photo, end):
        """3/7을 쓴다."""
        write(photo, '3', end + 62, TOP - 14, 18)
        cv2.line(photo, (end + 56, TOP + 11), (end + 80, TOP + 11), (70,) * 3, 2)
        write(photo, '7', end + 62, TOP + 18, 18)
    piece, = split(shot(fraction), config).pieces
    assert len(piece.fraction) == 2 and all(dark(part) > 50 for part in piece.fraction) and dark(piece.image) > max(map(dark, piece.fraction))


def test_minus(config):
    """'-'로 시작하는 식을 알아보고, 식 가운데의 '-'나 분수의 가로선은 세지 않는지 확인한다."""
    assert split(shot(printed='~8+5'), config).minus and not split(shot(printed='8~5'), config).minus


def test_diagram(config):
    """식 아래에 인쇄된 계산 순서 그림(붉은 긴 선과 번호)은 빼고, 옆에 쓴 답은 남기는지 확인한다."""
    def diagram(photo, end):
        """식의 첫 수에서 내려오는 선과 번호를 그린다."""
        for start, stop in (((LEFT + 70, TOP + 24), (LEFT + 70, TOP + 74)), ((LEFT + 70, TOP + 74), (end - 20, TOP + 74)), ((end - 20, TOP + 74), (end - 20, TOP + 26))):
            cv2.line(photo, start, stop, (70, 60, 120), 2)
        write(photo, '1', LEFT + 90, TOP + 80, 10)
    assert split(shot(diagram), config).pieces == []

    def answer(photo, end):
        """그림이 있는 문제의 옆에 답을 쓴다."""
        diagram(photo, end)
        write(photo, '23', end + 60, TOP, 22)
    assert len(split(shot(answer), config).pieces) == 1


def test_edge(config):
    """칸의 끝에 걸친 옆 문제의 글씨는 빼고, 단의 마지막 문제는 더 아래까지 보는지 확인한다."""
    one = shot(lambda photo, _: write(photo, '55', 100, 222, 20))
    assert split(one._replace(floor=235), config).pieces == [] and len(split(one, config).pieces) == 1  # 바로 아래에 다른 문제가 없으면 여기까지 이 문제다
    assert find_foot(one, config) == 230 + config['tail_room'] * DIGIT and find_foot(one._replace(floor=235), config) == 235
    assert split(one._replace(mark=(LEFT, 200, LEFT + 32, 220)), config) is None  # 번호 옆에 식이 없다
