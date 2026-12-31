"""객관식 글을 나누고 맞는 번호를 찾는 계산을 확인한다. 문제는 시험용으로 지은 것이다."""
from fractions import Fraction

import pytest

from assistant_ai.multiple import find_columns, find_right, join_multiple, restate, split_multiple

NUMBERS = ['1', '2', '3', '4', '5']


class Teller:
    """정해 둔 답을 돌려주는 가짜 story.Teller다. 받은 글을 남긴다."""

    def __init__(self, solved=None, written=None):
        self.solved, self.written, self.asked = solved, written, []

    def solve(self, text):
        """정해 둔 [(이름, 값)]을 돌려준다."""
        self.asked.append(text)
        return self.solved

    def write(self, sentences):
        """정해 둔 등식 목록을 돌려준다."""
        self.asked += sentences
        return self.written


def test_split():
    """본문과 선택지, 학생이 더 쓴 글을 나누는지 확인한다."""
    problem = split_multiple('실수 주의\n값은? 4\n① 1 ② 2 ③ 3\n④ 4 ⑤ 5\n2x=8\nx=4')
    assert problem == ('값은?', ('1', '2', '3', '4', '5'), '4\n2x=8\nx=4', 3)
    assert split_multiple('②는 법칙이다. 값은?\n① 1 ② 2\n③ 3 ④ 4\n⑤ 5')[1:] == (('1', '2', '3', '4', '5'), '', 2)
    long = split_multiple('옳은 것은?\n① 가\n② 나\n③ 다\n④ 라\n⑤ 문장이 길어서\n둘째 줄로 이어진다.\nx=3')
    assert long.choices[4] == '문장이 길어서\n둘째 줄로 이어진다.' and long.written == 'x=3'


def test_split_with_covered_choice():
    """체크에 가려 하나가 빠진 것까지만 받고, 둘이 빠졌거나 선택지가 아니면 None인지 확인한다."""
    assert split_multiple('값은?\n① 1 ② 2 ③ 3\n⑤ 5')[1:] == (('1', '2', '3', '', '5'), '', 3)
    assert split_multiple('값은?\n① 1 ② 2 ③ 3') is split_multiple('2x=6\nx=3') is split_multiple('') is None


@pytest.mark.parametrize('tail,columns', [
    ('① 1 ② 2 ③ 3\n④ 4 ⑤ 5', 3), ('① 1 ② 2\n③ 3 ④ 4\n⑤ 5', 2), ('①1\n②2\n③3\n④4\n⑤5', 1), ('①1②2③3④4⑤5', 5),
    ('① 1 ② 2\n④ 4 ⑤ 5', 3), ('② 2\n③ 3 ④ 4\n⑤ 5', 2), ('① 1 ② 2 ③ 3 ④ 4\n⑤ 5', 0)])
def test_columns(tail, columns):
    """한 줄에 놓인 선택지 수를 빠진 번호가 있어도 찾고, 모르는 배치면 0인지 확인한다."""
    assert find_columns(tail) == columns


@pytest.mark.parametrize('body,choices,right', [
    ('일차방정식 3x-4=8을 풀면?', ['x=1', 'x=2', 'x=3', 'x=4', 'x=5'], '④'),
    ('다음 방정식 중 해가 x=2인 것은?', ['x+1=5', '2x=6', '3x-1=5', 'x=4', '5x=5'], '③'), ('다음 중 해가 x=-1이 아닌 것은?', ['x+1=0', '2x=-2', '3x=3', '-x=1', 'x=-1'], None),
    ('일차방정식 3x-4=x+2의 해는?', ['x=1', 'x=2', 'x=3', 'x=4', 'x=5'], '③'),
    ('(-2/3)×(+9/4)를 계산하면?', ['-3/2', '-2/3', '0', '2/3', '3/2'], '①'),
    ('다음 비례식을 만족시키는 x의 값은?\n3:x=6:4', NUMBERS, '②'),
    ('일차방정식 2x-a=1의 해가 x=2일 때, 상수 a의 값은?', NUMBERS, '③'),
    ('다음 두 일차방정식의 해가 서로 같을 때, 상수 a의 값은?\nx+1=3, 2x+a=9', NUMBERS, '⑤'),
    ('등식 ax-3=2(x+b)-1이 x에 대한 항등식일 때, 상수 a, b에 대하여 a-b의 값은?', NUMBERS, '③'),
    ('일차방정식 2x=8의 해가 x=a이고, 일차방정식 x+3=1의 해가 x=b일 때, a+b의 값은?', NUMBERS, '②'),
    ('다음 중 일차방정식인 것은?', ['x+2', 'x^2=4', '3x=3x+1', '2x-1=x', '2+3=5'], '④'),
    ('다음 중 항등식이 아닌 것은?', ['x+x=2x', '3(x-1)=3x-3', '2x+1=1+2x', '5x-x=4x', 'x+1=2x'], '⑤'),
    ('다음 중 [ ] 안의 수가 주어진 방정식의 해인 것은?', ['x+1=3 [1]', '2x=6 [2]', '5-x=1 [4]', '3x=1 [3]', 'x-2=2 [0]'], '③'),
    ('다음 중 이항한 것으로 옳지 않은 것은?', ['x-1=4 → x=4+1', '2x=x+3 → 2x-x=3', '5x+2=7 → 5x=7+2', '3-x=1 → -x=1-3', '4x=8-x → 4x+x=8'], '③'),
    ('다음 중 옳은 것은?', ['a=b이면 a+1=b-1이다.', 'a=b이면 2a=3b이다.', 'a-3=b-3이면 a=b이다.', 'a=b이면 a/2=b/3이다.', '2a=b이면 a=2b이다.'], '③'),
    ('다음 중 가장 큰 수는?', ['(-1)^3', '(-2)^2', '-2^2', '-3', '0'], '②'),
    ('다음 중 계산 결과가 나머지 넷과 다른 하나는?', ['2×3', '12÷2', '(-2)×(-3)', '2+3', '7-1'], '④')])
def test_find_right(body, choices, right):
    """물음마다 직접 계산해 맞는 번호를 찾는지 확인한다."""
    assert find_right(join_multiple(body, choices)) == right


@pytest.mark.parametrize('body,choices', [
    ('일차방정식 3x-4=8을 풀면?', ['x=1', 'x=2', 'x=3', 'x=6', 'x=5']), ('일차방정식 3x-4=8을 풀면?', ['x=1', 'x=4', 'x=3', 'x=4', 'x=5']),
    ('다음 중 일차방정식인 것은?', ['x+2', 'x^2=4', '3x=3x+1', '2x-1=x', '5x=1']), ('다음 그림에서 x의 값은?', NUMBERS),
    ('사탕 9개를 3명이 똑같이 나누면 한 명이 가지는 개수는?', NUMBERS), ('2x=8의 해는?', ['ㄱ', 'ㄴ', 'ㄷ', 'ㄹ', 'ㅁ'])])
def test_unsure(body, choices):
    """맞는 선택지가 없거나 둘이거나, 모르는 물음이면 정하지 않는지 확인한다."""
    assert find_right(join_multiple(body, choices)) is None


def test_covered_choice():
    """안 읽힌 선택지는 나머지 넷이 답이 아니고 학생이 그것을 골랐을 때만 맞는 것으로 보는지 확인한다."""
    body = '일차방정식 3x-4=8을 풀면?'
    hidden = join_multiple(body, ['x=1', 'x=2', 'x=3', '', 'x=5'])
    assert find_right(hidden, None, '④') == '④' and find_right(hidden, None, '③') is None
    assert find_right(join_multiple(body, ['x=1', 'x=2', '', 'x=4', 'x=5']), None, '③') == '④'
    assert find_right(join_multiple('다음 중 가장 큰 수는?', ['1', '2', '', '4', '5']), None, '③') is None  # 견주는 물음은 다섯 개가 다 있어야 한다


def test_word_problems():
    """문장으로 된 객관식은 본문만 묻고, 등식으로 나타낸 것은 문장만 보내 직접 세운 식과 견주는지 확인한다."""
    teller = Teller([('귤의 개수', Fraction(4))])
    assert find_right(join_multiple('귤 8개를 두 명이 똑같이 나누면 한 명이 가지는 개수는?', ['1개', '2개', '3개', '4개', '5개']), teller) == '④'
    assert teller.asked == ['귤 8개를 두 명이 똑같이 나누면 한 명이 가지는 개수는?']
    assert find_right(join_multiple('두 수는?', NUMBERS), Teller([('큰 수', 3), ('작은 수', 1)])) is None
    choices = ['x의 3배는 6이다. → 3x=6', 'x보다 2만큼 큰 수는 5이다. → x-2=5', 'x의 반은 4이다. → 2x=4', '귤 x개 중 2개를 먹었더니 7개가 남았다. → x+2=7', '10을 x로 나누면 5이다. → 10x=5']
    teller = Teller(written=['3x=6', 'x+2=5', 'x/2=4', 'x-2=7', '10=5x'])
    assert find_right(join_multiple('다음 중 문장을 등식으로 나타낸 것으로 옳은 것은?', choices), teller) == '①'
    assert teller.asked[1] == 'x보다 2만큼 큰 수는 5이다.' and find_right(join_multiple('다음 중 문장을 등식으로 나타낸 것으로 옳은 것은?', choices)) is None


def test_restate():
    """객관식 물음을 이미 풀 줄 아는 주관식 문제로 바꾸는지 확인한다."""
    assert restate('일차방정식 2x=6을 풀면?') == '2x=6' and restate('그림을 보고 고르면?') == ''
