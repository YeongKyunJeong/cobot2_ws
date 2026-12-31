"""두 수 사이의 칸에 써넣은 부등호를 읽고 맞는 부등호를 구하는지 확인한다."""
from pathlib import Path

import cv2
import numpy as np
import pytest
import yaml

from assistant_ai.boxes import wipe_ink
from assistant_ai.equation import ORDER, add_ask
from assistant_ai.grade import grade, grade_page
from assistant_ai.notice import parse_notice
from assistant_ai.order import find_order, look_order, read_order, split_order
from assistant_ai.solver import solve
from assistant_ai.vote import Reading, Shot

CONFIG = yaml.safe_load((Path(__file__).parent.parent / 'vision/problems.yaml').read_text())
DIGIT = 30


def draw(shape, sign, size=1):
    """흰 종이에 '1 ○ 1'을 그리고 칸 안에 부등호를 size배로 그린 사진을 만든다. 글자는 세로획으로 대신한다."""
    image = np.full((90, 260, 3), 225, np.uint8)
    for x in (50, 190):
        cv2.line(image, (x, 30), (x, 60), (60, 60, 60), 3)
    if shape == 'circle':
        cv2.circle(image, (120, 45), 25, (70, 70, 70), 2, cv2.LINE_AA)
    elif shape == 'box':
        cv2.rectangle(image, (95, 20), (145, 70), (70, 70, 70), 2)
    lines = {'<': [(130, 33), (110, 45), (130, 57)], '>': [(110, 33), (130, 45), (110, 57)], '1': [(120, 32), (120, 58)]}
    if sign:
        cv2.polylines(image, [np.int32((np.array(lines[sign]) - (120, 45)) * size + (120, 45))], False, (90, 90, 90), 3, cv2.LINE_AA)
    return image


@pytest.mark.parametrize('text,parts', [
    ('-7 □ -2', ('-7', '', '-2')), (r'0\geq-4', ('0', '>', '-4')), ('-8&gt;|-8|', ('-8', '>', '|-8|')), (r'-1/2\bigcirc+1/3', ('-1/2', '', '+1/3')), ('-2.5(<)-3/2', ('-2.5', '<', '-3/2')),
    ('-8<1-81', ('-8', '<', '|-8|')), ('l-1/2l□1+3|', ('|-1/2|', '', '|+3|')), ('x□3', None), ('□+2=5', None), ('-7□-2□3', None), ('1/0□2', None), ('다음 수', None)])
def test_split_order(text, parts):
    """부등호와 빈칸을 여러 이름으로 읽어도 나누고, 양쪽이 수가 아니면 다루지 않는지 확인한다."""
    assert split_order(text) == parts


@pytest.mark.parametrize('text,sign', [('-7□-2', '<'), ('+3□-5', '>'), ('|-6|□+4', '>'), ('-5/4□-4/3', '>'), ('0.5□1/2', '='), ('÷5/4□4/3', '<')])
def test_find_order(text, sign):
    """음수, 절댓값, 분수와 소수의 크기를 견주는지 확인한다."""
    assert find_order(text) == sign


@pytest.mark.parametrize('shape', ['circle', 'box'])
def test_look_order(shape):
    """동그라미와 네모 안에서 부등호의 방향과 빈칸을 가리고, 부등호가 아닌 모양과 칸이 없는 사진은 정하지 않는지 확인한다."""
    seen = [look_order(draw(shape, sign), DIGIT, CONFIG) for sign in ('<', '>', '', '1')]
    assert [sign for _, sign, _ in seen] == ['<', '>', '', None] and all(abs(box.x0 - 95) < 5 and abs(box.y1 - 70) < 5 for box, _, _ in seen)
    assert look_order(draw('', ''), DIGIT, CONFIG) == (None, None, None)


@pytest.mark.parametrize('shape', ['circle', 'box'])
@pytest.mark.parametrize('size', [2, 2.6, 3.2])
def test_big_sign(shape, size):
    """부등호를 칸에 꽉 차게, 또는 칸의 1.25배와 1.5배 높이로 써도 방향을 맞게 읽고, 지운 사진에 넘친 획은 없고 옆의 글자는 남는지 확인한다."""
    for sign in '<>':
        image = draw(shape, sign, size)
        box, found, spilled = look_order(image, DIGIT, CONFIG)
        clean = wipe_ink(image, spilled, DIGIT)
        assert found == sign and abs(box.x0 - 95) < 5 and abs(box.y1 - 70) < 5
        assert clean[2:15, 70:170].min() > 170 and clean[34:56, 50].max() < 100 and clean[34:56, 190].max() < 100


def grade_photos(texts, sign, again=(), shape='circle'):
    """칸에 sign을 쓴 같은 사진 다섯 장이 차례로 texts로, 칸을 지우지 않은 사진은 again으로 읽힐 때의 Reading이다."""
    left, more, whole = list(texts), list(again), draw(shape, sign)
    shots = [Shot(whole, DIGIT, 30, 10, str(index)) for index in range(5)]
    return read_order(shots, 5, lambda image, digit: (more if more and np.array_equal(image, whole) else left).pop(0), CONFIG)


def test_read_order():
    """두 수는 칸을 지운 사진에서, 부등호는 칸의 모양에서 정하는지 확인한다. 두 수가 사진마다 다르면 정하지 않고, 모두 비었으면 안 푼 것이다."""
    assert grade_photos(['05 -7 \\(\\Box\\) -2'] * 3, '<')[:3] == ('-7□-2', '<', '')
    assert grade_photos([f'05 -{number} □ -2' for number in range(3, 8)], '<').answer is None
    assert grade_photos(['05 -7 \\(\\bigcirc\\) -2'] * 5, '')[:3] == ('-7□-2', '', '') and grade_photos([''] * 5, '<').answer is None
    assert grade_photos(['05 -7 □ -2', '', '05 -7 □ -2', '', ''], '')[:3] == ('-7□-2', '', '')  # 빈칸은 획만 보고 정하므로 수를 못 읽은 사진도 센다
    assert grade_photos(['05 -7 < -2'] * 5, '', shape='')[:3] == ('-7□-2', '<', '')  # 칸을 못 찾았으면 읽은 부등호를 쓴다


def test_wrong_order():
    """틀린 답은 지우지 않은 사진까지 읽어, 부등호가 거꾸로 읽히거나 다르게 읽힌 수로는 맞는 답이면 틀렸다고 하지 않는지 확인한다."""
    texts = ['05 5/4 □ 4/3'] * 3
    assert grade_photos(texts, '>', ['05 5/4 > 4/3', '', '05 5/4 □ 4/3'])[:3] == ('5/4□4/3', '>', '')
    assert grade_photos(texts, '>', ['05 5/4 < 4/3', '', '']).answer is None
    assert grade_photos(texts, '>', ['05 5 > 4', '', '']).answer is None
    assert grade_photos(['05 5 □ 4', *texts], '>', ['', '', '']).answer is None


def test_grade_order():
    """안내문에서 부등호 문제인 것을 알고, 맞음, 틀림, 안 풂, 다시 확인으로 나누는지 확인한다."""
    assert parse_notice('[01~08] 다음 ○ 안에 >, < 중 알맞은 것을 써넣으시오.', 1) == (8, ORDER) == parse_notice(r'[01~08] 다음 □ 안에 알맞은 부등호를 써넣으시오.', 1)
    assert parse_notice('[01~08] 다음 □ 안에 알맞은 수를 써넣으시오.', 1) != (8, ORDER)
    states = [grade(Reading('-7□-2', answer, ''), ORDER).state for answer in ('<', '>', '', None)]
    assert states == ['CORRECT', 'INCORRECT', 'BLANK', 'UNCERTAIN']


@pytest.mark.parametrize('box', ['○', '\\bigcirc', '□', '>', '\\geq', '0'])
def test_order_on_page(box):
    """쪽 전체를 채점할 때도 칸이 무엇으로 읽히든 안내문을 찾아 부등호 문제로 채점하는지 확인한다."""
    signs, notice = {1: '<', 2: '>', 3: ''}, np.zeros((20, 400, 3), np.uint8)
    page = {number: [Shot(draw('circle', sign), DIGIT, 30, 10, str(index), notice if number == 1 else None) for index in range(5)] for number, sign in signs.items()}
    said = '[01~03] 다음 ○ 안에 >, < 중 알맞은 것을 써넣으시오.'
    wholes = [shot.image for shots in page.values() for shot in shots]
    read = lambda image, digit: said if image is notice else f'-7 {box} -2' if any(image is whole for whole in wholes) else '-7 □ -2'
    states = {number: (reading.answer, result.state) for number, (reading, result) in grade_page(page, read, CONFIG, lambda _: '').items()}
    assert states == {1: ('<', 'CORRECT'), 2: ('>', 'INCORRECT'), 3: ('', 'BLANK')}


@pytest.mark.parametrize('text,words', [('-7□-2', '음수끼리는 절댓값이 큰 수가 더 작아요'), ('+3□-5', '양수는 음수보다 항상 커요'), ('0□-4', '0은 음수보다 커요'), ('-2.5□-3/2', '두 수의 절댓값은 5/2와 3/2'), ('|-3|□3', '두 수는 같고')])
def test_explain_order(text, words):
    """크기를 견주는 까닭을 다섯 문장 안에 말하고, 보드의 마지막 줄에 부등호를 넣은 식을 쓰는지 확인한다."""
    told = solve(add_ask(text, ORDER), '')
    assert words in told['explanation'] and told['explanation'].strip().count('\n') < 5 and find_order(text) in told['board_lines'][-1]
