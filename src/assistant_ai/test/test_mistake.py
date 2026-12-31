"""'잘못하여 더했더니' 문제를 직접 계산하고, 모르는 꼴이면 풀지 않는지 확인한다. 문제는 시험용으로 지은 것이다."""
import pytest

from assistant_ai.long_solution import make_long_solution
from assistant_ai.mistake import is_mistake, solve_mistake
from assistant_ai.multiple import join_multiple
from assistant_ai.story import Teller


@pytest.mark.parametrize('told,answer,lines', [
    ('어떤 수에서 -3을 빼야 할 것을 잘못하여 더했더니 5가 되었다. 바르게 계산한 답', '11', ['5-(-3)=8', '8-(-3)=11']),
    ('어떤 수에 2/3를 곱해야 할 것을 잘못하여 나누었더니 9/4가 되었다. 바르게 계산한 답', '1', ['(9/4)×(2/3)=3/2', '(3/2)×(2/3)=1']),
    ('어떤 식에서 2x+5를 빼어야 할 것을 잘못하여 더하였더니 7x-1이 되었다. 바르게 계산한 식', '3x-11', ['(7x-1)-(2x+5)=5x-6', '(5x-6)-(2x+5)=3x-11']),
    ('어떤 유리수를 -4로 나누어야 하는데 잘못해서 4를 곱했더니 32가 되었다.\n바르게 계산한 값', '-2', ['32÷4=8', '8÷(-4)=-2'])])
def test_solve_mistake(told, answer, lines):
    """네 가지 계산, 음수, 분수, 문자가 있는 식을 거꾸로 되돌려 바르게 계산하는지 확인한다."""
    text = f'{told}을 구하시오.'
    assert is_mistake(text) and (solve_mistake(text)[0], solve_mistake(text)[2]) == (answer, lines)
    solution = make_long_solution(text)
    assert solution.answer == answer and len(solution.steps) == 5 and solution.steps[-1] == f'따라서 답은 {answer}입니다.'


def test_asked_value():
    """바르게 계산한 식을 ax+b라 하고 a, b로 만든 값을 물어도 다섯 문장 안에서 답하는지 확인한다."""
    text = '어떤 식에서 2x+5를 빼어야 할 것을 잘못하여 더하였더니 7x-1이 되었다. 바르게 계산한 식을 ax+b라 할 때, a+b의 값을 구하시오.'
    solution = make_long_solution(text)
    assert solution.answer == '-8' and len(solution.steps) <= 5 and solution.lines[-1].endswith('a+b=-8')


@pytest.mark.parametrize('text', [
    '어떤 수에 3을 더해야 할 것을 잘못하여 뺐더니 5가 되었다. 어떤 수를 구하시오.',
    '7에서 어떤 수를 빼야 할 것을 잘못하여 더했더니 -2가 되었다. 바르게 계산한 답을 구하시오.'])
def test_unknown(text):
    """다른 것을 묻거나 모르는 꼴이면 답을 지어내지 않는지 확인한다."""
    assert solve_mistake(text) is None and make_long_solution(text) is None


def test_choices():
    """객관식이면 같은 값이 적힌 번호를 고르고, 없으면 풀지 않는지 확인한다."""
    body = '어떤 식에 -x+3을 더해야 할 것을 잘못하여 뺐더니 4x-7이 되었다. 바르게 계산한 식은?'
    assert make_long_solution(join_multiple(body, ['2x-1', '2x+1', '3x-4', 'x', '1'])).answer == '①'
    assert make_long_solution(join_multiple(body, ['2x-2', '2x+1', '3x-4', 'x', '1'])) is None


def test_grading():
    """채점할 때도 GPT에 묻지 않고 직접 계산한 값을 정답으로 쓰는지 확인한다."""
    teller = Teller('', 1, send=lambda prompt, text: 1 / 0)
    assert teller.solve('어떤 수에서 -3을 빼야 할 것을 잘못하여 더했더니 5가 되었다. 바르게 계산한 답을 구하시오.') == [('', 11)]
    assert teller.solve('어떤 수를 잘못하여 두 번 더했더니 5가 되었다. 바르게 계산한 답을 구하시오.') is None
