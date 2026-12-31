"""문제 번호를 찾고 묶어 문제별로 자를 곳을 정하는 계산을 OCR 없이 확인한다."""
from pathlib import Path

import cv2
import numpy as np
import pytest
import yaml

from assistant_ai.problems import (
    Problem, cut_problems, find_fold, find_ink, find_marks, find_numbers, find_orange, read_marks, set_sides,
    split_problems)

SHAPE = 720, 1280
FONT = cv2.FONT_HERSHEY_SIMPLEX


@pytest.fixture
def config():
    """실제 설정 파일을 읽는다."""
    return yaml.safe_load((Path(__file__).parents[1] / 'vision/problems.yaml').read_text())


@pytest.fixture
def ink():
    """글씨가 없는 빈 종이다."""
    return np.zeros(SHAPE, np.uint8)


def mark(number, x, y):
    """번호 글자의 왼쪽 위가 (x, y)인 (번호, 후보)를 만든다. 글자는 26x20 픽셀이다."""
    return number, (x, y, x + 26, y + 20)


def test_split_columns_and_rows(config, ink):
    """단마다 위에서 아래로 자르고, 옆 단과 아래 번호를 넘지 않는지 확인한다."""
    numbers = [mark(7, 500, 100), mark(2, 100, 110), mark(3, 98, 220), mark(8, 495, 225)]
    problems = split_problems(numbers, ink, config)
    assert [item.number for item in problems] == [2, 3, 7, 8]
    assert all(item.complete and item.page == 0 for item in problems)
    first = problems[0].box
    assert first[1] < 110 < 200 < first[3] <= 220 and first[2] < 500


def test_next_page(config, ink):
    """오른쪽 단의 번호가 작아지면 다음 쪽으로 세는지 확인한다."""
    problems = split_problems([mark(12, 60, 100), mark(18, 440, 100), mark(1, 820, 100)], ink, config)
    assert [(item.page, item.number) for item in problems] == [(0, 12), (0, 18), (1, 1)]


def test_incomplete(config, ink):
    """사이 번호를 놓쳤거나, 화면 아래로 잘렸거나, 그리퍼에 가려지면 온전하지 않다고 하는지 확인한다."""
    assert not split_problems([mark(2, 100, 100), mark(4, 100, 300)], ink, config)[0].complete
    assert not split_problems([mark(5, 100, 680)], ink, config)[0].complete
    assert not split_problems([mark(5, 100, 30)], ink, config)[0].complete


def test_last_problem_ends_at_blank(config, ink):
    """맨 아래 문제는 글씨가 이어지는 동안 늘려 자르고, 화면 끝까지 이어지면 온전하지 않다고 하는지 확인한다."""
    ink[100:400:10, 140:200] = 1
    [problem] = split_problems([mark(5, 100, 100)], ink, config)
    assert problem.complete and 390 < problem.box[3] < 440
    ink[400::10, 140:200] = 1
    assert not split_problems([mark(5, 100, 100)], ink, config)[0].complete


def test_handwriting_is_not_number(config, ink):
    """풀이의 5x를 52로 읽거나 2x를 22로 읽어도 번호 순서에서 빼는지 확인한다."""
    numbers = [mark(2, 100, 100), mark(22, 150, 150), mark(3, 98, 210), mark(52, 150, 255), mark(4, 96, 320)]
    assert [item.number for item in split_problems(numbers, ink, config)] == [2, 3, 4]


def test_misread_number(config, ink):
    """다른 번호와 동떨어진 숫자와 0은 버리는지 확인한다."""
    numbers = [mark(3, 100, 100), mark(4, 100, 210), mark(46, 600, 500), mark(0, 600, 300)]
    assert [item.number for item in split_problems(numbers, ink, config)] == [3, 4]
    assert split_problems([], ink, config) == []


def test_read_marks():
    """두 자리 숫자만 번호로 받고, 묶음 안내([05~07])의 숫자는 빼는지 확인한다."""
    texts = iter(['02', '-8', '[05', '07.', '123', '2x'])
    marks = [(100, 100, 126, 120)] * 6
    assert [number for number, _ in read_marks(np.zeros((*SHAPE, 3), np.uint8), marks, lambda patches: [next(texts) for _ in patches])] == [2, 7]


@pytest.mark.parametrize('color', [(60, 60, 60), (110, 70, 60), (90, 130, 190), (70, 140, 70)])
@pytest.mark.parametrize('light', [1.0, 0.6])
def test_find_number_of_any_color(config, color, light):
    """검정·남색·주황·초록 번호를 그림자 속에서도 찾고, 식 중간의 숫자와 어두운 바닥은 번호로 보지 않는지 확인한다."""
    image = np.full((*SHAPE, 3), 200, np.uint8)
    cv2.putText(image, '02', (100, 120), FONT, 0.8, color, 3)
    cv2.putText(image, '- 12 + 34', (140, 120), FONT, 0.6, (60, 60, 60), 2)
    image[400:] = 60
    cv2.putText(image, '04', (100, 600), FONT, 0.8, (20, 40, 80), 3)
    image = (image * light).astype(np.uint8)
    marks = find_numbers(image, find_ink(image, config), config)
    assert len(marks) == 1 and 95 <= marks[0][0] <= 105
    [(problem, cut)] = cut_problems(image, lambda _: '02', config)
    assert problem.number == 2 and cut.shape[:2] == (problem.box[3] - problem.box[1], problem.box[2] - problem.box[0])


def test_box_line_beside_number(config):
    """번호 왼쪽에 상자의 긴 테두리가 있어도 줄 맨 앞으로 보는지 확인한다."""
    image = np.full((*SHAPE, 3), 200, np.uint8)
    cv2.line(image, (90, 40), (90, 400), (60, 60, 60), 2)
    cv2.putText(image, '02', (100, 120), FONT, 0.8, (60, 60, 60), 2)
    assert len(find_marks(find_ink(image, config), config)) == 1


@pytest.mark.parametrize('wide, found', [(40, 0), (300, 1)])
def test_frame_beside_number(config, wide, found):
    """번호 왼쪽에 글자가 있으면 빼고, 옆으로 길게 이어진 상자의 테두리가 있으면 번호로 보는지 확인한다."""
    image = np.full((*SHAPE, 3), 200, np.uint8)
    cv2.rectangle(image, (392 - wide, 96), (392, 110), (60, 60, 60), -1)
    cv2.putText(image, '02', (400, 120), FONT, 0.8, (60, 60, 60), 2)
    assert len(find_marks(find_ink(image, config), config)) == found


@pytest.mark.parametrize('dark, found', [(8, 0), (30, 1)])
def test_pale_box_is_not_number(config, dark, found):
    """종이보다 주황색이어도 글씨만큼 어둡지 않은 옅은 상자의 가장자리는 번호로 보지 않는지 확인한다."""
    image = np.full((*SHAPE, 3), 200, np.uint8)
    image[100:118, 100:124] = 200 - dark - 14, 200 - dark - 2, 200 - dark
    assert len(find_orange(image, 20, config)) == found


def test_small_digits_are_not_number(config):
    """줄 맨 앞에 있어도 문제 번호보다 작은 분수의 숫자는 번호로 보지 않는지 확인한다."""
    image = np.full((*SHAPE, 3), 200, np.uint8)
    cv2.putText(image, '21', (100, 120), FONT, 0.5, (60, 60, 60), 1)
    cv2.putText(image, '10', (100, 142), FONT, 0.5, (60, 60, 60), 1)
    assert find_marks(find_ink(image, config), config) == []


@pytest.mark.parametrize('width, found', [(16, True), (13, False)])
def test_narrow_number(config, ink, width, found):
    """1이 가늘어 폭이 좁은 01과 11도 번호 후보로 찾는지 확인한다. 높이는 21픽셀이다."""
    ink[100:121, 80:86] = ink[100:121, 80 + width - 6:80 + width] = 1
    assert find_marks(ink, config) == ([(80, 100, 80 + width, 121)] if found else [])


@pytest.mark.parametrize('second, complete', [('(2)', True), ('②', True), ('x', False)])
def test_parts_after_blank(config, second, complete):
    """(1) 아래에 긴 빈 곳이 있어도 (2)까지 자르고, (2)를 못 찾으면 온전하지 않다고 하는지 확인한다."""
    image = np.full((*SHAPE, 3), 200, np.uint8)
    cv2.putText(image, '16', (100, 120), FONT, 0.8, (60, 60, 60), 2)
    for y in (170, 230, 450):
        cv2.putText(image, 'abcd', (100, y), FONT, 0.7, (60, 60, 60), 2)
    texts = iter(['16', 'abcd', '(1) abcd', second])
    [(problem, _)] = cut_problems(image, lambda _: next(texts), config)
    assert problem.complete == complete
    assert 450 < problem.box[3] < 500 if complete else problem.box[3] < 300


def test_choice_is_not_part(config):
    """소문항이 없는 문제의 선택지 ①, ②를 소문항으로 보지 않는지 확인한다."""
    image = np.full((*SHAPE, 3), 200, np.uint8)
    for text, y in (('16', 120), ('abcd', 170), ('abcd', 230), ('abcd', 450)):
        cv2.putText(image, text, (100, y), FONT, 0.7, (60, 60, 60), 2)
    texts = iter(['16', 'abcd', '①1', '②2'])
    [(problem, _)] = cut_problems(image, lambda _: next(texts), config)
    assert problem.complete and problem.box[3] < 300


@pytest.mark.parametrize('light, found', [((150, 200), True), ((196, 200), False)])
def test_find_fold(config, light, found):
    """밝기가 뚜렷이 바뀌는 접힌 선만 찾고, 흐린 선과 상자 테두리와 책상 경계는 접힌 선으로 보지 않는지 확인한다."""
    image = np.full((*SHAPE, 3), light[1], np.uint8)
    image[:, :500] = light[0]
    image[:, 1100:] = (40, 80, 120)
    cv2.rectangle(image, (700, 200), (900, 400), (60, 60, 60), 2)
    fold = find_fold(image, config)
    assert bool(fold) == found
    assert not found or all(abs(x - 500) < 15 for x in fold)


def test_sides(config):
    """접힌 선, 다시 작아진 번호, 찍는 쪽의 순서로 쪽을 정하는지 확인한다."""
    def pages(fold, side, *items):
        problems = [Problem(1, page, (0, 0, 0, 0), (x, 100, x + 26, 120), True) for x, page in items]
        return [problem.page for problem in set_sides(problems, fold, side, config)]
    assert pages((500, 500), 'left', (100, 0), (600, 0)) == [0, 1]
    assert pages((20, 20), 'right', (100, 0), (600, 0)) == [1, 1]
    assert pages(None, 'left', (100, 0), (600, 0)) == [0, 0]
    assert pages(None, 'right', (100, 0), (600, 0)) == [1, 1]
    assert pages(None, 'left', (100, 0), (600, 1)) == pages(None, 'right', (100, 0), (600, 1)) == [0, 1]
    assert pages(None, 'left', (100, 0), (105, 0), (400, 0), (700, 0), (1000, 0)) == [0, 0, 0, 1, 1]


def test_page_edge_is_not_fold(config):
    """화면 끝에 조금 보이는 책상과 종이의 경계를 접힌 선으로 보지 않는지 확인한다."""
    image = np.full((*SHAPE, 3), 200, np.uint8)
    image[:, 1266:] = 150
    assert find_fold(image, config) is None


@pytest.mark.parametrize('x, seen', [(250, 'right'), (640, 'both'), (1050, 'left')])
def test_fold_only_where_expected(config, x, seen):
    """왼쪽 쪽을 찍을 때 화면 왼쪽의 그늘처럼, 접힌 선이 있을 수 없는 곳의 경계는 무시하는지 확인한다."""
    image = np.full((*SHAPE, 3), 200, np.uint8)
    image[:, :x] = 150
    assert [bool(find_fold(image, config, side)) for side in ('left', 'right')] == [seen != 'right', seen != 'left']
