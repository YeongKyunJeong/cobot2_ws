"""풀이 과정의 네모 칸에 들어갈 값을 계산하고 쓴 값과 견주는 것을 OCR 없이 확인한다. 읽는 모델 대신 정해 둔 글을 돌려준다."""
from collections import Counter
from fractions import Fraction
from pathlib import Path

import cv2
import numpy as np
import pytest
import yaml

from assistant_ai import blank
from assistant_ai.blank import Blank, cut_row, find_known, find_rights, find_steps, judge, mend_step, read_blanks, read_rows, read_value, settle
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
    """□가 있는 식만 차례로 뽑고, 나란히 적힌 두 식을 나누고, x로 읽힌 곱하기와 다른 모양의 네모를 되돌리는지 확인한다."""
    assert find_steps('x=2를 대입하면\n-2×□+1=9-ax□\n2a=□ ∴ a=□') == (('-2×□+1=9-a×□', '2a=□', 'a=□'), (0, 1, 2, 3), 4)
    assert find_steps('-2x=6 ∴x=□\n구한 해 x=□을 x-a=4에 대입하면\n□-a=4 a=□') == (('x=□', 'x=□', '□-a=4', 'a=□'), (0, 1, 2, 3), 4)
    assert find_steps('x=2를 대입하면') == ((), (), 0)
    assert find_steps('□에 알맞은 수\n2a=☐\n일차방□에 □') == (('2a=□',), (1,), 4)  # 식에 없는 □는 칸이 아니다
    assert find_steps('□ a=4 ∴ a=□7') == (('□a=4', 'a=□'), (0, 1), 2)  # 넘친 글씨가 지워지거나 숫자로 읽힌 것


@pytest.mark.parametrize('problem,step,mended', [
    (PAIR, '□a=4', '□-a=4'), (PAIR, '□=a=4', '□-a=4'), (PAIR, '□-a=4', '□-a=4'), (GIVEN, '-2×□1=9-a×□', '-2×□+1=9-a×□'), (GIVEN, '-2×□+1=9-a□', '-2×□+1=9-a×□'),
    (GIVEN, '2a=□', '2a=□'), (PAIR, 'x=□', 'x=□'), (GIVEN, '-2×□=9-a×□', '-2×□=9-a×□')])
def test_mend_step(problem, step, mended):
    """해를 넣는 줄에서 기호 하나가 빠지거나 다르게 읽힌 것만 문제의 식을 보고 바로잡고, 다른 줄과 많이 다른 줄은 그대로 두는지 확인한다."""
    assert mend_step(step, problem, find_known(problem)) == mended


@pytest.mark.parametrize('problem,steps,expected', [
    (GIVEN, ('-2×□+1=9-a×□', '2a=□', 'a=□'), [2, 2, 12, 6]),
    (PAIR, ('x=□', 'x=□', '□-a=4', 'a=□'), [-3, -3, -3, -7]),
    (GIVEN, ('□a=□', 'a=□'), []),  # 2a=12도 a=6도 맞아 칸의 값이 하나가 아니다
    (GIVEN, ('b=□',), []),  # 모르는 문자가 남는다
    (GIVEN, ('2a=□', 'a=□6'), []),  # 칸 밖으로 넘친 글씨가 식으로 읽혔다
    ('연속하는 세 정수의 합이 45일 때, 가장 작은 수를 구하시오.', ('x=□',), [])])
def test_find_rights(problem, steps, expected):
    """칸마다 들어갈 값이 하나로 정해질 때만 계산하는지 확인한다."""
    assert find_rights(problem, steps) == expected


@pytest.mark.parametrize('text,dash,expected', [
    ('6', 0, 6), ('b', 0, 6), ('②', 0, 2), (r'\(12\)', 0, 12), ('-3', 0.3, -3), ('3', 0.45, -3), ('3', 0.3, None), ('=3', 0, 3), (r'\frac{1}{2}', 0, Fraction(1, 2)), ('+5', 0.3, 5),
    ('-3', 0, None), ('3', 0.18, None), ('x', 0, None), ('', 0, None), ('1/0', 0, None), ('9', 0.3, 9), ('q', 0.25, 9), ('9', 0.45, None), ('-9', 0.3, -9)])
def test_read_value(config, text, dash, expected):
    """글자로 읽힌 숫자를 되돌리고, 부호는 가로획의 길이로 정하고, 어느 쪽인지 모르면 정하지 않는지 확인한다. 9의 고리는 부호인지 길이로 가릴 수 없다."""
    assert read_value(text, dash, config) == expected


@pytest.mark.parametrize('text,dash,expected', [('-3', 0, -3), ('60', 0.3, 60), ('3', 0.45, -3), ('9', 0.45, 9), ('4', 0.3, 4), ('+7', 0.45, 7)])
def test_read_clear(config, text, dash, expected):
    """사진 그대로의 획을 읽었으면 모델이 읽은 부호를 믿고, 가로획이 아주 길 때만 빠뜨린 부호로 보는지 확인한다. 60의 0.3은 6 옆에 남은 테두리 조각이다."""
    assert read_value(text, dash, config, True) == expected


@pytest.mark.parametrize('values,expected', [
    ([6, 6, 6], 6), ([6, 6], None), ([6, 6, 7], None), ([6, 6, 6, 7], 6), ([12, 2, 12, 2], 12), ([None, None, 6, 6, 6], 6), ([], None), ([3, -3, 3, -3], -3), ([3, 3, 3, -3], 3)])
def test_settle(config, values, expected):
    """세 번 넘게 읽고 넷 중 셋이 같아야 정하며, 테두리에 붙어 1을 놓친 2는 12로, 부호를 놓친 3은 -3으로 보는지 확인한다."""
    assert settle(values, config) == expected


@pytest.mark.parametrize('right,whole,bare,front,expected', [
    (6, [7, 7, 7], [6, 6, 6], 0, Blank(6, 6, 'O')), (3, [3, 3, 3], [1, 1, 1], 0, Blank(3, 3, 'O')),  # 한쪽이라도 맞는 값이면 잘못 읽은 것이 마침 맞은 것으로 보지 않는다
    (12, [12, 12, 12], [2, 2, 2], 0, Blank(12, 12, 'O')), (2, [12, 12, 12], [2, 2, 2], 0, Blank(2, None, None)),  # 2는 12에서 1을 놓친 것일 수 있다
    (-7, [7, 7, 7], [7, 7, 7], 0, Blank(-7, 7, 'X')), (-7, [7, 7, 7], [7, 7, 7], 0.8, Blank(-7, None, None)),  # 부호를 등호 위에 겹쳐 썼을 수 있다
    (6, [5, 5, 5], [5, 5, 5, 6], 0, Blank(6, None, None)), (6, [5, 5, 5], [8, 8, 8], 0, Blank(6, None, None)), (6, [None] * 3, [None] * 3, 0, Blank(6, None, None))])
def test_judge(config, right, whole, bare, front, expected):
    """두 가지로 읽은 값이 같을 때만 틀렸다고 하고, 맞는 값이 한 번이라도 읽혔으면 틀렸다고 하지 않는지 확인한다."""
    assert judge(right, whole, bare, config, front) == expected


def test_cut_row():
    """줄이 기울어 있어도 한 줄만 자르는지 확인한다. 윗줄과 아랫줄의 글씨는 들어오지 않는다."""
    image, slope = np.full((200, 400, 3), 220, np.uint8), 0.08
    for row, color in enumerate(((0, 0, 255), (0, 0, 0), (255, 0, 0))):
        cv2.line(image, (0, 70 + 30 * row), (399, 70 + 30 * row + int(400 * slope)), color, 4)
    row = [Box(x, int(90 + slope * (x + 12)), x + 24, int(110 + slope * (x + 12))) for x in (60, 300)]
    part = cut_row(image, row, slope, 21, 3).astype(int)
    assert part.shape[1] == 1200 and part.min() < 60 and np.abs(np.ptp(part, axis=2)).max() < 40  # 빨간 윗줄과 파란 아랫줄은 없다


BOXES = [Box(60, 100, 84, 121), Box(160, 98, 184, 119), Box(60, 130, 84, 151), Box(230, 170, 250, 190)]


@pytest.mark.parametrize('texts,steps,places', [
    ([['2a=□ a=□'], ['□-a=4'], ['가장 먼저 □']], ('2a=□', 'a=□', '□-a=4'), [0, 1, 2]),  # 식이 없는 줄은 캐릭터를 칸으로 잘못 찾은 것이다
    ([['2a=□ a=□'], ['□a=4'], ['']], ('2a=□', 'a=□', '□-a=4'), [0, 1, 2]),
    ([['2a=□ a=□'], ['a=4'], ['']], (), []), ([['2a=□ a=5'], ['□-a=4'], ['']], (), []),  # 칸이 있는 줄에서 □를 놓쳤다
    ([['2a=□ a=□'], ['2x+□=7', '2x□=7'], ['']], (), []),  # 넘친 것까지 지운 사진과 칸 안만 지운 사진이 끝까지 다르게 읽혔다
    ([['2a=□ a=□'], ['2x+□=7', '2x□=7', '2x+□=7', '2x+□=7'], ['']], ('2a=□', 'a=□', '2x+□=7'), [0, 1, 2])])
def test_read_rows(monkeypatch, config, texts, steps, places):
    """줄마다 두 사진에서 두 가지로 지워도 똑같이 읽힌 식만 쓰고, 정하지 못한 줄이 하나라도 있으면 채점하지 않는지 확인한다."""
    image, turn = np.full((200, 300, 3), 200, np.uint8), Counter()
    monkeypatch.setattr(blank, 'wipe_writing', lambda *_: image)
    monkeypatch.setattr(blank, 'cut_row', lambda photo, row, *_: 0 if row[0] is BOXES[0] else 1 if row[0] is BOXES[2] else 2)

    def read(rows):
        """줄마다 읽을 때마다 정해 둔 글을 차례로 돌려준다."""
        for row in rows:
            turn[row] += 1
            yield texts[row][(turn[row] - 1) % len(texts[row])]
    ready = [(Shot(image, 21, 26, 40, str(index)), BOXES) for index in range(4)]
    assert read_rows(ready, PAIR, read, config) == (steps, places)


def run(monkeypatch, config, written, count=5):
    """칸 네 개가 보이는 사진 count장을 채점한다. written은 칸마다 쓴 글이고 빈 글이면 비었다. (결과, 읽은 사진 수)를 반환한다."""
    image, calls = np.full((200, 300, 3), 200, np.uint8), []
    shots = [Shot(image, 21, 26, 40 - index, str(index), None, image, (0, 0, 300, 200), (10, 10, 40, 31), 200) for index in range(count)]
    boxes = [Box(60 + 50 * index, 100, 84 + 50 * index, 121) for index in range(4)]
    monkeypatch.setattr(blank, 'find_boxes', lambda *_: boxes)
    monkeypatch.setattr(blank, 'take_writing', lambda image, dark, box, digit, others, followed: Writing(*[np.full((9, 9 + boxes.index(box), 3), 255, np.uint8) if written[boxes.index(box)] else None, 0, 0, np.zeros((9, 9, 3), np.uint8)]))

    def read(patches):
        """줄 전체면 인쇄된 식을, 칸이면 거기 쓴 글을 돌려준다. 칸마다 두 가지로 자른 사진이 이어서 오고, 뒤의 것은 폭으로 어느 칸인지 안다."""
        calls.extend(patches)
        if patches and patches[0].shape[1] > 500:
            return ['x=2를 대입하면\n-2×□+1=9-a×□\n2a=□ ∴ a=□'] * len(patches)
        return [written[bare.shape[1] - 9] for bare in patches[1::2] for _ in range(2)]
    return read_blanks(GIVEN, shots, read, config), len(calls)


def test_read_blanks(monkeypatch, config):
    """맞은 칸은 세 장만 읽고 나머지 칸은 남은 사진까지 읽으며, 틀린 칸과 빈 칸을 가리고, 쓸 수 있는 사진이 모자라면 정하지 않는지 확인한다."""
    blanks, calls = run(monkeypatch, config, ['2', '2', '12', '6'])
    assert [one.mark for one in blanks] == ['O'] * 4 and calls == 2 + 3 * 8
    blanks, calls = run(monkeypatch, config, ['2', '2', '12', '5'])
    assert [one.mark for one in blanks] == ['O', 'O', 'O', 'X'] and calls == 2 + 3 * 8 + 2 * 2
    assert [one.mark for one in run(monkeypatch, config, [''] * 4)[0]] == [''] * 4
    assert run(monkeypatch, config, ['2', '2', '12', '6'], count=2)[0] == []


def test_not_blank_problem(monkeypatch, config):
    """칸이 없는 문제는 글을 한 번도 읽지 않고 빈 목록인지 확인한다."""
    image = np.full((200, 300, 3), 200, np.uint8)
    shots = [Shot(image, 21, 26, 40, str(index), None, image, (0, 0, 300, 200), (10, 10, 40, 31), 200) for index in range(5)]
    assert read_blanks(GIVEN, shots, lambda _: pytest.fail('읽으면 안 된다'), config) == []
