"""정답 계산을 확인한다. 문제는 123·130·131·132쪽을 로봇 사진에서 읽은 글이고 정답은 손으로 풀어 적었다."""
from fractions import Fraction

import pytest

from assistant_ai.equation import parse, solve_problem

ASK = '일차방정식 {}의 해가 x={}일 때,\n상수 {}의 값을 구하시오.'


@pytest.mark.parametrize('problem,answer', [
    ('2x-11=4x+1', -6), ('5(x+4)=2x-1', -7), ('7(x+2)=2-5(3-2x)', 9), ('0.05x-0.4=0.2x+1.1', -10), ('(2/5)x-1=(1/3)x', 15),
    ('(x+2)/4=(2x+3)/5', '-2/3'), ('(1/2)x+5/3=(1/3)(5x-2)', 2), ('0.3x-4/5=(1/2)x+0.6', -7), ('(2/3)x+1.5=(1/6)(2x-3)', -6),
    ('비례식 (5x-1):3=(3x+1):2를 만족시키는\nx의 값을 구하시오.', 5), ('x/6=1/2', 3), ('(x-5)/3=-3', -4),
    (ASK.format('-2x+1=9-ax', 2, 'a'), 6), (ASK.format('m(x+2)-3x=-2x+7', 3, 'm'), 2), (ASK.format('3x+k=6-2(1-2x)', -1, 'k'), 3),
    (ASK.format('3(x-a)+2=a(x+3)', -2, 'a'), -1), (ASK.format('12x-5-a=ax+10', 2, 'a'), 3),
    ('x-2=3x+4, x-a=4', -7), ('2x+3=x-7,ax-5=5', -1), ('3x-1=x+9, 2x+a=4x-6', 4), ('2(x-5)=-3x+5, (4+a)x=x+3', -2),
    ('(-3)^2×4+(-28)÷7', 32), ('7-(-6)×((-1/2)^3+(-9/16)÷3/2)', 4), ('10-(12×((-4/3)+(-1/2)^2))', 23)])
def test_value(problem, answer):
    """방정식, 상수 구하기, 해가 같은 두 식, 비례식, 계산식의 값을 맞게 구하는지 확인한다."""
    assert solve_problem(problem) == Fraction(answer)


@pytest.mark.parametrize('kind,problem,answer', [
    ('linear', 'x+5=3-8x', 'O'), ('linear', '-3(4-x)=3x-12', 'X'), ('linear', 'x^2+x-2=x^2+4x', 'O'), ('linear', 'x(x-5)=x^2-5', 'O'),
    ('linear', '2x^2-x=1-2x', 'X'), ('linear', '3x+5', 'X'), ('linear', '3=5', 'X'),
    ('solution', '3x+5=2 [-1]', 'O'), ('solution', '8x-6=-3 [1/4]', 'X'), ('solution', '(1/2)(x+7)=4 [5]', 'X'), ('solution', '4x-5=7x+1 [-2]', 'O'),
    ('identity', '4x+9x=12x', 'X'), ('identity', '3x+7-5x=7-2x', 'O'), ('identity', '(1/4)(12x-8)=3x-2', 'O'), ('identity', '-(x+2)+1=1-2x', 'X'),
    ('true', 'a=b이면 a+7=b+7이다.', 'O'), ('true', 'x=-y이면 x-3=y-3이다.', 'X'), ('true', 'a/5=b/6이면 5a=6b이다.', 'X'),
    ('true', '4x=4y이면 x=y이다.', 'O'), ('true', 'a=b이면 ac=bc이다.', 'O'), ('true', 'ac=bc이면 a=b이다.', 'X')])
def test_mark(kind, problem, answer):
    """안내문이 묻는 것에 따라 ○와 ×를 맞게 정하는지 확인한다."""
    assert solve_problem(problem, kind) == answer


@pytest.mark.parametrize('problem', [
    '1/2x=3', '(x+2)/4(x-1)=0', '6÷2x=1', 'x2+x=1', '05x-0.4=1', '3x+5=5+3x', 'x^2=4', '3=5', '2x+3=', '2x=4x=1', '2x+(3=1', '4÷0+1',
    'ax-9=3x-b', '-6/7', '(-6/7)', '2.5', '', 'x-2=3x+4, x-1=4', 'x-a=4, x+a=2', 'x+1=3, a=5', 'a=5, x+1=3', '한 자루에 700원인 볼펜 3자루의 가격은 2100원이다.',
    '일차방정식 5x+2a=2x-5의 해가 x=1보다 클 때, 상수 a의 값을 구하시오.', '일차방정식 5x+2a=2x-5의 해가 r=1일 때, 상수 a의 값을 구하시오.'])
def test_refuse(problem):
    """뜻이 둘이거나, 답이 하나가 아니거나, 잘못 읽은 것으로 보이면 지어내지 않고 None인지 확인한다."""
    assert solve_problem(problem) is None


@pytest.mark.parametrize('kind,problem', [
    ('solution', '3x+5=2'), ('true', 'a=b'), ('true', 'a/c=b/c이면 a=b이다.'), ('true', 'a^2=b^2이면 a=b이다.'), ('other', 'x=1'), ('linear', 'ax=3')])
def test_refuse_mark(kind, problem):
    """안내문과 맞지 않거나 판단할 수 없는 문제면 None인지 확인한다."""
    assert solve_problem(problem, kind) is None


def test_parse():
    """괄호와 거듭제곱을 풀어 같은 문자끼리 모으고, 없어진 항은 남기지 않는지 확인한다."""
    assert parse('2(x-5)-x^2+(-x)^2') == {'x': 2, '': -10} and parse('-2^2') == {'': -4} and parse('(-2)^2') == {'': 4}
    assert parse('a(x+1)-ax') == {'a': 1}
