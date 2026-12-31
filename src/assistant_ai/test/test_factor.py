"""거듭제곱, 소인수분해, 약수의 개수, 최대공약수, 최소공배수의 풀이를 확인한다. 문제는 교재와 같은 종류로 숫자를 바꿔 만들었다."""
import re
from math import gcd, lcm, prod

import pytest

from assistant_ai.equation import NUMBERS, OTHER, add_ask, split_ask
from assistant_ai.grade import grade, needs_notice
from assistant_ai.hint import make_hint
from assistant_ai.reading import to_speech
from assistant_ai.solution import MOST_LINES, MOST_STEPS, make_solution
from assistant_ai.vote import Reading

PROBLEMS = [
    ('3×3×3×7×7×7', 'power', '3^3×7^3'), ('1/5×1/5×1/5', 'power', '(1/5)^3'), ('1/(3×3×5×5)', 'power', '1/(3^2×5^2)'),
    ('60', 'factor', '2^2×3×5'), ('32', 'factor', '2^5'), ('90', 'factor', '2×3^2×5'), ('2^4×7', 'count', '10'), ('200', 'count', '12'),
    ('45, 72', 'gcd', '9'), ('36, 60, 84', 'gcd', '12'), ('2^3×5, 2×5^2', 'gcd', '2×5'), ('18, 24', 'lcm', '72'), ('42, 56', 'lcm', '168'), ('8, 9', 'gcd', '1')]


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


def test_all_numbers():
    """2부터 400까지의 답이 하나씩 세어 구한 값과 같은지 확인한다."""
    for number in range(2, 401):
        divisors = sum(number % one == 0 for one in range(1, number + 1))
        assert make_solution(str(number), 'count').answer == str(divisors)
        made, other = make_solution(str(number), 'factor'), number % 37 + 2
        if made:
            parts = [part.split('^') for part in made.answer.split('×')]
            assert prod(int(base) ** int(*power or [1]) for base, *power in parts) == number
        else:
            assert divisors == 2  # 소수는 더 나눌 수 없으므로 풀이가 없다
        assert make_solution(f'{number}, {other}', 'gcd').answer == str(gcd(number, other))
        assert make_solution(f'{number}, {other}', 'lcm').answer == str(lcm(number, other))


def test_board_power():
    """분모의 거듭제곱을 분수 아래에 쓰는지 확인한다. 분수 전체의 거듭제곱으로 보이면 안 된다."""
    assert make_solution('1/(5×5×5×5)', 'power').lines == [r'\frac{1}{5×5×5×5}=\frac{1}{5^4}']


@pytest.mark.parametrize('text', ['84', '3^4×5', '2×2×2', '1/7×1/7', '1/(5×5)', '63, 72'])
@pytest.mark.parametrize('kind', ['', OTHER])
def test_bare_numbers(text, kind):
    """부호 없는 수만 있으면 안내문을 읽게 하고, 안내문을 모르면 풀이와 힌트를 만들거나 채점하지 않는지 확인한다."""
    assert needs_notice(Reading(text, '10', ''))
    assert make_solution(text, kind) is None and make_hint(Reading(text, '', ''), 'BLANK', kind).text == ''
    assert grade(Reading(text, '10', ''), kind).state == 'UNCERTAIN'


@pytest.mark.parametrize('text,kind,written,state', [
    ('3^4×5', 'count', '10', 'CORRECT'), ('84', 'count', '8', 'INCORRECT'), ('63, 72', 'gcd', '9', 'CORRECT'), ('2^2×3, 2×3^3', 'gcd', '6', 'CORRECT'),
    ('24, 36', 'lcm', '72', 'CORRECT'), ('3x+5', 'x=2', '11', 'CORRECT'), ('3x+5', 'x=2', '10', 'INCORRECT'), ('3^4×5', 'simplify', '405', 'CORRECT')])
def test_grade(text, kind, written, state):
    """안내문이 묻는 값으로 채점하는지 확인한다. 3^4×5의 약수의 개수로 쓴 10을 405와 비교하면 안 된다."""
    assert grade(Reading(text, written, ''), kind).state == state


@pytest.mark.parametrize('kind', [*NUMBERS, OTHER, 'x=1/2,y=-3'])
def test_ask(kind):
    """문제 글 뒤에 붙인 '묻는 것'을 그대로 되찾는지 확인한다."""
    assert split_ask(add_ask('84', kind)) == ('84', kind)


@pytest.mark.parametrize('text,expected', [
    ('84를 소인수분해하시오.', ('84', 'factor')), ('12와 18의 최대공약수를 구하시오.', ('12,18', 'gcd')), ('두 자연수 2^2×3, 2×3^2의 최소공배수를 구하세요.', ('2^2×3,2×3^2', 'lcm')),
    ('다음 수 72의 약수의 개수를 구하여라.', ('72', 'count')), ('12와 18의 합을 구하시오.', ('12와 18의 합을 구하시오.', ''))])
def test_split_spoken(text, expected):
    """자연수 문제를 말로 써도 수와 묻는 것으로 나누고, 다른 물음은 그대로 두는지 확인한다."""
    assert split_ask(text) == expected
