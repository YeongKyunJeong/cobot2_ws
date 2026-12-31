"""안내문을 읽는 일과 채점을 확인한다. 읽는 함수는 정해 둔 글을 돌려주는 가짜다."""
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest
import yaml

from assistant_ai import grade as grade_module
from assistant_ai.blank import Blank
from assistant_ai.grade import CANNOT, SPLIT, UNFINISHED, fill_answer, grade, grade_blanks, grade_page, needs_notice
from assistant_ai.notice import cut_notice, find_notices, parse_notice
from assistant_ai.problems import Problem
from assistant_ai.vote import UNREAD, Reading, Shot

LINEAR = '[01~04] 다음 중 일차방정식인 것에는 ○표, 아닌 것에는 ×표\n를 하시오.'
SOLUTION = r'\[04 \sim 07\] 다음 [ ] 안의 수가 주어진 방정식의 해인 것에는 O표, 아닌 것에는 \times표를 하시오.'

# 시험용으로 지은 문장 문제와 객관식 문제. 답은 4와 ③이다
STORY = '농장에 오리와 염소가 모두 10마리 있는데 다리의 수를 세어 보니 모두 28개였다. 염소는 몇 마리인지 구하시오.'
CHOICES = '일차방정식 3x-4=x+2의 해는?\n①x=1\n②x=2\n③x=3\n④x=4\n⑤x=5'


class Teller:
    """문장 문제의 답을 정해 둔 가짜 story.Teller다."""

    def __init__(self, *rights):
        """rights는 (이름, 값) 목록이다. 비어 있으면 풀지 못한 것이다."""
        self.rights = [(name, Fraction(value)) for name, value in rights]

    def solve(self, text):
        """정해 둔 답을 주고, 없으면 None을 준다."""
        assert text == STORY
        return self.rights or None


@pytest.fixture
def config():
    """실제 설정 파일을 읽는다."""
    return yaml.safe_load((Path(__file__).parents[1] / 'vision/problems.yaml').read_text())


def shots(text, notice, count=5):
    """text와 notice로 읽힐 사진 count장을 만든다. 사진 대신 이름표를 넣어 가짜 read가 알아보게 한다."""
    class Paper(np.ndarray):
        """읽힐 글을 들고 있는 사진이다."""
    def paper(words):
        """words로 읽힐 사진을 만든다."""
        image = np.zeros((20, 400, 3), np.uint8).view(Paper)
        image.words = words
        return image
    return [Shot(paper(text), 20, 26, 40 - index, str(index), paper(notice)) for index in range(count)]


def read(image, _):
    """사진에 적어 둔 글을 돌려준다."""
    return image.words


@pytest.mark.parametrize('text,first,expected', [
    (LINEAR, 1, (4, 'linear')), (SOLUTION, 4, (7, 'solution')), ('( O )\n[08-11] 다음 중 항등식인 것에는 ○표, 아닌 것에는 ×표를', 8, (11, 'identity')),
    ('[15~18] 다음 중 옳은 것에는 ○표, 옳지 않은 것에는 ×표를 하시오.', 15, (18, 'true')), ('[05~08] 다음 일차방정식을 푸시오.', 5, (8, '')),
    ('[15~18] 다음 중 옳지 않은 것에는 ○표, 옳은 것에는 ×표를 하시오.', 15, (18, 'other')), (LINEAR, 2, None), ('x+5=3-8x ( O )', 2, None),
    ('[12~14] 다음 등식이 x에 대한 항등식이 되도록 하는 상수 a, b의 값을 각각 구하시오.', 12, (14, '')), ('3x+5=2 [-1]', 5, None),
    ('(-4.8)÷(-6)\n[05~07] 다음 수의 역수를 구하시오.', 5, (7, 'inverse')), ('[01~03] 다음 수의 절댓값을 구하시오.', 1, (3, 'other')),
    ('[04~05] 다음을 거듭제곱으로 나타내시오.', 4, (5, 'power')), ('[05~14] 다음 수를 소인수분해하시오.', 5, (14, 'factor')),
    ('[12~14] 다음 수의 약수의 개수를 구하시오.', 12, (14, 'count')), ('[06~09] 소인수분해를 이용하여 다음 수들의 최대공약수를 구하시오.', 6, (9, 'gcd')),
    ('[10~13] 다음 수들의 최소공배수를 소인수의 곱으로 나타내시오.', 10, (13, 'lcm')), ('[03~05] 다음 식을 기호 ×, ÷를 생략하여 나타내시오.', 3, (5, 'other')),
    ('[03~05] 다음 식을 곱셈 기호를 생략하여 나타내시오.', 3, (5, 'omit')), ('[01~04] 다음을 계산하시오.', 1, (4, 'simplify')),
    (r'[11~13] $x=-3$, $y=\frac{1}{2}$일 때, 다음 식의 값을 구하시오.', 11, (13, 'x=-3,y=1/2')), ('[11~13] 다음 식의 값을 구하시오.', 11, (13, ''))])
def test_parse_notice(text, first, expected):
    """안내문이 걸리는 번호와 ○표를 하라고 한 것을 찾는지 확인한다."""
    assert parse_notice(text, first) == expected


def test_cut_notice(config):
    """번호 바로 위를 자르고, 사진 위쪽이 모자라면 None인지 확인한다."""
    image = np.zeros((300, 500, 3), np.uint8)
    assert cut_notice(image, Problem(1, 0, (50, 140, 450, 200), (60, 150, 86, 170), True), config).shape == (100, 400, 3)
    assert cut_notice(image, Problem(1, 0, (50, 80, 450, 200), (60, 90, 86, 110), True), config) is None


def find_kinds(page, numbers, config):
    """번호마다 찾은 안내문이 묻는 것의 이름만 모은다."""
    return {number: notice.kind for number, notice in find_notices(page, numbers, read, config).items()}


def test_find_notices(config):
    """거슬러 올라가 가장 가까운 안내문만 쓰고, 안내문이 없으면 빼는지 확인한다."""
    page = {1: shots('', LINEAR), 2: shots('', 'x=1'), 4: shots('', 'x=1'), 5: shots('', '[05~08] 다음 일차방정식을 푸시오.'), 6: shots('', '')}
    assert find_kinds(page, [1, 2, 4, 6], config) == {1: 'linear', 2: 'linear', 4: 'linear', 6: ''}
    assert find_notices({1: shots('', LINEAR, 1)}, [1], read, config) == {}  # 한 장만으로는 믿지 않는다
    long = {number: shots('', '[01~14] 다음 수를 소인수분해하시오.' if number == 1 else '') for number in range(1, 16)}
    assert find_kinds(long, range(1, 15), config) == dict.fromkeys(range(1, 15), 'factor')  # 묶음이 길어도 뒷번호까지 찾는다
    assert 15 not in find_notices(long, [1, 15], read, config)


@pytest.mark.parametrize('text,answer,kind,state,right', [
    ('2x-11=4x+1', '-6', '', 'CORRECT', '-6'), ('2x-11=4x+1', '6', '', 'INCORRECT', '-6'), ('2x-11=4x+1', '-12/2', '', 'CORRECT', '-6'),
    ('2x=1', '0.5', '', 'CORRECT', '1/2'), ('2x=1', '1/0', '', 'UNCERTAIN', ''), ('2x-11=4x+1', '', '', 'BLANK', ''),
    ('x+5=3-8x', 'O', 'linear', 'CORRECT', 'O'), ('x+5=3-8x', 'X', 'linear', 'INCORRECT', 'O'), ('x+5=3-8x', 'O', '', 'UNCERTAIN', ''),
    ('x+5=3-8x', 'O', 'solution', 'UNCERTAIN', ''), ('x^2=4', '2', '', 'UNCERTAIN', ''),
    ('-6/7', '-7/6', 'inverse', 'CORRECT', '-7/6'), ('2.5', '5/2', 'inverse', 'INCORRECT', '2/5'), ('2.5', '2/5', '', 'UNCERTAIN', ''),
    ('3', 'O', 'inverse', 'UNCERTAIN', ''),
    ('ab+b/a^2', '0', 'a=-1,b=3', 'CORRECT', '0'), ('ab+b/a^2', '3', 'a=-1,b=3', 'INCORRECT', '0')])  # 답이 0이어도 채점한다
def test_grade(text, answer, kind, state, right):
    """값이 같으면 맞음, 다르면 틀림이고, 안내문이 없거나 풀 수 없으면 다시 확인인지 확인한다."""
    assert grade(Reading(text, answer, ''), kind)[:2] == (state, right)


def test_never_blame_misreading():
    """읽기를 믿을 수 없거나, 다르게 읽은 사진대로면 맞는 답일 때 틀렸다고 하지 않는지 확인한다."""
    assert grade(Reading('2x-11=4x+1', '6', '사진마다 다르게 읽힘')).state == 'UNCERTAIN'
    assert grade(Reading('2x-11=4x+1', None, '답을 정하지 못함')).state == 'UNCERTAIN'
    pairs = [('2x-11=4x+1', '6')] * 2
    assert grade(Reading('2x-11=4x+1', '6', '', pairs)).state == 'INCORRECT'
    assert grade(Reading('2x-11=4x+1', '6', '', pairs + [('2x-11=4x+1', '-6')])).state == 'UNCERTAIN'  # 답의 부호를 놓쳤을 수 있다
    assert grade(Reading('2x-11=4x+1', '6', '', pairs + [('2x-11=4x-23', '6')])).state == 'UNCERTAIN'  # 문제를 잘못 읽었을 수 있다


@pytest.mark.parametrize('answer,others,state,reason', [
    ('4', [''], 'CORRECT', ''), ('6', ['6', '6'], 'INCORRECT', ''), ('6', [''], 'UNCERTAIN', SPLIT), ('6', ['6', '4'], 'UNCERTAIN', SPLIT),
    ('4, 6', ['4, 6'], 'UNCERTAIN', SPLIT), ('', [''], 'BLANK', '')])
def test_grade_story(answer, others, state, reason):
    """마지막 답만 비교하고, 문제를 통째로 읽었을 때도 같은 답이 나온 적이 있어야 틀렸다고 하는지 확인한다."""
    result = grade(Reading(STORY, answer, '', [(STORY, other) for other in others]), '', Teller(('염소', 4)))
    assert result[:3] == (state, '염소 4' if answer else '', reason)


def test_unsolved_story():
    """문장 문제를 풀어 줄 것이 없거나 풀지 못했으면 틀렸다고 하지 않는지 확인한다."""
    reading = Reading(STORY, '6', '', [(STORY, '6')] * 3)
    assert grade(reading)[:3] == grade(reading, '', Teller())[:3] == ('UNCERTAIN', '', CANNOT)


@pytest.mark.parametrize('text,answer,others,state', [
    (CHOICES, '③', [], 'CORRECT'), (CHOICES, '②', [], 'INCORRECT'), (CHOICES, '②', ['③'], 'UNCERTAIN'), (CHOICES, '', [], 'BLANK'),
    (CHOICES.replace('x=3', ''), '③', [], 'CORRECT'), (CHOICES.replace('x=3', ''), '②', [], 'UNCERTAIN')])
def test_grade_choice(text, answer, others, state):
    """고른 번호를 계산한 번호와 비교하고, 한 장이라도 맞는 번호로 보였거나 맞는 선택지를 못 읽었으면 틀렸다고 하지 않는지 확인한다."""
    assert grade(Reading(text, answer, '', [(text, other) for other in others])).state == state


@pytest.mark.parametrize('found,answer', [((3, [3, 3, None, 3]), '③'), ((0, [0] * 5), ''), ((None, [2, 3, 2, 3]), None)])
def test_fill_choice(monkeypatch, config, found, answer):
    """사진에서 찾은 번호를 답으로 채우고 사진마다 본 번호도 남기는지 확인한다."""
    monkeypatch.setattr(grade_module, 'find_choice', lambda *_: found)
    filled = fill_answer(Reading(CHOICES, None, UNREAD, [(CHOICES, None)] * 3), [], read, config)
    assert filled.answer == answer and filled.reason == ('' if answer is not None else UNREAD)
    assert [seen for _, seen in filled.pairs[3:]] == ['①②③④⑤'[check - 1] for check in found[1] if check]


@pytest.mark.parametrize('answers,whole,answer', [
    (['4', '4', '4'], '4', '4'), (['4', '6', '4', '4', '4'], '', '4'), ([''] * 5, '', ''), ([''] * 5, '4', None), ([''] * 5, None, None), ([''] * 3, '', None), (['4', '6'], '', None)])
def test_fill_story(monkeypatch, config, answers, whole, answer):
    """따로 읽은 마지막 답으로 채우고, 통째로 읽었을 때 무언가 쓰여 있었으면 안 풂으로 정하지 않는지 확인한다."""
    monkeypatch.setattr(grade_module, 'read_final', lambda *_: answers)
    filled = fill_answer(Reading(STORY, None, UNREAD, [(STORY, whole)] * 3), [], read, config)
    assert filled.answer == answer and filled.reason == ('' if answer is not None else UNREAD)


@pytest.mark.parametrize('marks,state,reason', [
    ('OOO', 'CORRECT', ''), ('OXO', 'INCORRECT', ''), ('X?-', 'INCORRECT', ''), ('---', 'BLANK', ''), ('OO-', 'UNCERTAIN', UNFINISHED), ('OO?', 'UNCERTAIN', SPLIT)])
def test_grade_blanks(marks, state, reason):
    """칸이 모두 맞아야 맞음이고, 하나라도 뚜렷이 틀리면 틀림, 모두 비었으면 안 풂인지 확인한다. ?는 모르는 칸, -는 빈 칸이다."""
    blanks = [Blank(3, 3, {'?': None, '-': ''}.get(mark, mark)) for mark in marks]
    assert grade_blanks(blanks)[:3] == (state, '' if state == 'BLANK' else ', '.join('3' * len(marks)), reason)


def test_fill_blanks(monkeypatch, config):
    """답을 못 정한 계산 문제에 네모 칸이 있으면 칸에 쓴 값으로 채점하고, 칸이 없으면 그대로 두는지 확인한다."""
    reading = Reading('x-2=3x+4, x-a=4', None, UNREAD, [('x-2=3x+4, x-a=4', None)] * 2)
    monkeypatch.setattr(grade_module, 'read_blanks', lambda *_: [Blank(-3, -3, 'O'), Blank(-3, None, None), Blank(-7, 7, 'X')])
    filled = fill_answer(reading, [], read, config)
    assert (filled.answer, filled.reason) == ('-3, ?, 7', '') and grade(filled)[:2] == ('INCORRECT', '-3, -3, -7')
    monkeypatch.setattr(grade_module, 'read_blanks', lambda *_: [Blank(-3, '', '')] * 2)
    assert fill_answer(reading, [], read, config).answer == '' and grade(fill_answer(reading, [], read, config)).state == 'BLANK'
    monkeypatch.setattr(grade_module, 'read_blanks', lambda *_: [])
    assert fill_answer(reading, [], read, config) == reading


def test_fill_only_long(config):
    """식을 주고 묻는 문제나 글을 믿을 수 없는 문제는 사진을 더 보지 않는지 확인한다."""
    for reading in (Reading('2x-11=4x+1', None, UNREAD), Reading(CHOICES, None, '지수가 흐림'), Reading(STORY, None, '사진마다 다르게 읽힘')):
        assert fill_answer(reading, [], None, config) == reading


def test_long_on_page(monkeypatch, config):
    """한 쪽에 섞인 계산 문제, 객관식, 문장 문제를 함께 채점하고, 사진에서 답을 찾을 수 없으면 다시 확인인지 확인한다."""
    monkeypatch.setattr(grade_module, 'find_choice', lambda *_: (3, [3] * 5))
    monkeypatch.setattr(grade_module, 'read_final', lambda *_: ['6'] * 3)
    page = {5: shots('05 2x-11=4x+1\nx=-6', ''), 6: shots(f'06 {CHOICES}', ''), 7: shots(f'07 {STORY}\n6', '')}
    states = {number: result.state for number, (_, result) in grade_page(page, read, config, lambda _: '', Teller(('염소', 4))).items()}
    assert states == {5: 'CORRECT', 6: 'CORRECT', 7: 'INCORRECT'}
    assert {number: result.reason for number, (_, result) in grade_page(page, read, config).items()} == {5: '', 6: UNREAD, 7: UNREAD}


def test_grade_page(config):
    """한 쪽을 읽어 안내문이 걸린 ○×문제와 값을 구하는 문제를 함께 채점하는지 확인한다."""
    page = {1: shots('01 x+5=3-8x (O)', LINEAR), 2: shots('02 -3(4-x)=3x-12 (O)', '01 x+5=3-8x'), 5: shots('05 2x-11=4x+1\nx=-6', ''), 6: shots('06 8-3x=6x-10', '')}
    assert {number: result.state for number, (_, result) in grade_page(page, read, config).items()} == {
        1: 'CORRECT', 2: 'INCORRECT', 5: 'CORRECT', 6: 'BLANK'}


def test_kinds_on_page(config):
    """풀이를 만들 때 쓸 수 있게 안내문이 묻는 것을 남기고, 수를 계산하는 식에는 안내문을 읽느라 시간을 쓰지 않는지 확인한다."""
    page = {1: shots('01 x+5=3-8x (O)', LINEAR), 2: shots('02 x+5=3-8x (x', ''), 5: shots('05 -6/7', '[05~07] 다음 수의 역수를 구하시오.'),
            8: shots('08 x+5=3-8x (O)', '[08~09] 다음 물음에 답하시오.'), 10: shots('10 5-7+3', LINEAR)}
    kinds = {number: result.kind for number, (_, result) in grade_page(page, read, config).items()}
    assert kinds == {1: 'linear', 2: 'linear', 5: 'inverse', 8: 'unknown', 10: ''}
    assert not needs_notice(Reading('5-7+3', '', '')) and not needs_notice(Reading('x+5=3-8x', '1', ''))
    assert not needs_notice(Reading('x-2=3x+4, x-a=4', None, UNREAD))
    assert not needs_notice(Reading('x=1일 때,\n상수 a의 값을 구하시오.', '', '')) and needs_notice(Reading('x+5=3-8x', None, UNREAD))


def test_hints_on_page(config):
    """풀다 만 문제를 구분하고, 안 푼 ○×문제에는 안내문에 맞는 힌트를 고르는지 확인한다."""
    page = {1: shots('01 x+5=3-8x ( )', LINEAR), 5: shots('05 2x-11=4x+1', '[05~08] 다음 일차방정식을 푸시오.'), 7: shots('07 5(x+4)=2x-1\n5x+20=2x-1', ''),
            8: shots('08 5(x+4)=2x-1\n5x+4=2x-1', ''), 9: shots('09 2x-11=4x+1\nx=-6', '')}
    done = {number: result for number, (_, result) in grade_page(page, read, config).items()}
    assert {number: (result.state, result.reason) for number, result in done.items()} == {
        1: ('BLANK', ''), 5: ('BLANK', ''), 7: ('UNCERTAIN', UNFINISHED), 8: ('UNCERTAIN', UNREAD), 9: ('CORRECT', '')}
    assert '일차방정식이에요' in done[1].hint.text and done[5].hint.text.startswith('이항') and '괄호를 푼 것까지' in done[7].hint.text
    assert done[8].hint.text.startswith('분배법칙') and not done[9].hint.text
