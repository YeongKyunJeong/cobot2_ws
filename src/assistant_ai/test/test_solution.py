"""풀이가 맞는 답을 내고, 5문장·3줄을 넘지 않고, 소리 내어 읽고 보드에 쓸 수 있는지 확인한다. 문제는 교재와 같은 종류로 숫자를 바꿔 만들었다."""
import random
import re
from fractions import Fraction

import pytest

from assistant_ai.equation import ASKS, INVERSE, add_ask, gap, put, split_ask
from assistant_ai.reading import to_speech
from assistant_ai.solution import MOST_LINES, MOST_STEPS, make_solution

ASK = '일차방정식 {}의 해가 x={}일 때,\n상수 {}의 값을 구하시오.'
PROBLEMS = [
    # 계산
    ('(-5/14)÷(-10/7)', '', '1/4'), ('(-12)×(-1/2)^3÷(9/5)', '', '5/6'), ('5×(-1)^2-4^2÷(1/3)+1', '', '-42'), ('4-((-7)+(-18))÷5', '', '9'),
    ('10+((-3)^3-(-9)÷3/2)×(-1/3)', '', '17'), ('((-7/3)-(-2)^3÷(3×(-1)+1))÷1/3', '', '-19'), ('(12-(7/5-(-1/2)^3×8/5))÷(-2)', '', '-26/5'),
    ('7보다 -4만큼 큰 수를 구하시오.', '', '3'), ('-8보다 -5/2만큼 작은 수', '', '-11/2'), ('0보다 -6만큼 작은 수', '', '6'), ('1/2보다 0.7만큼 큰 수', '', '6/5'),
    ('(+4.2)÷(-3)', '', '-7/5'), ('5-(-4)×((-1/2)^3+(-9/8)÷3/2)', '', '3/2'), ('5', INVERSE, '1/5'), ('-4/9', INVERSE, '-9/4'), ('3.5', INVERSE, '2/7'),
    # ○×, 항등식의 상수, 간단한 방정식
    ('2x+7=3 [-2]', 'solution', 'O'), ('6x-5=-2 [1/3]', 'solution', 'X'), ('3x+8x=10x', 'identity', 'X'), ('(1/3)(12x-9)=4x-3', 'identity', 'O'),
    ('a=b이면 a+4=b+4이다.', 'true', 'O'), ('x=-y이면 x-5=y-5이다.', 'true', 'X'), ('a/3=b/7이면 3a=7b이다.', 'true', 'X'), ('6x=6y이면 x=y이다.', 'true', 'O'),
    ('ax-7=5x-b', '', 'a=5, b=7'), ('3x+a=bx-8', '', 'a=-8, b=3'), ('x/8=1/4', '', 'x=2'), ('(x-7)/2=-4', '', 'x=-1'),
    # 일차방정식
    ('x+7=2-6x', 'linear', 'O'), ('-4(3-x)=4x-12', 'linear', 'X'), ('3x^2-x=2-5x', 'linear', 'X'), ('2x+9', 'linear', 'X'),
    ('3x-10=5x+4', '', 'x=-7'), ('6(x+1)=4-2(5-4x)', '', 'x=6'), ('0.07x-0.3=0.2x+1', '', 'x=-10'), ('(x+1)/4=(2x+3)/3', '', 'x=-9/5'),
    ('0.2x-3/5=(1/2)x+0.9', '', 'x=-5'), ('비례식 (4x-1):5=(2x+3):3을 만족시키는\nx의 값을 구하시오.', '', 'x=9'),
    (ASK.format('2(x-a)+8=a(x+4)', -2, 'a'), '', 'a=1'), ('3x+4=x-6, ax-7=3', '', 'a=-2'), ('x-5=4x+7, x-a=3', '', 'a=-7')]


@pytest.mark.parametrize('text,kind,answer', PROBLEMS)
def test_answers(text, kind, answer):
    """정답이 맞고, 음성으로 읽을 수 있는 5문장 안의 해설과 3줄 안의 판서인지 확인한다."""
    made = make_solution(text, kind)
    assert made.answer == answer
    assert 1 <= len(made.steps) <= MOST_STEPS and len(made.lines) <= MOST_LINES
    assert all(step.endswith('니다.') for step in made.steps) and ('답은' in made.steps[-1]) != ('=' in answer) and answer in made.steps[-1].replace('동그라미', 'O').replace('엑스', 'X')
    assert not re.search(r'[\d×÷=+^/{}\\]', ''.join(map(to_speech, made.steps)))


@pytest.mark.parametrize('text,kind,answer', PROBLEMS)
def test_fits_board(text, kind, answer):
    """판서 줄이 로봇의 글자와 보드 크기로 쓸 수 있는 것인지 로봇 쪽 코드로 확인한다."""
    write_math = pytest.importorskip('assistant_robot.math_font').write_math
    lines = make_solution(text, kind).lines
    assert not lines or write_math(lines)


def test_no_example():
    """보기로 들 작은 수가 없는 ○×문제는 멈추지 않고 풀이를 비우는지 확인한다."""
    assert make_solution('a/11=b/13이면 11a=13b이다.', 'true') is None


def test_board_lines():
    """이항한 식, 정리한 식, 답을 차례로 쓰고, 말로만 설명하는 문제는 쓰지 않는지 확인한다."""
    assert make_solution('2x-11=4x+1').lines == ['2x-4x=1+11', '-2x=12', 'x=-6']
    assert make_solution('0.3x-4/5=(1/2)x+0.6').lines == ['3x-8=5x+6', '-2x=14', 'x=-7']
    assert make_solution('3x+5', 'linear').lines == []


def test_zero():
    """0이 든 곱에서는 답의 부호를 말하지 않는지 확인한다."""
    assert make_solution('0×(-3/5)').steps == ['어떤 수에 0을 곱해도 0이므로 답은 0입니다.']


def test_decimal_answer():
    """소수로 물은 계산은 분수 답 뒤에 소수로도 말하는지 확인한다."""
    assert make_solution('(+3.6)÷(-3)').steps[-1].endswith('답은 -6/5, 소수로는 -1.2입니다.')


@pytest.mark.parametrize('text,kind', [
    ('', ''), ('5', ''), ('4÷(1-1)', ''), ('((1+2)×3', ''), ('x^2=4', ''), ('3x+5=5+3x', ''), ('3x+5', ''), ('ax-9=bx-c', ''), ('ax-9=ax-b', ''), ('0', INVERSE),
    ('2x=1', INVERSE), ('x+5=3-8x', 'unknown'), ('3x+5=2', 'solution'), ('한 자루에 700원인 볼펜 3자루의 가격은 2100원이다.', '')])
def test_unknown(text, kind):
    """풀 수 없거나 무엇을 묻는지 모르는 문제에는 풀이를 지어내지 않는지 확인한다."""
    assert make_solution(text, kind) is None


def test_random_equations():
    """무작위 방정식 300개의 답을 원래 식에 넣어 양변이 같은지, 보드의 줄마다 같은 답이 나오는지 확인한다."""
    pick = random.Random(1).randint
    for _ in range(300):
        a, b, c, d, m, n = (pick(1, 9) * (-1) ** pick(0, 1) for _ in range(6))
        text = [f'{a}x{b:+}={c}x{d:+}', f'{abs(m)}({a}x{b:+})={c}x{d:+}', f'({a}x{b:+})/{abs(m) + 1}=({c}x{d:+})/{abs(n) + 1}', f'{a / 10}x{b:+}={c / 100}x{d / 10:+}'][pick(0, 3)]
        if 'x' not in gap(text):
            assert make_solution(text) is None
            continue
        made = make_solution(text)
        value = Fraction(made.answer.removeprefix('x='))
        assert not put(gap(text), 'x', value) and len(made.steps) <= MOST_STEPS and 1 <= len(made.lines) <= MOST_LINES
        for line in made.lines:
            assert not put(gap(re.sub(r'\\frac\{(\d+)\}\{(\d+)\}', r'(\1/\2)', line)), 'x', value), (text, line)


def test_asks():
    """문제 글에 붙인 말을 그대로 떼어 내고, 붙이지 않은 글은 건드리지 않는지 확인한다."""
    for kind in ASKS:
        assert split_ask(add_ask('3x+5=2 [-1]', kind)) == ('3x+5=2 [-1]', kind)
    assert add_ask('(-3)^2×4', '') == '(-3)^2×4' and split_ask('(-3)^2×(4)') == ('(-3)^2×(4)', '')
