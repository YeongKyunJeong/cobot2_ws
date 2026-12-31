"""풀이 과정의 네모 칸에 들어갈 값을 계산하고 쓴 값과 견주는 것을 OCR 없이 확인한다. 읽는 모델 대신 정해 둔 글을 돌려준다."""
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest
import yaml

from assistant_ai import blank
from assistant_ai.blank import Blank, find_known, find_rights, find_steps, judge, match_count, read_blanks, read_value, settle
from assistant_ai.boxes import Box, Writing
from assistant_ai.vote import Shot

GIVEN = '일차방정식 -2x+1=9-ax의 해가 x=2일 때, 상수 a의 값을 구하시오.'  # 130쪽 01번
PAIR = 'x-2=3x+4, x-a=4'  # 130쪽 06번


@pytest.fixture
def config():
    """실제 설정 파일을 읽는다."""
    return yaml.safe_load((Path(__file__).parents[1] / 'vision/problems.yaml').read_text())


def test_find_known():
    """주어진 해를 쓰고, 두 식의 해가 같은 문제는 차례로 풀어 문자마다 값을 구하는지 확인한다."""
    assert find_known(GIVEN) == {'x': 2, 'a': 6}
    assert find_known(PAIR) == {'x': -3, 'a': -7}


def test_find_steps():
    """□가 있는 식만 차례로 뽑고, 나란히 적힌 두 식을 나누고, x로 읽힌 곱하기를 되돌리는지 확인한다."""
    assert find_steps('x=2를 대입하면\n-2×□+1=9-ax□\n2a=□ ∴ a=□') == ('-2×□+1=9-a×□', '2a=□', 'a=□')
    assert find_steps('-2x=6 ∴x=□\n구한 해 x=□을 x-a=4에 대입하면\n□-a=4 a=□') == ('x=□', 'x=□', '□-a=4', 'a=□')
    assert find_steps('x=2를 대입하면') == ()


@pytest.mark.parametrize('problem,steps,expected', [
    (GIVEN, ('-2×□+1=9-a×□', '2a=□', 'a=□'), [2, 2, 12, 6]),
    (PAIR, ('x=□', 'x=□', '□-a=4', 'a=□'), [-3, -3, -3, -7]),
    (GIVEN, ('□a=□', 'a=□'), []),  # 2a=12도 a=6도 맞아 칸의 값이 하나가 아니다
    (GIVEN, ('b=□',), []),  # 모르는 문자가 남는다
    ('연속하는 세 정수의 합이 45일 때, 가장 작은 수를 구하시오.', ('x=□',), [])])
def test_find_rights(problem, steps, expected):
    """칸마다 들어갈 값이 하나로 정해질 때만 계산하는지 확인한다."""
    assert find_rights(problem, steps) == expected


@pytest.mark.parametrize('text,dash,expected', [
    ('6', 0, 6), ('b', 0, 6), ('②', 0, 2), (r'\(12\)', 0, 12), ('-3', 0.3, -3), ('3', 0.3, -3), ('=3', 0, 3), (r'\frac{1}{2}', 0, Fraction(1, 2)), ('+5', 0.3, 5),
    ('-3', 0, None), ('3', 0.18, None), ('x', 0, None), ('', 0, None), ('1/0', 0, None)])
def test_read_value(config, text, dash, expected):
    """글자로 읽힌 숫자를 되돌리고, 부호는 가로획의 길이로 정하고, 어느 쪽인지 모르면 정하지 않는지 확인한다."""
    assert read_value(text, dash, config) == expected


@pytest.mark.parametrize('values,expected', [
    ([6, 6, 6], 6), ([6, 6], None), ([6, 6, 7], None), ([6, 6, 6, 7], 6), ([12, 2, 12, 2], 12), ([None, None, 6, 6, 6], 6), ([], None), ([3, -3, 3, -3], -3), ([3, 3, 3, -3], 3)])
def test_settle(config, values, expected):
    """세 번 넘게 읽고 넷 중 셋이 같아야 정하며, 테두리에 붙어 1을 놓친 2는 12로, 부호를 놓친 3은 -3으로 보는지 확인한다."""
    assert settle(values, config) == expected


@pytest.mark.parametrize('right,whole,bare,front,expected', [
    (6, [7, 7, 7], [6, 6, 6], 0, Blank(6, 6, 'O')),  # 테두리와 겹친 6은 그대로 자르면 7로 읽힌다
    (12, [12, 12, 12], [2, 2, 12], 0, Blank(12, 12, 'O')), (12, [12, 12, 12], [2, 2, 2], 0, Blank(12, None, None)),
    (-7, [7, 7, 7], [7, 7, 7], 0, Blank(-7, 7, 'X')), (-7, [7, 7, 7], [7, 7, 7], 0.8, Blank(-7, None, None)),  # 부호를 등호 위에 겹쳐 썼을 수 있다
    (6, [5, 5, 5], [5, 5, 5, 6], 0, Blank(6, None, None)), (6, [5, 5, 5], [8, 8, 8], 0, Blank(6, None, None)), (6, [None] * 3, [None] * 3, 0, Blank(6, None, None))])
def test_judge(config, right, whole, bare, front, expected):
    """두 가지로 읽은 값이 같을 때만 틀렸다고 하고, 맞는 값이 한 번이라도 읽혔으면 틀렸다고 하지 않는지 확인한다."""
    assert judge(right, whole, bare, config, front) == expected


def test_match_count(config):
    """칸이 하나 많으면 칸이 아닐 것 같은 것을 빼고, 뚜렷하지 않거나 수가 안 맞으면 그 사진을 쓰지 않는지 확인한다."""
    boxes = [Box(0, 0, 9, 9, 0.4), Box(20, 0, 29, 9, 0.5), Box(40, 0, 49, 9, 0.9)]
    assert match_count(boxes, 3, config) == boxes and match_count(boxes, 2, config) == boxes[:2]
    assert match_count(boxes[:2], 1, config) == [] and match_count(boxes, 1, config) == []


def run(monkeypatch, config, written, count=5):
    """칸 네 개가 보이는 사진 count장을 채점한다. written은 칸마다 쓴 글이고 빈 글이면 비었다. (결과, 읽은 횟수)를 반환한다."""
    image, calls = np.full((200, 300, 3), 200, np.uint8), []
    shots = [Shot(image, 21, 26, 40 - index, str(index), None, image, (0, 0, 300, 200), (10, 10, 40, 31), 200) for index in range(count)]
    boxes = [Box(60 + 50 * index, 100, 84 + 50 * index, 121, 0.4) for index in range(4)]
    monkeypatch.setattr(blank, 'find_boxes', lambda *_: boxes)
    monkeypatch.setattr(blank, 'take_writing', lambda dark, box, digit: Writing(np.full((9, 9 + boxes.index(box), 3), 255, np.uint8) if written[boxes.index(box)] else None, 0, 0))

    def read(patch):
        """줄 전체면 인쇄된 식을, 칸 하나면 거기 쓴 글을 돌려준다."""
        calls.append(patch.shape)
        if patch.shape[1] > 500:
            return 'x=2를 대입하면\n-2×□+1=9-a×□\n2a=□ ∴ a=□'
        return written[patch.shape[1] - 9] if patch.shape[0] == 9 else written[(len(calls) - 3) // 2 % 4]
    return read_blanks(GIVEN, shots, read, config), len(calls)


def test_read_blanks(monkeypatch, config):
    """모두 맞으면 세 장만 읽고, 틀린 칸과 빈 칸을 가리며, 쓸 수 있는 사진이 모자라면 정하지 않는지 확인한다."""
    blanks, calls = run(monkeypatch, config, ['2', '2', '12', '6'])
    assert [one.mark for one in blanks] == ['O'] * 4 and calls == 2 + 3 * 8
    assert [one.mark for one in run(monkeypatch, config, ['2', '2', '12', '5'])[0]] == ['O', 'O', 'O', 'X']
    assert [one.mark for one in run(monkeypatch, config, [''] * 4)[0]] == [''] * 4
    assert run(monkeypatch, config, ['2', '2', '12', '6'], count=2)[0] == []


def test_not_blank_problem(monkeypatch, config):
    """칸이 없는 문제는 글을 한 번도 읽지 않고 빈 목록인지 확인한다."""
    image = np.full((200, 300, 3), 200, np.uint8)
    shots = [Shot(image, 21, 26, 40, str(index), None, image, (0, 0, 300, 200), (10, 10, 40, 31), 200) for index in range(5)]
    assert read_blanks(GIVEN, shots, lambda _: pytest.fail('읽으면 안 된다'), config) == []
