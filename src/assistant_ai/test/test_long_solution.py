"""객관식과 문장 문제의 풀이가 맞는 번호와 식으로 나오고, 확실하지 않으면 나오지 않는지 확인한다. 문제는 시험용으로 지은 것이다."""
from fractions import Fraction

import pytest

from assistant_ai.long_solution import make_long_solution
from assistant_ai.multiple import join_multiple
from assistant_ai.solver import solve

NUMBERS = ['1', '2', '3', '4', '5']


class Teller:
    """정해 둔 식과 답을 돌려주는 가짜 story.Teller다. 인터넷을 쓰지 않는다."""

    def __init__(self, solved=None, told=None, again=None):
        """again은 세 번째로 확인할 때의 답이다. 주지 않으면 solved와 같다."""
        self.solved, self.told, self.again = solved, told, again or solved or []

    def solve(self, text):
        """정해 둔 [(이름, 값)]을 돌려준다."""
        return self.solved

    def write(self, sentences):
        """정해 둔 등식 목록을 돌려준다."""
        return [one['equation'] for one in self.told['equations']]

    def tell(self, *jobs):
        """식 세우기의 답을 돌려준다. 함께 물으면 다시 확인한 답도 돌려준다."""
        again = {'can': True, 'choice': 0, 'answers': [{'name': name, 'value': str(value)} for name, value in self.again]}
        return [self.told, again][:len(jobs)]


@pytest.mark.parametrize('body,choices,answer,lines', [
    ('일차방정식 2x+1=7을 풀면?', ['x=1', 'x=2', 'x=3', 'x=4', 'x=5'], '③', ['2x=7-1', '2x=6', 'x=3']),
    ('일차방정식 ax-4=2의 해가 x=2일 때, 상수 a의 값은?', NUMBERS, '③', ['2a-4=2', '2a=6', 'a=3']),
    ('일차방정식 ax-4=2의 해가 x=2일 때, 상수 a의 값은?', ['1', '2', '', '4', '5'], '③', ['2a-4=2', '2a=6', 'a=3']),
    ('등식 ax+6=2(x-b)가 x에 대한 항등식일 때, 상수 a, b에 대하여 a+b의 값은?', ['-2', '-1', '0', '1', '2'], '②', ['a=2', 'b=-3', 'a+b=-1']),
    ('일차방정식 2x=6의 해가 x=a이고, 일차방정식 x+1=2의 해가 x=b일 때, ab의 값은?', NUMBERS, '③', ['a=3', 'b=1', 'ab=3']),
    ('다음 중 일차방정식인 것은?', ['x+1', '2x=2x', 'x^2=1', 'x+3=5', '3=3'], '④', ['x-2=0']),
    ('다음 중 밑줄 친 항을 이항한 것으로 옳지 않은 것은?', ['x-1=2→x=2+1', '2x=x+3→2x-x=3', 'x+4=1→x=1+4', '3x=6-x→3x+x=6', 'x+2=5→x=5-2'], '③', ['x+4=1', 'x=1-4']),
    ('다음 중 가장 큰 수는?', ['-1', '0', '1/2', '3', '2'], '④', ['3'])])
def test_multiple(body, choices, answer, lines):
    """물음의 종류마다 맞는 번호와 보드에 쓸 식이 나오고, 해설이 다섯 문장을 넘지 않으며 번호로 끝나는지 확인한다."""
    solution = make_long_solution(join_multiple(body, choices))
    assert (solution.answer, solution.lines) == (answer, lines)
    assert 2 <= len(solution.steps) <= 5 and solution.steps[-1].endswith(f'답은 {"①②③④⑤".index(answer) + 1}번입니다.')


@pytest.mark.parametrize('body,choices', [
    ('일차방정식 ax-4=2의 해가 x=2일 때, 상수 a의 값은?', ['1', '2', '6', '4', '5']),  # 맞는 것이 없다. 식을 잘못 읽은 것이다
    ('일차방정식 ax-4=2의 해가 x=2일 때, 상수 a의 값은?', ['1', '3', '3', '4', '5']),
    ('다음 중 이용한 성질을 고른 것은?', ['(가)', '(나)', '(다)', '(라)', '(마)'])])
def test_unsure(body, choices):
    """맞는 번호가 하나로 정해지지 않으면 풀이를 지어내지 않는지 확인한다."""
    text = join_multiple(body, choices)
    assert make_long_solution(text) is None and solve(text, '안내')['code'] == 'NOT_IMPLEMENTED'


COWS = {'x_means': '소의 수를 x마리로 놓는다.', 'quantities': '', 'equation': '4x + 2(14 - x) = 46',
        'answers': [{'name': '소', 'value': 'x'}, {'name': '닭', 'value': '14-x'}]}
STORY = '소와 닭이 모두 14마리 있는데 다리의 수를 세어 보니 모두 46개였다. 소와 닭이 각각 몇 마리인지 구하시오.'


def test_story():
    """문장 문제는 x로 놓은 것, 식, 푸는 과정, 물은 것을 차례로 말하고 식을 보드에 쓰는지 확인한다."""
    solution = make_long_solution(STORY, Teller([('소', Fraction(9)), ('닭', Fraction(5))], COWS))
    assert solution.answer == '소 9, 닭 5' and solution.lines == ['4x+2(14-x)=46', '2x=18', 'x=9']
    assert solution.steps[0] == '소의 수를 x로 놓습니다.' and solution.steps[-1] == '따라서 소는 9, 닭은 5입니다.' and len(solution.steps) <= 5


def test_story_doubt():
    """세 번째로 확인한 답이 다르면 풀이를 내지 않는지 확인한다."""
    solved = [('소', Fraction(9)), ('닭', Fraction(5))]
    assert make_long_solution(STORY, Teller(solved, COWS, [('소', 5), ('닭', 9)])) is None


@pytest.mark.parametrize('means,said', [
    ('x는 몇 년 후인지', '몇 년 후를'), ('처음 수의 십의 자리의 숫자를 x라 할 때', '처음 수의 십의 자리의 숫자를'), ('사다리꼴의 높이를 xcm라 할 때', '사다리꼴의 높이를'),
    ('집에서 영화관까지의 거리 xkm', '집에서 영화관까지의 거리를'), ('한 변의 길이 cm', '한 변의 길이를'), ('?', '가장 작은 수를')])
def test_letter_name(means, said):
    """GPT가 x의 뜻을 여러 말투로 적어도 자연스러운 문장으로 바꾸고, 물은 것이 x와 다르면 이름을 붙여 답하는지 확인한다."""
    told = {'x_means': means, 'equation': '(x/12)+(x/4)=1', 'answers': [{'name': '가장 작은 수', 'value': 'x'}]}
    solution = make_long_solution(STORY, Teller([('가장 큰 수', Fraction(4))], told))
    assert solution.steps[0] == f'{said} x로 놓습니다.' and solution.steps[-1] == '따라서 가장 큰 수는 4입니다.'
    assert solution.lines[0] == '\\frac{x}{12}+\\frac{x}{4}=1'


def test_story_choice():
    """문장으로 된 객관식은 식을 세워 푼 값과 같은 번호를 고르고, 풀지 못하면 답하지 않는지 확인한다."""
    text = join_multiple('소와 닭이 모두 14마리이고 다리가 모두 46개일 때, 소는 몇 마리인가?', ['6마리', '7마리', '8마리', '9마리', '10마리'])
    solution = make_long_solution(text, Teller([('소', Fraction(9))], COWS))
    assert solution.answer == '④' and solution.lines[-1] == 'x=9'
    assert make_long_solution(text) is make_long_solution(text, Teller()) is make_long_solution(STORY) is None


@pytest.mark.parametrize('words,mark,line', [('옳은', '②', 'x+3=5'), ('옳지 않은', '③', '2x=8')])
def test_writing(words, mark, line):
    """문장을 등식으로 나타낸 것을 묻는 객관식은 고른 문장의 바른 식을 보여 주는지 확인한다."""
    good = {'옳은': (1, '옳은'), '옳지 않은': (2, '옳지 않은')}[words][0]
    shown = ['x-1=2', 'x+3=5', 'x+8=2', '3x=9', 'x-4=1']
    mine = [one if (index == good) == (words == '옳은') else 'x+100=1' if words == '옳은' else line for index, one in enumerate(shown)]
    text = join_multiple(f'다음 중 문장을 등식으로 나타낸 것으로 {words} 것은?', [f'문장 {index}이다. →{one}' for index, one in enumerate(shown)])
    solution = make_long_solution(text, Teller(told={'equations': [{'equation': one} for one in mine]}))
    assert solution.answer == mark and solution.lines == [line]
