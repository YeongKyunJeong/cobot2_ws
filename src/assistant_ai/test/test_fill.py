"""풀이의 칸을 채우는 문제를 사진에서 읽는 것을 OCR 없이 확인한다. 사진은 그려서 만들고, 읽는 모델 대신 정해 둔 글을 돌려준다. 문제는 모두 새로 지었다."""
from pathlib import Path

import cv2
import numpy as np
import pytest
import yaml

from assistant_ai import fill
from assistant_ai.boxes import Box, Writing
from assistant_ai.fill import (EMPTY, Entry, Fill, draw_letters, find_answer, find_fills, find_tinted, has_fills, is_supported, look_fills, measure_corner, mend_brackets, read_answer,
                               read_entries, read_entry, read_fill, read_printed, settle_entry, split_statement, take_boxes)
from assistant_ai.marking import measure_dark
from assistant_ai.vote import Reading, Shot

DIGIT = 21
SPOTS = [(150, 100, 178, 124), (260, 100, 288, 124)]
COUNT = '72의 약수의 개수를 구하시오.\n72=2^3×3^2이므로\n(□+1)×(□+1)=□'
LETTERS = {'x', 'a'}


@pytest.fixture
def config():
    """실제 설정 파일을 읽는다."""
    return yaml.safe_load((Path(__file__).parents[1] / 'vision/problems.yaml').read_text())


def draw(strokes=(), boxes=SPOTS, lines=(), bubble=None):
    """문제 번호와 식, 흐린 네모 칸, 답을 적는 밑줄이 인쇄된 사진에 연필 획을 그린다. bubble은 말풍선의 (x0, y0, x1, y1)이다."""
    big = np.full((260 * 4, 420 * 4, 3), 200, np.uint8)
    if bubble:
        cv2.rectangle(big, tuple(4 * side for side in bubble[:2]), tuple(4 * side for side in bubble[2:]), (215, 180, 200), -1)
    cv2.putText(big, '01', (30 * 4, 50 * 4), cv2.FONT_HERSHEY_SIMPLEX, 3.6, (90, 90, 90), 12, cv2.LINE_AA)
    cv2.putText(big, 'x-2=3x+4', (90 * 4, 50 * 4), cv2.FONT_HERSHEY_SIMPLEX, 2.6, (110, 110, 110), 7, cv2.LINE_AA)
    for x0, y0, x1, y1 in boxes:
        cv2.rectangle(big, (x0 * 4 + 2, y0 * 4 + 2), (x1 * 4 + 2, y1 * 4 + 2), (150, 150, 150), 5)
    for x0, y, x1 in lines:
        cv2.line(big, (x0 * 4, y * 4 + 2), (x1 * 4, y * 4 + 2), (140, 140, 140), 5)
    for points in strokes:
        cv2.polylines(big, [np.round(np.array(points) * 4).astype(np.int32)], False, (50, 50, 50), 11, cv2.LINE_AA)
    return cv2.resize(big, (420, 260), interpolation=cv2.INTER_AREA)


def shoot(image, name='a'):
    """그린 사진을 문제 하나를 자른 Shot으로 만든다."""
    return Shot(image, DIGIT, DIGIT, 40, name, None, image, (0, 0, 420, 260), (30, 30, 62, 51), 260)


def ring(x, y, size):
    """(x, y)가 가운데인 ○의 획이다."""
    return [(x + size / 2 * np.cos(turn), y + size / 2 * np.sin(turn)) for turn in np.linspace(0, 2 * np.pi, 40)]


def test_look_fills(config):
    """칸은 찾고, 말풍선 줄의 오른쪽에 있는 네모와 손으로 그린 ○는 빼는지 확인한다."""
    assert len(look_fills(shoot(draw()), config)) == 2
    assert len(look_fills(shoot(draw(bubble=(200, 96, 250, 128))), config)) == 1  # 말풍선 오른쪽의 캐릭터다
    image = draw([ring(164, 170, 32)])
    assert len(look_fills(shoot(image), config)) == 2
    assert measure_corner(measure_dark(image), Box(148, 154, 180, 186)) < config['fill_corner'] < measure_corner(measure_dark(image), Box(*SPOTS[0]))


def test_small_fills(config):
    """지수 자리와 분수 자리의 작은 칸은 찾고, 글줄에 나란히 놓였거나 옆에 획이 붙은 작은 네모는 글자로 보고 빼는지 확인한다."""
    base, raised, level = [(135, 196), (138, 193), (142, 194), (142, 199), (135, 208), (143, 208)], (150, 184, 160, 194), (150, 196, 160, 206)
    assert len(look_fills(shoot(draw([base], boxes=[raised])), config)) == 1  # 2^□
    assert look_fills(shoot(draw([base], boxes=[level])), config) == []
    assert look_fills(shoot(draw([base, [(165, 178), (165, 204)]], boxes=[raised])), config) == []  # '마'의 ㅁ이다
    assert look_fills(shoot(draw([base, [(146, 200), (164, 200)]], boxes=[raised])), config) == []  # '모'의 ㅁ이다
    above = (150, 180, 164, 194)
    assert len(look_fills(shoot(draw([[(144, 198), (170, 198)]], boxes=[above])), config)) == 1  # 가로선 위의 분자다


def test_fraction_box(config, monkeypatch):
    """분수의 가로선을 변으로 본 큰 네모가 먼저 잡혀도, 그것을 버린 뒤 안쪽의 진짜 칸을 남기는지 확인한다."""
    real, wrong = Box(150, 180, 164, 194), Box(150, 180, 164, 206)
    monkeypatch.setattr(fill, 'find_boxes', lambda image, digit, start, setting: [real if setting['box_height'] == config['fill_small'] else wrong])
    assert look_fills(shoot(draw([[(144, 198), (170, 198)]], boxes=[real])), config) == [real]


def test_find_tinted(config):
    """색이 있는 말풍선만 찾고, 천천히 어두워지는 종이는 세지 않는지 확인한다."""
    (found,) = find_tinted(draw(bubble=(200, 180, 330, 205)), DIGIT, config)
    assert all(abs(one - other) <= 9 for one, other in zip(found, (200, 180, 330, 205)))
    shade = np.linspace(1, 0.7, 420)[None, :, None]
    assert find_tinted((draw() * shade).astype(np.uint8), DIGIT, config) == []


def test_has_fills(config):
    """두 장 넘게 칸이 보여야 칸을 채우는 문제로 보고, 겹친 사진 두 장 넘게 같은 자리에 있는 칸만 쓰는지 확인한다."""
    blank, one, both = (shoot(draw(boxes=SPOTS[:count]), str(count)) for count in (0, 1, 2))
    assert has_fills([blank, one, both], config) and not has_fills([blank, blank, both], config)
    assert len(find_fills([one, both, both], config)) == 2 and len(find_fills([one, one, both], config)) == 1


def test_draw_letters():
    """칸이 테두리까지 지워지고 그 자리에 글자가 그려지며, 다른 곳은 그대로인지 확인한다."""
    image = draw([[(164, 104), (164, 120)]])
    clean = draw_letters(image, [Box(*spot) for spot in SPOTS], DIGIT, 'HE')
    assert clean[101:124, 150].min() > 180 and clean[112, 160:168].max() < 160  # H의 가로획
    assert (clean[:90] == image[:90]).all() and np.abs(clean[104:120, 155:173].astype(int) - clean[104:120, 265:283]).max() > 60


def test_find_answer(config):
    """답을 적는 밑줄 위에 쓴 글씨만 찾는지 확인한다. 분수의 가로선과 칸의 글씨, 인쇄된 식은 아니다."""
    five = [(310, 62), (300, 62), (299, 70), (308, 72), (306, 80), (298, 80)]
    spilled = find_answer(draw([five], lines=[(270, 84, 360)]), DIGIT, config)
    rows, columns = np.flatnonzero(spilled.any(axis=1)), np.flatnonzero(spilled.any(axis=0))
    assert 58 <= rows[0] <= 63 and 78 <= rows[-1] <= 83 and 295 <= columns[0] and columns[-1] <= 313
    assert find_answer(draw(lines=[(270, 84, 360)]), DIGIT, config) is None
    assert find_answer(draw([five], lines=[(290, 84, 320)]), DIGIT, config) is None  # 짧은 분수의 선이다
    assert find_answer(draw([five, [(313, 92), (302, 100), (316, 104)], [(330, 92), (330, 106)]], lines=[(270, 84, 360)]), DIGIT, config) is None  # 아래에 분모가 있다


@pytest.mark.parametrize('text,mended', [
    ('=+1□-3)\n=□', '=+(□-3)\n=□'), ('|□+1)×(□+1)=□', '(□+1)×(□+1)=□'), ('3×(□|+10=□', '3×(□)+10=□'), ('3×(□+10=□)', ''), ('|□|=3', '|□|=3'),
    ('점 (□, 2)는\n(가)에서 구한', '점 (□, 2)는\n(가)에서 구한'), ('a)는 칸이 없는 줄\nx=□', 'a)는 칸이 없는 줄\nx=□')])
def test_mend_brackets(text, mended):
    """칸 옆에서 1이나 |로 읽힌 괄호만 고치고, 괄호까지 지워진 글은 버리는지 확인한다."""
    assert mend_brackets(text) == mended


@pytest.mark.parametrize('text,letters,taken', [
    ('01 2x=A \\(\\therefore\\) x= B', 'AB', '2x=□∴x=□'), ('01 a-3=A a=B', 'AB', 'a-3=□, a=□'), ('01 Aa=12, a=B', 'AB', '□a=12, a=□'),
    ('01 3x(A)+1=B', 'AB', '3×(□)+1=□'), ('01 다음 □ 안에 알맞은 수를 쓰시오. 2x=A', 'A', '다음 빈칸에 알맞은 수를 쓰시오. 2x=□'), ('01 □+A=3', 'A', ''), (r'01 a×a×3=A\uwave(a)', 'A', ''), ('01 a×3=A(^B)', 'AB', ''), ('01 12=2^A×3\n^B', 'AB', '12=2^□×3^□'),  # 모델이 인쇄된 □를 그대로 읽었다
    ('01 3×|A|+10=B', 'AB', '3×(□)+10=□'), ('01 |-3|+|A|=B', 'AB', '|-3|+|□|=□'), ('01 절댓값이 3인 수는 |A|=3', 'A', '절댓값이 3인 수는 |□|=3'),  # 절댓값 문제가 아니면 괄호다
    ('01 =+1A-3)\n=B', 'AB', '=+(□-3)\n=□'), ('01 1300+A=B6', 'AB', '1300+□=□'), ('01 5+A=B!\n2×A', 'AB', ''), ('01 5+A=B!', 'AB', '5+□=□'), ('01 2×A=B>\n끝', 'AB', '2×□=□\n끝'), ('01 A:3=B:9', 'AB', '□:3=□:9'), ('01 2A=12', 'A', ''), ('01 90=2×3^A×501으로 B이다.', 'AB', '90=2×3^□×5이므로 □이다.'), ('01 3°C는 A °C', 'A', '3℃는 □℃'),
    ('01 2x=B, x=A', 'AB', ''), ('01 2x=A', 'AB', ''), ('01 A+A=B', 'AB', '')])
def test_take_boxes(text, letters, taken):
    """그려 넣은 글자가 차례대로 한 번씩 읽힌 글만 □로 바꾸고, 나란한 두 식이 붙지 않는지 확인한다."""
    assert take_boxes(text, 1, letters) == taken


@pytest.mark.parametrize('text', [r'01 \(=2^{A×3}B\)', '01 =2A×3B', r'01 \(=2^{A}\times3^{B}\)', '01 =2^A×3^B'])
def test_take_raised(text):
    """지수 자리의 칸은 어떻게 읽혀도 지수로 바로잡고, 다른 칸은 그대로 두는지 확인한다."""
    assert take_boxes(text, 1, 'AB', 'AB') == '=2^□×3^□' and take_boxes('01 2^A=B', 1, 'AB', 'A') == '2^□=□'


@pytest.mark.parametrize('texts,expected', [
    ([('2x=A, x=B',) * 2] * 2 + [('2x=A, x=B', '2x=A_, x=B')], '2x=□, x=□'), ([('2x=A, x=B', '3x=A, x=B')] * 3, ''),  # 넘친 획을 지운 것과 그대로 둔 것이 언제나 다르다
    ([('3×(A)+1=B', '3×(A+1=B)')] * 3, '3×(□)+1=□'), ([('3×(A)+1=B', '3×(A+1=B)')] * 2, ''),  # 한쪽은 괄호까지 지워졌다. 세 장은 같아야 한다
    ([('2x=A, x=B',) * 2, ('3x=A, x=B',) * 2, ('5x=A, x=B',) * 2], ''), ([('읽을 수 없음',) * 2] * 3, '')])
def test_read_printed(monkeypatch, config, texts, expected):
    """사진과 지운 방법마다 읽은 글을 투표해 정하고, 갈리면 정하지 않는지 확인한다."""
    monkeypatch.setattr(fill, 'cut_printed', lambda shot, boxes, letters, config: [((way,), text) for way, text in enumerate(texts[shot])])
    assert read_printed([(index, []) for index in range(len(texts))], 1, 'AB', '', lambda pictures, length: pictures, config) == expected


def test_read_more(monkeypatch, config):
    """다섯 장으로 정하지 못할 때만 남은 사진을 읽어 함께 투표하는지 확인한다."""
    asked, odd, even = [], '2x=A, x=B', '3x=A, x=B'
    monkeypatch.setattr(fill, 'cut_printed', lambda shot, boxes, letters, config: [((0, 1), shot)])
    look = lambda pictures, length: asked.append(len(pictures)) or pictures
    assert read_printed([(text, []) for text in (odd, odd, even, even, '', odd, odd, odd)], 1, 'AB', '', look, config) == '2x=□, x=□' and asked == [5, 3]
    assert read_printed([(text, []) for text in [odd] * 8], 1, 'AB', '', look, config) == '2x=□, x=□' and asked == [5, 3, 5]
    assert read_printed([(text, []) for text in (odd, even, '')], 1, 'AB', '', look, config) == '' and asked == [5, 3, 5, 3]


@pytest.mark.parametrize('text,dash,after,clear,value', [
    ('12', 0, '', False, '12'), ('+7', 0, ',', True, '+7'), ('3', 0.4, '', False, '-3'), ('-40', 0.1, '', True, '-40'), ('-40', 0.1, '', False, None), ('-8', 0.18, '', False, '-8'), ('4', 0.25, '', True, '4'),
    ('ll', 0, '', False, '11'), ('lo', 0, '', True, '10'), ('$3x$', 0, '', False, '3x'), ('-3x', 0.4, '', False, '-3x'), ('6x', 0, 'x=12', False, '6'), ('5이', 0, '이므로', False, '5'), ('-3°', 0.4, '℃로', False, '-3'),
    ('zi', 0, '', False, None), ('2+x', 0, '', False, '2+x'), ('교환', 0, '법칙', False, '교환'), ('1/2', 0, '', False, '1/2'), ('?', 0, '', False, None), ('x=2=3', 0, '', False, None)])
def test_read_entry(config, text, dash, after, clear, value):
    """칸에 쓴 수와 식, 말을 가리고, 부호를 정하고, 칸 뒤에 인쇄된 글자를 떼는지 확인한다. 책에 없는 문자는 잘못 읽은 것이다."""
    assert read_entry(text, dash, after, LETTERS, config, clear) == value


def write(front=0, full=False):
    """글씨가 있는 칸의 Writing이다."""
    return Writing(np.zeros((9, 9, 3), np.uint8), 0, front, np.zeros((9, 9, 3), np.uint8), full)


def test_settle_entry(config):
    """두 가지로 읽은 것을 따로 정하고, 같은 뜻인 것을 함께 세고, 옆 글자가 붙어 읽혔을 수 있는 것과 잘렸을 수 있는 것을 남기는지 확인한다."""
    assert settle_entry(['0.5', '1/2', '1/2'], ['3', '5', None], [write()] * 3, '', config) == Entry('0.5', None, frozenset({'0.5', '1/2', '3', '5'}))
    assert settle_entry(['-70'] * 3, ['-701'] * 3, [write()] * 3, '이다.', config).others == {'-70', '-701', '-7'}
    entry = settle_entry(['3'] * 3, ['3'] * 3, [write(0.9, True)] * 3, '', config)
    assert entry.hidden and entry.full


def test_read_entries(monkeypatch, config):
    """세 장에서 두 가지로 같게 읽힌 칸은 더 읽지 않고, 절반 넘게 빈 칸은 빈 것으로 보고, 칸 뒤에 글자가 있는지 알려 주는지 확인한다."""
    said, asked = [['12', '12'], ['7', '1'], ['', '']], []

    def read_written(group, spots, read, config, followed):
        """사진마다 칸에 쓴 것을 돌려준다."""
        asked.append((len(group), list(spots), followed))
        return [(spot, *said[spot], write() if said[spot][0] else Writing(None, 0, 0, None)) for _ in group for spot in spots]
    monkeypatch.setattr(fill, 'read_written', read_written)
    entries = read_entries([None] * 8, '2x=□이므로 x=□, y=□', None, config)
    assert entries == [Entry('12', '12', frozenset({'12'})), Entry('7', '1', frozenset({'7', '1'})), EMPTY]
    assert asked == [(3, [0, 1, 2], [True, None, False]), (5, [1], [True, None, False])]


@pytest.mark.parametrize('text,wholes,statement,full', [
    (COUNT, [], '72의 약수의 개수를 구하시오.', COUNT), ('다음 빈칸에 알맞은 수를 써넣으시오.\n2×□=6', [], '다음 빈칸에 알맞은 수를 써넣으시오.\n2×□=6', None),
    ('x-2=3x+4, x-a=4\nx-2=3x+4를 풀면\nx=□', [], 'x-2=3x+4, x-a=4', None), ('어떤 수는?\n2x=□', [], '어떤 수는?', None),
    ('18=2×□, 24=2×□', ['두 수 18, 24의 최대공약수를 구하시오.\n18=2×9'] * 2 + ['구하시오.'], '두 수 18, 24의 최대공약수를 구하시오.', '두 수 18, 24의 최대공약수를 구하시오.\n18=2×□, 24=2×□'),
    ('18=2×□', ['최대공약수를 구하시오.', '최대공약수를 구하시요.'], '18=2×□', None)])
def test_split_statement(text, wholes, statement, full):
    """인쇄된 글에서 문제만 떼고, 빠진 물음은 통째로 읽은 글에서 두 장 넘게 같을 때만 가져오는지 확인한다."""
    assert split_statement(text, wholes) == (statement, full or text)


@pytest.mark.parametrize('text, wholes, right', [
    ('a=2, b=500, a+b를\n0\n구하시오.\n□+□=□', ['01\na=2, b=5일 때, a+b를 구하시오.'] * 3, False), ('a=2, b=5일 때, a+b를 구하시오.\n□+□=□', ['01\na=2, b=5일 때, a+b를 구하시오.'] * 3, True),
    ('01a=2, b=5일 때, a+b를 구하시오.\n□+□=□', ['a=2, b=5일 때, a+b를 구하시오.', 'a=2, b=51, a+b를 구하시오.'], True), ('84를 구하시오. 84=□', ['01', '84를'], True),
    ('84를 구하시오. 84=□', ['84를 구하시오.', '34를 구하시오.', '34를 구하시오.'], False), ('2x=□', ['2x=6을 푸시오.'], True), ('역수를 구하시오.\n□', ['3의 역수를 구하시오.'], True)])
def test_is_supported(text, wholes, right):
    """물음의 수가 통째로 읽은 글과 다르면 믿지 않고, 견줄 것이 없으면 그대로 두는지 확인한다."""
    assert is_supported(text, wholes) == right


def test_read_answer(monkeypatch, config):
    """밑줄에 쓴 것이 절반 넘는 사진에서 보일 때만 읽고, 두 가지로 읽은 답을 따로 두는지 확인한다."""
    five = [(310, 62), (300, 62), (299, 70), (308, 72), (306, 80), (298, 80)]
    wrote, empty = shoot(draw([five], lines=[(270, 84, 360)])), shoot(draw(lines=[(270, 84, 360)]))
    whole = [('문제', None)]
    final = read_answer([wrote] * 3, '문제', whole, lambda pictures, length: ['x=5', '5개'] * 3, config)
    assert (final.text, final.answer, final.reason, final.finals) == ('문제', '5', '', (('문제', 'x=5'),) * 3) and final.pairs == [('문제', '5')] * 3 + [('문제', None)]
    assert read_answer([wrote, empty, empty], '문제', whole, lambda *_: pytest.fail('읽으면 안 된다'), config) is None


def test_read_fill(monkeypatch, config):
    """문제와 칸을 담은 Reading을 만들고, 칸이 없거나 글을 못 정했거나 답을 쓰는 칸이 아니면 None인지 확인한다."""
    shots, boxes, entries = [shoot(draw(), str(index)) for index in range(5)], [Box(*spot) for spot in SPOTS], [Entry('3', '3', frozenset({'3'})), EMPTY]
    text, asked = ['2x=□이므로 x=□'], []
    monkeypatch.setattr(fill, 'clear_shots', lambda shots, config: shots[:3])
    monkeypatch.setattr(fill, 'find_fills', lambda clear, config: boxes)
    monkeypatch.setattr(fill, 'carry_boxes', lambda base, boxes, photos: [boxes] * len(photos))
    monkeypatch.setattr(fill, 'read_printed', lambda ready, number, letters, raised, read, config: asked.append(raised) or text[0])
    monkeypatch.setattr(fill, 'read_entries', lambda ready, text, read, config: entries[:text.count('□')])
    whole, passed = Reading('', None, '', [('점 A', None)]), []
    monkeypatch.setattr(fill, 'read_answer', lambda shots, text, pairs, read, config: passed.append(pairs))

    def run():
        """다섯 장을 읽는다."""
        return read_fill(shots, 1, whole, None, config)
    assert run() == Reading('2x=□이므로 x=□', '3, ', '', whole.pairs, fills=Fill('2x=□이므로 x=□', tuple(entries))) and asked == [''] and passed == [()]
    entries[0] = EMPTY  # 칸이 모두 비었으면 통째로 읽은 답은 밑줄에 쓴 것이다
    assert run().answer == '' and passed[1] == whole.pairs
    entries[0] = Entry('3', '3', frozenset({'3'}))
    text[0] = '다음 □ 안에 알맞은 수를 써넣으시오. 2x=□'
    assert run().fills.text == '다음 빈칸에 알맞은 수를 써넣으시오. 2x=□' and run().answer == '3'
    for bad in ('', '다음 □ 안에 알맞은 □ 안에', '□\n2x=□'):
        text[0] = bad
        assert run() is None
    text[0], whole.pairs[:] = '84를 구하시오. 84=□', [('34를 구하시오.', None)] * 3
    assert run() is None
    entries[0] = EMPTY  # 물음을 잘못 읽었어도 아무것도 안 썼으면 안 푼 것이다
    assert run().answer == ''
    boxes.clear()
    assert run() is None
