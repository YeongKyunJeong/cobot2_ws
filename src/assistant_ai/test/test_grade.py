"""안내문을 읽는 일과 채점을 확인한다. 읽는 함수는 정해 둔 글을 돌려주는 가짜다."""
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest
import yaml

from assistant_ai import grade as grade_module
from assistant_ai.agree import WEIGHTS
from assistant_ai.blank import Blank
from assistant_ai.fill import EMPTY, Entry, Fill
from assistant_ai.grade import (BLURRED, CANNOT, DIFFERENT, FAILED, SPLIT, UNFINISHED, UNKNOWN, can_fill, fill_answer, grade, grade_blanks, grade_page, is_open, is_stuck, needs_notice, read_again,
                                read_problem, settle_open)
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

    def tell(self, *jobs):
        """agree가 정답을 여러 방법으로 다시 확인할 때의 답이다. solve와 같은 답을 내고, 없으면 풀 수 없다고 한다."""
        values = [{'name': name, 'value': str(value)} for name, value in self.rights]
        code = {'plan': '', 'can': len(values) == 1, 'code': f'answer = Fraction("{values[0]["value"]}")' if values else ''}
        return [code if prompt in WEIGHTS else {'work': '', 'can': bool(values), 'choice': 0, 'answers': values} for prompt, _ in jobs]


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
    (r'[11~13] $x=-3$, $y=\frac{1}{2}$일 때, 다음 식의 값을 구하시오.', 11, (13, 'x=-3,y=1/2')), ('[11~13] 다음 식의 값을 구하시오.', 11, (13, '')),
    ('* 다음을 계산하시오.', 11, (0, 'simplify')), ('대음을 계산하시오.\n1', 11, (0, 'simplify')), ('다음 수의 절댓값을 구하시오.', 11, (0, 'other')), ('다음 물음에 답하시오', 1, (0, '')),
    ('05 다음 식의 값을 구하시오.', 6, None), ('다음 중 옳은 것을 고르시오.\n① 3 ② 5', 6, None), ('다음을 구하시오.\n풀이를 쓰세요', 6, None)])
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


def test_notice_without_numbers(config):
    """번호가 없는 안내문은 다음 안내문이 나올 때까지 걸리고, '다음 물음에 답하시오'는 아무것도 묻지 않는 것으로 보는지 확인한다."""
    words = {1: '* 다음을 계산하시오.', 12: '[12~13] 다음 수의 역수를 구하시오.', 15: '다음 물음에 답하시오.'}
    page = {number: shots('', words.get(number, '')) for number in range(1, 18)}
    kinds = find_kinds(page, range(1, 18), config)
    assert kinds == {**dict.fromkeys(range(1, 12), 'simplify'), 12: 'inverse', 13: 'inverse'}
    assert find_notices(page, [3], read, config)[3].words == '다음을 계산하시오'


def test_misread_notice(config):
    """안내문의 낱말이 잘못 읽혀도 묻는 것을 알고, 화면에는 고친 글이 나오는지 확인한다. 123쪽에서 찾았다."""
    notice = find_notices({1: shots('', '[01~02] 동식의 성질을 이용하여 다음 방정식을 주시오.')}, [2], read, config)[2]
    assert notice.kind == '' and notice.words == '등식의 성질을 이용하여 다음 방정식을 푸시오'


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
    monkeypatch.setattr(grade_module, 'read_final', lambda *_: [(answer, answer) for answer in answers])
    filled = fill_answer(Reading(STORY, None, UNREAD, [(STORY, whole)] * 3), [], read, config)
    assert filled.answer == answer and filled.reason == ('' if answer is not None else UNREAD)


@pytest.mark.parametrize('marks,state,reason', [
    ('OOO', 'CORRECT', ''), ('OXO', 'INCORRECT', ''), ('X?-', 'INCORRECT', ''), ('---', 'BLANK', ''), ('OO-', 'UNCERTAIN', UNFINISHED), ('OO?', 'UNCERTAIN', SPLIT)])
def test_grade_blanks(marks, state, reason):
    """칸이 모두 맞아야 맞음이고, 하나라도 뚜렷이 틀리면 틀림, 모두 비었으면 안 풂인지 확인한다. ?는 모르는 칸, -는 빈 칸이다."""
    blanks = [Blank(3, 3, {'?': None, '-': ''}.get(mark, mark)) for mark in marks]
    assert grade_blanks(blanks)[:3] == (state, '' if state == 'BLANK' else ', '.join('3' * len(marks)), reason)


def entries(*values):
    """칸마다 두 가지로 똑같이 읽힌 것이다. 빈 글이면 빈 칸, ?면 못 읽은 칸이다."""
    return tuple(EMPTY if value == '' else Entry(None, None, frozenset()) if value == '?' else Entry(value, value, frozenset({value})) for value in values)


FOLLOW = '3x-5=x+7을 푸시오.\n3x-x=7+□, 2x=□ ∴ x=□'  # 시험용으로 지은 문제다. 칸에는 5, 12, 6이 들어간다


@pytest.mark.parametrize('values,final,rights,state,reason', [
    (['5', '12', '6'], None, ['5', '12', '6'], 'CORRECT', ''), (['5', '12', '7'], None, ['5', '12', '6'], 'INCORRECT', ''), (['5', '?', '6'], None, ['5', '12', '6'], 'UNCERTAIN', SPLIT),
    (['5', '', ''], None, ['5', '12', '6'], 'UNCERTAIN', UNFINISHED), (['', '', ''], None, [], 'BLANK', ''), (['5', '12', '6'], None, [], 'UNCERTAIN', CANNOT),
    (['', '', ''], '6', [], 'CORRECT', ''), (['', '', ''], '7', [], 'INCORRECT', ''), (['5', '?', '6'], '6', ['5', '12', '6'], 'CORRECT', ''),  # 밑줄에 쓴 답으로 정한다
    (['5', '12', '6'], '6', ['5', '12', '6'], 'CORRECT', ''), (['5', '12', '6'], '7', ['5', '12', '6'], 'UNCERTAIN', DIFFERENT), (['5', '12', '7'], '6', ['5', '12', '6'], 'INCORRECT', '')])
def test_grade_fill(monkeypatch, values, final, rights, state, reason):
    """풀이의 칸을 채우는 문제를 칸마다 채점하고, 답을 적는 밑줄에도 썼으면 함께 보는지 확인한다."""
    asked = []
    monkeypatch.setattr(grade_module, 'find_values', lambda text, tell: asked.append(text) or rights)
    monkeypatch.setattr(grade_module, 'solve_open', lambda text, kind, words, tell: ([('', 'x=6')], []) if not words else (None, CANNOT))  # 칸을 채우라는 안내문은 밑줄의 답과 상관이 없다
    problem = '3x-5=x+7을 푸시오.'
    line = final and Reading(problem, final, '', [(problem, final)] * 3, finals=((problem, final),) * 3)  # fill.read_answer가 만드는 모양이다
    result = grade(Reading(problem, '', '', [], fills=Fill(FOLLOW, entries(*values), line)), words='빈칸 □에 알맞은 수를 쓰시오.')
    assert (result.state, result.reason) == (state, reason)
    assert asked == ([f'{FOLLOW}\n(빈칸 빈칸에 알맞은 수를 쓰시오.)'] if any(values) else [])


def test_can_fill():
    """객관식과 ○×문제, 소문항이 있는 문제에서는 칸을 찾지 않는지 확인한다."""
    assert can_fill(Reading('2x=6', None, UNREAD, [('2x=6', None)])) and not can_fill(Reading('2x=6', 'O', '', [('2x=6', 'O')]))
    assert not can_fill(Reading(CHOICES, None, UNREAD, [(CHOICES, None)])) and not can_fill(Reading('', None, UNREAD, [('물음에 답하시오.\n(1) 식을 세우시오.', None)]))
    fills = Fill(FOLLOW, entries('5', '12', '6'))
    assert not is_open(Reading('2x+3x', None, '', [('2x+3x', None)], fills=fills), 'simplify')
    assert needs_notice(Reading('x-2=3x+4, x-a=4', None, '', fills=fills)) and not needs_notice(Reading('해를 구하시오.', None, '', fills=fills))


@pytest.mark.parametrize('text,has,filled,blanks,expected,called', [
    (STORY, True, True, [], 'fill', ['has', 'fill']), (STORY, False, True, [], 'old', ['has', 'blanks']), (STORY, True, False, [], 'old', ['has', 'fill', 'blanks']),
    ('x-2=3x+4, x-a=4', True, True, [], 'fill', ['has', 'blanks', 'fill']), ('x-2=3x+4, x-a=4', True, True, [Blank(-3, -3, 'O')], 'blank', ['has', 'blanks']),
    (CHOICES, True, True, [], 'old', ['blanks'])])
def test_read_problem(monkeypatch, config, text, has, filled, blanks, expected, called):
    """칸이 보이는 문제만 칸을 채우는 문제로 읽고, 짧은 식은 계산으로 채점하는 방법을 먼저 쓰고, 읽지 못하면 하던 대로 읽는지 확인한다."""
    calls, fills = [], Fill(FOLLOW, entries('5', '12', '6'))
    monkeypatch.setattr(grade_module, 'read_shots', lambda *_: Reading(text, None, UNREAD, [(text, None)]))
    monkeypatch.setattr(grade_module, 'has_fills', lambda *_: calls.append('has') or has)
    monkeypatch.setattr(grade_module, 'read_fill', lambda *_: calls.append('fill') or (Reading('문제', '', '', fills=fills) if filled else None))
    monkeypatch.setattr(grade_module, 'fill_answer', lambda reading, *_: calls.append('blanks') or reading._replace(blanks=tuple(blanks)))
    monkeypatch.setattr(grade_module, 'read_open', lambda reading, *_: reading)
    reading = read_problem([], 1, read, config, read)
    assert ('fill' if reading.fills else 'blank' if reading.blanks else 'old') == expected and calls == called


def test_guard(monkeypatch, config):
    """문제 하나에서 코드의 오류가 나도 나머지는 채점하고, 채점 취소처럼 다른 예외는 그대로 내는지 확인한다."""
    def broken(shots, number, *_):
        """2번에서만 오류가 난다."""
        if number == 2:
            raise kind('칸의 수가 다르다')
        return Reading('x+1=3', '2', '', [('x+1=3', '2')] * 3)
    monkeypatch.setattr(grade_module, 'read_problem', broken)
    monkeypatch.setattr(grade_module, 'find_notices', lambda *_: {})
    kind = IndexError
    graded = grade_page({1: [], 2: [], 3: []}, None, config)
    assert [graded[number][1].state for number in (1, 2, 3)] == ['CORRECT', 'UNCERTAIN', 'CORRECT'] and graded[2][1].reason == FAILED
    kind = RuntimeError
    with pytest.raises(RuntimeError):
        grade_page({1: [], 2: []}, None, config)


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


def test_fill_unsure(monkeypatch, config):
    """식을 주고 묻는 문제는 사진을 더 보지 않고, 글을 믿을 수 없는 객관식과 문장 문제는 아무것도 쓰지 않았을 때만 안 푼 것으로 정하는지 확인한다."""
    assert fill_answer(Reading('2x-11=4x+1', None, UNREAD), [], None, config).answer is None
    for text in (CHOICES, STORY):
        for number, final, expected in ((0, '', ('', '')), (3, '4', (None, SPLIT))):
            monkeypatch.setattr(grade_module, 'find_choice', lambda *_, number=number: (number, []))
            monkeypatch.setattr(grade_module, 'read_final', lambda *_, final=final: [(final, final)] * 4)
            done = fill_answer(Reading(text, None, SPLIT), [], None, config)
            assert (done.answer, done.reason) == expected


@pytest.mark.parametrize('first,clear,text,answer,reason', [
    (['2x=5', '2x=8', '2x=9'], ['2x=8'] * 3, '2x=8', '', ''), (['2x=5', '2x=8', '2x=9'], ['2x=8\nx=4'] * 3, '2x=8', '4', ''), (['2x=5\nx=1', '2x=8', '2x=9'], ['2x=8'] * 3, '2x=8', None, UNREAD),
    (['2x=5', '2x=7', '2x=9'], ['2x=6', '2x=8', '2x=3'], '2x=5', '', SPLIT), (['2x=5', '2x=7'], ['2x^2=8', '2x^2=8', '2x^3=8'], '2x^2=8', '', BLURRED)])
def test_read_again(monkeypatch, config, first, clear, text, answer, reason):
    """겹친 사진으로 다시 읽어 정하고, 처음에 무언가 쓰여 있었으면 비어 있다고 하지 않으며, 겹친 사진끼리도 다르면 처음 읽은 것을 쓰는지 확인한다."""
    made = [shots(f'02 {words}', '', 1)[0] for words in clear]
    monkeypatch.setattr(grade_module, 'clear_shots', lambda *_: made)
    pairs = [(words.split('\n')[0], ''.join(words.split('\nx=')[1:])) for words in first]
    done = read_again(Reading(first[0], '', SPLIT, pairs), [], 2, read, config, None)
    assert (done.text, done.answer, done.reason) == (text, answer, reason) and len(done.pairs) == len(first) + len(clear)


def test_long_on_page(monkeypatch, config):
    """한 쪽에 섞인 계산 문제, 객관식, 문장 문제를 함께 채점하고, 사진에서 답을 찾을 수 없으면 다시 확인인지 확인한다."""
    monkeypatch.setattr(grade_module, 'find_choice', lambda *_: (3, [3] * 5))
    monkeypatch.setattr(grade_module, 'read_final', lambda *_: [('6', '6')] * 3)
    page = {5: shots('05 2x-11=4x+1\nx=-6', ''), 6: shots(f'06 {CHOICES}', ''), 7: shots(f'07 {STORY}\n6', '')}
    states = {number: result.state for number, (_, result) in grade_page(page, read, config, lambda _: '', Teller(('염소', 4))).items()}
    assert states == {5: 'CORRECT', 6: 'CORRECT', 7: 'INCORRECT'}
    assert {number: result.reason for number, (_, result) in grade_page(page, read, config).items()} == {5: '', 6: UNREAD, 7: UNREAD}


@pytest.mark.parametrize('texts,kind,expected', [
    (['3+4', '3+4'], '', True), (['3+4=7', '3+4=7'], '', True), (['2x+3x', '2x+3x'], '', True), (['2x+3x=5x'] * 2, 'simplify', True), (['2x+3=7'] * 2, '', False),
    (['2x+3=7'] * 2, 'other', True), (['두 수의 합을 구하시오.'] * 2, '', False), (['3+□=5'] * 2, '', False)])
def test_is_open(texts, kind, expected):
    """수나 식만 인쇄되고 답의 꼴이 정해져 있지 않은 문제만 식과 글씨를 따로 읽게 하는지 확인한다."""
    assert is_open(Reading(texts[0], None, UNREAD, [(text, None) for text in texts]), kind) == expected
    assert not is_open(Reading(texts[0], 'O', '', [(text, 'O') for text in texts]), kind)


def test_is_stuck():
    """통째로 읽어 답이나 식을 정하지 못한 문제만 다시 읽게 하고, 따로 읽는 방법이 있는 객관식은 빼는지 확인한다."""
    assert is_stuck(Reading('2x+3=7', None, UNREAD)) and is_stuck(Reading('2x+3=7', '2', SPLIT)) and not is_stuck(Reading('2x+3=7', '2', ''))
    assert not is_stuck(Reading(CHOICES, None, UNREAD)) and not is_stuck(Reading(STORY, None, SPLIT))


@pytest.mark.parametrize('finals,whole,kind,text,answer,reason', [
    ([('3+4', '7')] * 3, '', '', '3+4', None, ''), ([('3+4=7', '')] * 3, None, '', '3+4', None, ''), ([('3+4', '')] * 3, '', '', '3+4', '', ''),
    ([('3+4', ''), ('3+4=7', ''), ('3+4', '')], '', '', '3+4', '', ''), ([('3+4', '')] * 3, None, '', '3+4', None, ''), ([('2x+3=7', '2')] * 3, None, '', '2x+3=7', None, ''),
    ([('2x+3x=5x', '')] * 3, None, 'simplify', '2x+3x', None, ''), ([('3+4', '7'), ('5', '7')], '', '', '3+4', None, SPLIT), ([('3^2+4', '7'), ('3+4', '7'), ('3+4', '7')], '', '', '3^2+4', None, BLURRED)])
def test_settle_open(finals, whole, kind, text, answer, reason):
    """식에 붙여 쓴 답을 떼고, 통째로 읽었을 때도 비었을 때만 안 푼 것으로 보며, 식이나 지수가 갈리면 이유를 남기는지 확인한다."""
    done = settle_open(Reading('3+4', whole, UNREAD, finals=tuple(finals)), kind)
    assert (done.text, done.answer, done.reason) == (text, answer, reason)


@pytest.mark.parametrize('parts,finals,whole,answer', [
    ('\n(1) 순서를 쓰시오.\n(2) 식을 계산하시오.', ('', '1/0 1/0', '', '', ''), None, ''), ('', ('', '1/0 1/0', '', '', ''), '', ''), ('', ('', '', '', '', ''), None, None),
    ('', ('', '7', '', '7', ''), '', None), ('', ('', '', ''), '7', None), ('', ('',), '', None), ('', ('7', '7', ''), '', None)])
def test_settle_sentence(parts, finals, whole, answer):
    """문장으로 된 문제는 답 자리가 거의 모두 비었을 때만 안 푼 것으로 보고, 두 장에서 글이 읽혔거나 통째로 읽었을 때 무언가 있었으면 그대로 두는지 확인한다."""
    text = f'다음 식에 대하여 답하시오.\n3+4{parts}'
    done = settle_open(Reading(text, None, UNREAD, [(text, whole)], finals=tuple((text, final) for final in finals)), '')
    assert (done.answer, done.reason) == (answer, '')


@pytest.mark.parametrize('text,written,kind,words,rights,state,reason', [
    ('3+4', '7', '', '', (), 'CORRECT', ''), ('3+4', '8', '', '', (), 'INCORRECT', ''), ('3+4', '', '', '', (), 'BLANK', ''), ('(-3)-5', '-3-5', '', '', (), 'UNCERTAIN', UNFINISHED),
    ('(-3)+4', '13', '', '', (), 'UNCERTAIN', BLURRED), ('2x+3x', '5x', 'simplify', '', (), 'CORRECT', ''), ('84', '2^2×3×7', 'factor', '', (), 'CORRECT', ''),
    ('-3', '3', 'other', '다음 수의 절댓값을 구하시오', [('', 3)], 'CORRECT', ''), ('-3', '-3', 'other', '다음 수의 절댓값을 구하시오', [('', 3)], 'INCORRECT', ''),
    ('-3', '3', '', '', [('', 3)], 'UNCERTAIN', UNKNOWN), ('-3', '3', 'other', '다음 수의 절댓값을 구하시오', (), 'UNCERTAIN', CANNOT)])
def test_grade_open(text, written, kind, words, rights, state, reason):
    """계산식은 직접 계산하고, 처음 보는 물음은 안내문을 붙여 GPT로 푼 답과 견주는지 확인한다. 지수를 놓친 값(9+4)이 쓰여 있으면 틀렸다고 하지 않는다."""
    reading = Reading(text, '' if written == '' else None, '', finals=((text, written),) * 3)
    result = grade(reading, kind, Teller(*rights), words)
    assert (result.state, result.reason) == (state, reason)


@pytest.mark.parametrize('written,rights,state,reason', [('2', [('', 2)], 'CORRECT', ''), ('3', [('', 2)], 'INCORRECT', ''), ('2', (), 'UNCERTAIN', CANNOT)])
def test_unseen_question(written, rights, state, reason):
    """계산기가 모르는 물음이면 다시 확인으로 넘기지 않고 GPT로 푼 답과 견주는지 확인한다."""
    text = '반비례 관계 y=10/x의 그래프가 점 (5, b)를 지날 때, b의 값을 구하시오.'
    assert grade(Reading(text, written, '', [(text, written)] * 3), '', Teller(*rights))[::2][:2] == (state, reason)


def test_mistake_formula():
    """'잘못하여 더했더니'로 묻는 식은 GPT의 답이 틀려도 직접 계산한 답으로 채점하는지 확인한다. GPT는 어떤 식 자체를 답하는 일이 많다(2026-12-31)."""
    text = '어떤 식에서 3x-4를 빼어야 할 것을 잘못하여 더하였더니 8x+1이 되었다. 바르게 계산한 식을 구하시오.'
    result = grade(Reading(text, None, '', [(text, None)] * 3, finals=((text, '2x+9'),) * 3), '', Teller(('', 5)))
    assert (result.state, result.answer) == ('CORRECT', '2x+9')


class Words(Teller):
    """수가 아닌 답을 내는 가짜 GPT다."""

    def solve(self, text):
        """수로 된 답이 없어 풀지 못한다."""

    def tell(self, *jobs):
        """모든 지시문에 같은 관계식을 답한다. 코드로는 답하지 않는다."""
        return [{'plan': '', 'can': False, 'code': ''} if prompt in WEIGHTS else {'work': '', 'can': True, 'choice': 0, 'answers': [{'name': '', 'value': 'y=5x'}]} for prompt, _ in jobs]


@pytest.mark.parametrize('written,state', [('y=5x', 'CORRECT'), ('y=6x', 'INCORRECT')])
def test_story_formula(written, state):
    """식으로 답하는 문장 문제는 수만 뽑아 견주지 않고('y=5x'의 5) 쓴 글 그대로 견주는지 확인한다."""
    text = '빈 물통에 1분마다 5L씩 물을 넣는다. x분 뒤의 물의 양을 yL라 할 때, x와 y 사이의 관계식을 구하시오.'
    result = grade(Reading(text, written[2], '', [(text, written[2])] * 3, finals=((text, written),) * 3), '', Words())
    assert (result.state, result.written if state == 'INCORRECT' else 'y=5x') == (state, written if state == 'INCORRECT' else 'y=5x')


def test_open_on_page(monkeypatch, config):
    """별표 안내문이 걸린 계산 문제를 식과 글씨로 나누어 읽어 채점하고, 학생의 답을 결과에 남기는지 확인한다."""
    written = {11: '7', 12: '-1', 13: ''}
    monkeypatch.setattr(grade_module, 'read_halves', lambda _, number, *__: [(f'3+{number - 7}', written[number])] * 3)
    page = {number: shots(f'{number} 3+{number - 7}', '* 다음을 계산하시오.' if number == 11 else '') for number in written}
    graded = grade_page(page, read, config, lambda _: '', Teller())
    assert {number: (reading.answer, result.state, result.answer) for number, (reading, result) in graded.items()} == {
        11: ('7', 'CORRECT', '7'), 12: ('-1', 'INCORRECT', '8'), 13: ('', 'BLANK', '')}
    assert graded[11][1].words == '다음을 계산하시오'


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
