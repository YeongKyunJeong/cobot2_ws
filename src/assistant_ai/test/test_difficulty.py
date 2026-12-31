"""문제만 보고 난이도(LOW, MID, HIGH)를 정하는지 확인한다. 기준은 HMI 담당자가 정한 단계·개념·형태 점수다."""
import pytest

from assistant_ai.difficulty import LEVELS, count_steps, rate_form, rate_problem
from assistant_ai.equation import INVERSE, OMIT, OTHER, SIMPLIFY
from assistant_ai.hint import make_hint
from assistant_ai.vote import UNREAD, Reading

ASK = '일차방정식 {}의 해가 x={}일 때, 상수 a의 값을 구하시오.'


def level(text, kind=''):
    """개념까지 구해서 난이도를 정한다."""
    return rate_problem(text, kind, make_hint(Reading(text, '', ''), 'BLANK', kind).concepts)


@pytest.mark.parametrize('text,kind,steps', [
    ('(-8)÷(3/5)', '', 1), ('-9+14/5×(-5/7)', '', 2), ('(-2)^3-(-4)^2÷(-8)×3', '', 5), ('9-(((-3)^2-14)/1×(-2/5))', '', 4), ('-(-4)^2+7', '', 2),  # 계산 기호 하나가 한 단계
    ('5보다 -3만큼 큰 수', '', 2), ('2x-9', 'x=-3', 3), ('(x-y)/(x+y)', 'x=-2,y=1', 4),  # 식 세우기와 넣기도 한 단계
    ('2x-9=4x+1', '', 2), ('5(x+3)=2x-1', '', 3), ('(x+3)/4=(2x+1)/5', '', 4), ('2x+3=x-6,ax-5=5', '', 5), (ASK.format('5x+2a=2x-7', 1), '', 3),  # 방정식은 할 일의 수
    ('(x-5)/3=-2', '', 2),  # 3을 곱하면 괄호 앞의 수가 없어져 풀 괄호가 없다
    ('ax-7=5x-b', '', 2), ('3x+5=2 [-1]', 'solution', 2), ('x+5=3-7x', 'linear', 2), ('-3(4-x)=3x-11', 'linear', 3), ('(1/2)x=x', 'linear', 2),
    ('2(x+3)-3(x-1)', SIMPLIFY, 3), ('□+(7x-1)=4x+3', '', 4), ('-5/7', INVERSE, 1), ('45,60', 'gcd', 3), ('2^3×5,2×5^2', 'gcd', 2)])
def test_steps(text, kind, steps):
    """답을 구할 때까지의 단계 수를 센다."""
    assert count_steps(text.replace(' ', '').rstrip('.'), kind) == steps


@pytest.mark.parametrize('text,kind,form', [
    ('9-2x=5x-12', '', 0), ('(+45)÷(+9)', '', 0), ('7x=7y이면 x=y이다', 'true', 0), ('3x+5=2 [1]', 'solution', 0),
    ('(-36)÷(+4)', '', 1), ('-3x+2=8', '', 1), ('x+9=-2', '', 1), ('3x+5=2 [-1]', 'solution', 1), (ASK.format('-2x+1=9-ax', 2), '', 1), (ASK.format('5x+2a=2x-7', -1), '', 1),
    ('2x-9', 'x=-3', 1), ('5(x+3)=2x-1', '', 1), ('(9/5)÷3', '', 1), ('0.5x+3=0.2x', '', 1), ('5보다 3만큼 큰 수', '', 2)])
def test_form(text, kind, form):
    """바로 계산하는 식은 0점, 괄호·분수·소수·음수는 1점, 문장을 식으로 세우면 2점이다. 뺄셈과 '(+7)'은 음수나 괄호로 보지 않는다."""
    assert rate_form(text.replace(' ', ''), kind) == form


@pytest.mark.parametrize('text,kind,expected', [
    ('(+45)÷(+9)', '', 'LOW'), ('2x-9=4x+1', '', 'LOW'), ('x+9=-2', '', 'LOW'), ('a=b이면 a+3=b+3이다.', 'true', 'LOW'),
    ('5×(-4)÷(-8/3)', '', 'MID'), ('-3x+2=8', '', 'MID'), ('(x-5)/3=-2', '', 'MID'), ('5보다 -3만큼 큰 수', '', 'MID'),
    ('5(x+3)=2x-1', '', 'MID'), ('(x+3)/4=(2x+1)/5', '', 'MID'), ('2x+3=x-6,ax-5=5', '', 'MID'), ('(-2)^2×5+(-36)÷9', '', 'MID'),
    ('(-2)^3-(-4)^2÷(-8)×3', '', 'HIGH'), ('2(x+1)=x-4,ax-5=5', '', 'HIGH')])
def test_levels(text, kind, expected):
    """세 점수의 합이 0~1이면 LOW, 2~4이면 MID, 5~6이면 HIGH다."""
    assert level(text, kind) == expected


@pytest.mark.parametrize('text,kind', [
    ('어떤 수 x의 4배에서 5를 뺀 값은 7과 같다.', ''), ('x^2=4', ''), ('3x+5', ''), ('3x+5', OTHER), ('84', ''), ('', ''), ('4÷0', ''), ('3x+5=2', 'unknown')])
def test_unknown(text, kind):
    """풀 수 없거나 무엇을 묻는지 모르는 문제는 지어내지 않고 비운다."""
    assert level(text, kind) == ''


@pytest.mark.parametrize('text,kind', [('5(x+3)=2x-1', ''), ('(-8)÷(3/5)', ''), ('x+5=3-7x', 'linear'), ('2x-9', 'x=-3')])
def test_student_does_not_matter(text, kind):
    """맞든 틀리든 안 풀었든, 답을 못 읽었든 같은 문제는 난이도가 같은지 확인한다."""
    levels = {rate_problem(text, kind, make_hint(Reading(text, answer, reason, (), works), state, kind).concepts) for state, answer, reason, works in (
        ('CORRECT', '1', '', ()), ('INCORRECT', '99', '', ['5x+15=2x-1'] * 3), ('BLANK', '', '', ()), ('UNCERTAIN', None, UNREAD, ()))}
    assert len(levels) == 1 and levels <= set(LEVELS)


@pytest.mark.parametrize('text,kind', [('x/y-1', OMIT), ('a×b×(-3)', OMIT), ('12,18', 'lcm'), ('84', 'factor'), ('3^4×5', 'count'), ('2×2×2', 'power'), ('(3x-2)/4-(x+1)/3', SIMPLIFY), ('-3보다 5만큼 작은 수', '')])
def test_every_concept_has_a_level(text, kind):
    """개념이 있는 문제는 난이도도 있고, 개념이 없으면 난이도도 없는지 확인한다."""
    assert bool(level(text, kind)) == bool(make_hint(Reading(text, '', ''), 'BLANK', kind).concepts)
