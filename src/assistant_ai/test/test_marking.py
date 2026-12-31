"""객관식 사진에서 체크한 번호를 찾는 계산을 OCR 없이 확인한다. 사진은 동그라미와 선을 그려 만든 것이다."""
from pathlib import Path

import cv2
import numpy as np
import pytest
import yaml

from assistant_ai.marking import find_check, find_choice, find_written, pick_choice, read_check, read_number, read_written, vote_check, wipe_written
from assistant_ai.multiple import Multiple
from assistant_ai.vote import Shot

DIGIT, LEFT = 22, 30  # 문제 번호 글자의 높이와 왼쪽 끝(픽셀)
SPOTS = {3: [(38, 110), (178, 110), (318, 110), (38, 150), (178, 150)], 2: [(38, 110), (248, 110), (38, 150), (248, 150), (38, 190)],
         1: [(38, 110 + 38 * row) for row in range(5)]}  # 한 줄에 놓인 선택지 수마다 ①~⑤의 가운데


@pytest.fixture
def config():
    """실제 설정 파일을 읽는다."""
    return yaml.safe_load((Path(__file__).parents[1] / 'vision/problems.yaml').read_text())


def draw(columns, check=0, written=''):
    """문제 번호, 본문 한 줄, 동그라미 번호 다섯 개를 그린 사진을 만든다. check번에 체크하고 오른쪽 아래에 written을 크게 쓴다."""
    big = np.full((330 * 4, 460 * 4, 3), 205, np.uint8)
    cv2.putText(big, '12', (LEFT * 4, 48 * 4), cv2.FONT_HERSHEY_SIMPLEX, 4 * DIGIT / 22, (70, 70, 70), 10)
    cv2.putText(big, 'x+3=5   abc', (100 * 4, 48 * 4), cv2.FONT_HERSHEY_SIMPLEX, 2.6, (90, 90, 90), 6)
    for number, (x, y) in enumerate(SPOTS[columns], 1):
        cv2.circle(big, (x * 4, y * 4), 32, (95, 95, 95), 5, cv2.LINE_AA)
        cv2.putText(big, str(number), (x * 4 - 14, y * 4 + 16), cv2.FONT_HERSHEY_SIMPLEX, 1.5, (95, 95, 95), 4, cv2.LINE_AA)
        cv2.putText(big, f'x={number}', ((x + 22) * 4, y * 4 + 22), cv2.FONT_HERSHEY_SIMPLEX, 2, (95, 95, 95), 4, cv2.LINE_AA)
    if check:
        x, y = SPOTS[columns][check - 1]
        cv2.polylines(big, [np.array([(x - 9, y - 4), (x - 1, y + 8), (x + 15, y - 18)]) * 4], False, (45, 45, 45), 12, cv2.LINE_AA)
    if written:
        cv2.putText(big, written, (380 * 4, 290 * 4), cv2.FONT_HERSHEY_SIMPLEX, 5.4, (40, 40, 40), 14, cv2.LINE_AA)
    return cv2.resize(big, (460, 330), interpolation=cv2.INTER_AREA)


def shots(image, count=5):
    """같은 사진 count장의 Shot 목록을 만든다."""
    height, width = image.shape[:2]
    return [Shot(image, DIGIT, 26, 40 - index, str(index), None, image, (0, 0, width, height), (LEFT, 26, LEFT + 34, 48), height) for index in range(count)]


@pytest.mark.parametrize('columns', [3, 2, 1])
@pytest.mark.parametrize('check', range(6))
def test_read_check(config, columns, check):
    """배치마다 체크한 번호를 찾고, 체크가 없으면 0인지 확인한다. 배치를 알려 주어도 같다."""
    image = draw(columns, check)
    assert read_check(image, DIGIT, LEFT, config) == read_check(image, DIGIT, LEFT, config, columns) == check


@pytest.mark.parametrize('check', [0, 2, 3, 4])
def test_letter_like_ring(config, check):
    """본문 첫 글자의 'ㅇ'이 동그라미를 친 ①처럼 보여도, 세로줄이 맞지 않으면 쓰지 않는지 확인한다. 139쪽 01번에서 생긴 일이다."""
    image = cv2.resize(draw(1), None, fx=4, fy=4, interpolation=cv2.INTER_CUBIC)
    cv2.circle(image, (52 * 4, 78 * 4), 30, (95, 95, 95), 5, cv2.LINE_AA)
    cv2.line(image, (34 * 4, 64 * 4), (38 * 4, 71 * 4), (60, 60, 60), 14, cv2.LINE_AA)
    if check:  # 번호가 안 보이게 까맣게 덮는다
        x, y = SPOTS[1][check - 1]
        cv2.polylines(image, [np.array([(x - 9, y - 6), (x, y + 7), (x - 5, y - 7), (x + 6, y + 6), (x + 15, y - 18)]) * 4], False, (45, 45, 45), 18, cv2.LINE_AA)
    assert read_check(cv2.resize(image, None, fx=0.25, fy=0.25, interpolation=cv2.INTER_AREA), DIGIT, LEFT, config) == check


def test_no_choices(config):
    """동그라미 번호가 없는 사진이면 알 수 없음(None)인지 확인한다."""
    assert find_check(np.full((330, 460, 3), 205, np.uint8), DIGIT, LEFT, config) == (None, {})


def write(image, *items):
    """사진에 (글, x, 밑줄 y, 진하기)마다 손글씨를 쓴다. 진하기는 0(까맣다)부터 255까지다."""
    big = cv2.resize(image, None, fx=4, fy=4, interpolation=cv2.INTER_CUBIC)
    for text, x, y, shade in items:
        cv2.putText(big, text, (x * 4, y * 4), cv2.FONT_HERSHEY_SIMPLEX, 4.4, (shade, shade, shade), 13, cv2.LINE_AA)
    return cv2.resize(big, image.shape[1::-1], interpolation=cv2.INTER_AREA)


def test_written_number(config):
    """빈 곳에 크게 쓴 번호를 찾아 읽고, 인쇄된 글자는 고르지 않는지 확인한다."""
    image = draw(3, written='4')
    (x0, y0, x1, y1), = find_written(image, DIGIT, LEFT, config)
    assert 370 < x0 < x1 < 420 and 240 < y0 < y1 < 300 and not find_written(draw(3), DIGIT, LEFT, config)
    assert read_written(shots(image), lambda _: r'\(4\)', config) == 4 and read_written(shots(image), lambda _: '④', config) == 4
    assert read_written(shots(image), lambda _: '9', config) is None and read_written(shots(draw(3)), lambda _: '4', config) == 0


@pytest.mark.parametrize('items,count', [
    ([('3', 340, 52, 45)], 1),  # 인쇄된 물음 바로 옆
    ([('4', 100, 285, 45), ('=', 72, 285, 150)], 0), ([('4', 100, 285, 45), ('=', 60, 285, 45)], 0),  # 풀이의 '=4'. 옅게 쓴 등호도 알아본다
    ([('4', 100, 285, 45), ('-', 72, 285, 150)], 0), ([('24', 100, 285, 45)], 0)])
def test_written_beside(config, items, count):
    """인쇄된 글씨 옆에 쓴 번호는 고르고, 풀이에 이어 쓴 수는 고르지 않는지 확인한다."""
    assert len(find_written(write(draw(3), *items), DIGIT, LEFT, config)) == count


def test_circled_number(config):
    """동그라미를 치고 쓴 번호를 한 덩어리로 고르는지 확인한다."""
    image = write(draw(3), ('3', 200, 280, 45))
    cv2.circle(image, (208, 271), 21, (50, 50, 50), 2, cv2.LINE_AA)
    (x0, _, x1, _), = find_written(image, DIGIT, LEFT, config)
    assert 40 < x1 - x0 < 50


@pytest.mark.parametrize('text,narrow,expected', [
    ('3', False, 3), ('③', False, 3), (r'\textcircled{3}', False, 3), (r'\(3\)', False, 3), ('7', False, 0), ('34', False, None), ('x', False, None), ('=4', False, None),
    ('l', True, 1), ('（', True, 1), ('1', True, 1), ('(', True, 1), ('l', False, None), ('', True, None), ('√3', False, None)])
def test_read_number(text, narrow, expected):
    """번호로 읽히는 글을 모두 받고, 세로획 하나인 1은 폭이 좁을 때만 받는지 확인한다."""
    assert read_number(text, narrow) == expected


@pytest.mark.parametrize('texts,expected', [('44', 4), ('4344', 4), ('4343', None), ('4', None), ('4999', None)])
def test_written_vote(config, texts, expected):
    """사진 두 장이 같으면 그만 읽고, 한 장만 다르면 많은 쪽을, 갈리거나 한 장뿐이면 정하지 않는지 확인한다."""
    said = iter(texts)
    assert read_written(shots(draw(3, written='4'), len(texts)), lambda _: next(said), config) == expected


def test_unreadable_number(config):
    """쓴 것은 보이는데 숫자로 읽히지 않으면 안 쓴 것(0)이 아니라 모름(None)인지 확인한다. 한 장에서만 그러면 얼룩으로 본다."""
    taken = shots(draw(3, written='4'))
    assert read_written(taken, lambda _: '', config) is None and read_written(taken[:1], lambda _: '', config) == 0


@pytest.mark.parametrize('said,expected', [('3', 0), ('', 0), ('2', 2), (r'\(②\)', 2)])
def test_covered_choice(config, said, expected):
    """②에 한 체크가 옆의 인쇄된 글씨와 한 덩어리가 되어 '3'으로 읽혀도 답 번호 3으로 보지 않는지 확인한다(141쪽 13번)."""
    image = cv2.resize(draw(3, 2), None, fx=4, fy=4, interpolation=cv2.INTER_CUBIC)
    x, y = SPOTS[3][1]
    cv2.rectangle(image, ((x + 17) * 4, (y - 20) * 4), ((x + 100) * 4, (y + 14) * 4), (205, 205, 205), -1)  # 'x=2'를 지우고 3을 붙여 쓴다
    cv2.putText(image, '3', ((x + 8) * 4, (y + 7) * 4), cv2.FONT_HERSHEY_SIMPLEX, 2.4, (95, 95, 95), 6, cv2.LINE_AA)
    taken = shots(cv2.resize(image, (460, 330), interpolation=cv2.INTER_AREA))
    places = [find_check(shot.image, DIGIT, LEFT, config)[1] for shot in taken]
    assert find_written(taken[0].image, DIGIT, LEFT, config) and np.hypot(*np.subtract(places[0][2], (x, y))) < 5
    assert read_written(taken, lambda _: said, config, places) == expected


def test_wipe_written(config):
    """빈 곳에 쓴 번호만 종이색으로 지우고 인쇄된 글씨와 받은 사진은 그대로 두는지 확인한다."""
    plain, shot = draw(3), shots(draw(3, written='4'))[0]
    before, clean = shot.image.copy(), wipe_written(shot, config)
    assert np.abs(clean.astype(int) - plain).max() < 12 and np.array_equal(shot.image, before)
    assert wipe_written(shots(plain)[0], config) is plain and wipe_written(shot._replace(mark=None), config) is shot.image


@pytest.mark.parametrize('checks,expected', [
    ([3, 3, 3], 3), ([3, None, 3], 3), ([3, 3, 5], 3), ([3, 5], None), ([3], None), ([None] * 5, None), ([0] * 3, None), ([0] * 4, 0), ([0, 0, 0, 0, 2], 0), ([0, 0, 0, 0, 2, 2, 2], None)])
def test_vote_check(checks, expected):
    """두 장 이상, 셋 중 둘이 같아야 정하고, 체크가 없다는 것은 네 장이 있어야 믿는지 확인한다."""
    assert vote_check(checks, {'blank_photos': 4}) == expected


@pytest.mark.parametrize('check,side,choices,written,expected', [
    (3, 0, '12345', '', 3), (3, None, '12345', '', 3), (3, 3, '12345', '', 3), (3, 4, '12345', '', None), (3, 4, '56489', '', 3),
    (0, 4, '56789', '', 4), (None, 4, '56789', '', 4), (0, 3, '14235', '', None), (None, 3, '14235', '', None), (0, 0, '12345', '', 0), (0, 0, '12345', '2x=8', None),
    (None, 0, '12345', '', None), (0, None, '12345', '', None)])
def test_pick_choice(check, side, choices, written, expected):
    """둘이 같거나 하나만 뚜렷하면 정하고, 다르면 적은 수가 체크한 선택지의 값일 때만 체크를 따르며, 풀이만 있으면 안 풂으로 보지 않는지 확인한다."""
    assert pick_choice(check, side, [Multiple('값은?', tuple(choices), written, 3)]) == expected


def test_find_choice(config):
    """여러 사진의 체크를 모아 고른 번호를 정하고 사진마다의 결과도 주는지 확인한다."""
    problems = [Multiple('값은?', tuple('56789'), '', 3)]
    assert find_choice(shots(draw(3, 2)), lambda _: '', config, problems) == (2, [2] * 5)
    assert find_choice(shots(draw(3)), lambda _: '', config, problems) == (0, [0] * 5)
    assert find_choice(shots(draw(3, written='4')), lambda _: '4', config, problems) == (4, [0] * 5)
