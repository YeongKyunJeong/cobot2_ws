"""문자가 있는 식(간단히 하기, 식의 값, □에 들어갈 식, 기호 생략)의 풀이를 확인한다. 문제는 교재와 같은 종류로 숫자를 바꿔 만들었다."""
import random
import re
from fractions import Fraction

import pytest

from assistant_ai.equation import OMIT, OTHER, SIMPLIFY, parse, put
from assistant_ai.hint import make_hint
from assistant_ai.reading import to_speech
from assistant_ai.solution import MOST_LINES, MOST_STEPS, make_solution
from assistant_ai.vote import Reading, tidy

PROBLEMS = [
    # 일차식의 계산
    ('3(-5x+7)-8(2x-6)', SIMPLIFY, '-31x+69'), ('4x+7-3x', SIMPLIFY, 'x+7'), ('(15x-20)÷(-5)', SIMPLIFY, '-3x+4'), ('(3x-1)/4-(x+5)/3', SIMPLIFY, '(5/12)x-23/12'),
    ('(1/5)x+2y-((4/5)x-3y)', SIMPLIFY, '-(3/5)x+5y'), ('□+(5x-2)=2x+6', '', '-3x+8'), ('□-(4a-7)=-3a+2', '', 'a-5'),
    # 식의 값
    ('3x-8', 'x=-2', '-14'), ('3/x^2', 'x=1/2', '12'), ('-7/(4x)', 'x=1/2', '-7/2'), ('4/x-6/y', 'x=-1/2,y=3', '-10'), ('(x-y)/(x+y)', 'x=-3,y=1', '2'),
    # 곱셈, 나눗셈 기호의 생략
    ('a×b×(-5)', OMIT, '-5ab'), ('0.1×b×b', OMIT, '0.1b^2'), ('(x-y)÷7', OMIT, '(x-y)/7')]


@pytest.mark.parametrize('text,kind,answer', PROBLEMS)
def test_answers(text, kind, answer):
    """정답이 맞고, 소리 내어 읽을 수 있는 5문장과 보드에 쓸 수 있는 3줄 안이며, 힌트도 있는지 확인한다."""
    made = make_solution(text, kind)
    assert made.answer == answer
    assert 1 <= len(made.steps) <= MOST_STEPS and 1 <= len(made.lines) <= MOST_LINES
    assert not re.search(r'[\d×÷=+^/{}\\]', ''.join(map(to_speech, made.steps)))
    hint = make_hint(Reading(text, '', ''), 'BLANK', kind)
    assert hint.text and hint.concepts


@pytest.mark.parametrize('text,kind,answer', PROBLEMS)
def test_fits_board(text, kind, answer):
    """판서 줄을 로봇의 글자로 쓸 수 있는지 로봇 쪽 코드로 확인한다."""
    assert pytest.importorskip('assistant_robot.math_font').write_math(make_solution(text, kind).lines)


def test_board_fraction():
    """식을 수로 나눈 것도 보드에는 세로 분수로 쓰는지 확인한다."""
    assert make_solution('(2x-1)/3-(x+2)/2', SIMPLIFY).lines == [r'\frac{2(2x-1)-3(x+2)}{6}', r'=\frac{4x-2-3x-6}{6}', r'=\frac{1}{6}x-\frac{4}{3}']


@pytest.mark.parametrize('text,kind', [
    ('3x+5-2x', ''), ('3x+5', ''), ('3x+5', OTHER), ('2(x+3)', OTHER), ('3x+5', 'y=2'), ('3/x', 'x=0'), ('-3□5', ''), ('2×□=6x', ''), ('□+(7x-1)=', ''), ('(3x+2)-□=', ''), ('a+b', OMIT), ('y=2x', ''), ('x≥3', '')])
def test_unknown(text, kind):
    """무엇을 묻는지 모르거나 다루지 않는 식은 풀지 않는지 확인한다."""
    assert make_solution(text, kind) is None


def test_random_expressions():
    """무작위 식 300개를 간단히 한 답이, x에 아무 수나 넣어도 원래 식과 같은지 확인한다."""
    pick = random.Random(2).randint
    for _ in range(300):
        a, b, c, d, m, n = (pick(1, 9) * (-1) ** pick(0, 1) for _ in range(6))
        text = [f'{a}x{b:+}{c:+}x{d:+}', f'{abs(m)}({a}x{b:+}){n:+}({c}x{d:+})', f'({a}x{b:+})/{abs(m) + 1}-({c}x{d:+})/{abs(n) + 1}'][pick(0, 2)]
        made, value = make_solution(text, SIMPLIFY), Fraction(pick(-20, 20), pick(1, 7))
        first, second = (put(parse(one), 'x', value) for one in (text, made.answer))
        assert first == second, text


@pytest.mark.parametrize('read,text', [
    (r'\frac{x-y}{x+y}', '(x-y)/(x+y)'), (r'\frac{5}{6x}', '5/(6x)'), (r'\square+3x=5', '□+3x=5')])
def test_tidy(read, text):
    """식이 든 분수와 네모를 뜻이 달라지지 않게 정리하는지 확인한다."""
    assert re.sub(r'\s', '', tidy(read, 99)) == text
