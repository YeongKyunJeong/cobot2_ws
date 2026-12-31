"""다음에 할 일을 정하는 계산과 학생 풀이에서 맞은 줄을 찾는 일을 확인한다. 문제와 풀이 줄은 130·131쪽을 읽은 글이다."""
import pytest

from assistant_ai.steps import find_needs, find_plan, find_rest, read_lines, split_terms

ASK = '일차방정식{}의해가x={}일때,상수{}의값을구하시오'
PAIR = '2x+3=x-7,ax-5=5'


def names(needs):
    """할 일의 이름에 곱할 수를 붙인 목록을 반환한다."""
    return [need.name + need.value for need in needs]


def test_split_terms():
    """괄호 안과 음수의 부호에서는 나누지 않는지 확인한다."""
    assert split_terms('-3(x-4)+5-x') == ['-3(x-4)', '+5', '-x'] and split_terms('2×-3+x') == ['2×-3', '+x']


@pytest.mark.parametrize('equation,needs', [
    ('x=3', []), ('3=x', []), ('x=-2/3', []), ('-x=6', ['divide']), ('3x=12', ['divide']), ('(1/15)x=1', ['divide']),
    ('x-4=3', ['transpose']), ('5-x=2', ['transpose']), ('2x-11=4x+1', ['transpose', 'divide']), ('2x-4x=1+11', ['collect', 'divide']),
    ('x=15-3', ['collect']), ('5(x+4)=2x-1', ['expand', 'transpose', 'divide']), ('0.4x+3=0.1x', ['decimal10', 'transpose', 'divide']),
    ('0.05x-0.4=0.2x+1.1', ['decimal100', 'transpose', 'divide']), ('(2/5)x-1=(1/3)x', ['fraction15', 'transpose']),
    ('(x+2)/4=(2x+3)/5', ['fraction20', 'expand', 'transpose', 'divide']), ('0.3x-4/5=(1/2)x+0.6', ['mixed10', 'transpose', 'divide'])])
def test_find_needs(equation, needs):
    """식의 모양마다 할 일을 차례대로 구하는지 확인한다."""
    assert names(find_needs(equation, 'x')) == needs


@pytest.mark.parametrize('equation', ['3=5', 'x^2=4', 'ax=3', '2x+3=', '3x+5=5+3x', '24--8'])
def test_not_linear(equation):
    """일차방정식이 아니거나 읽을 수 없으면 지어내지 않는지 확인한다."""
    with pytest.raises(ValueError):
        find_needs(equation, 'x')


def test_find_plan():
    """해가 주어진 문제, 비례식, 해가 같은 두 방정식을 푸는 순서로 나누는지 확인한다."""
    (letter, _, needs), = find_plan(ASK.format('5x+2a=2x-5', 1, 'a'))
    assert letter == 'a' and names(needs) == ['substitute1', 'transpose', 'divide']
    assert names(find_plan('비례식(5x-1):3=(3x+1):2를만족시키는x의값을구하시오')[0][2]) == ['ratio', 'expand', 'transpose']
    assert [(letter, names(needs)) for letter, _, needs in find_plan(PAIR)] == [('x', ['pair', 'transpose']), ('a', ['put', 'transpose', 'divide'])]


def test_read_lines():
    """두 장 이상이 똑같이 읽은 등식만 적힌 차례로 고르는지 확인한다."""
    works = ['-6-3a+2=a\n-4a:4\na = -1', '-6-3a+2=a\n-4a=4\na=-1', '-6-3a+2=a\n-4a-4\n4a=-1', '']
    assert read_lines(works) == ['-6-3a+2=a', '-4a=4', 'a=-1'] and read_lines(works[:1]) == []


@pytest.mark.parametrize('text,lines,finished,rest', [
    (PAIR, ['x=-10', '-10a-5=5', 'a=-10'], 'put', ['transpose', 'divide']), (PAIR, ['x=-10'], 'transpose', ['put', 'transpose', 'divide']),
    (PAIR, ['x=-10', '-10a-5=5', '-10a=10'], 'transpose', ['divide']), (PAIR, ['x-7=2x+3', '2x-x=-7-3'], 'transpose', ['collect', 'put', 'transpose', 'divide']),
    ('5(x+4)=2x-1', ['5x+20=2x-1'], 'expand', ['transpose', 'divide']), ('5(x+4)=2x-1', ['5x+20=2x-1', '3x=-21'], 'transpose', ['divide']),
    ('(2/5)x-1=(1/3)x', ['(1/15)x=1'], 'transpose', ['divide']), ('5-x=2', ['-x=-3'], 'transpose', ['divide']),
    (ASK.format('5x+2a=2x-5', 1, 'a'), ['x=1', '5+2a=-3'], 'substitute', ['transpose', 'divide'])])
def test_find_rest(text, lines, finished, rest):
    """가장 나아간 맞은 줄을 찾고, 마친 일과 남은 일을 구하는지 확인한다."""
    last, left = find_rest(text, find_plan(text), lines)
    assert last.name == finished and [need.name for need in left] == rest


@pytest.mark.parametrize('text,lines', [
    (PAIR, []), (PAIR, ['2x+3=x-7', 'x-7=2x+3']), (PAIR, ['x=4']), ('5(x+4)=2x-1', ['5x+4=2x-1', '3x=-5']), ('5(x+4)=2x-1', ['x=-7']),
    (ASK.format('5x+2a=2x-5', 1, 'a'), ['x=1', '(5+2a)/2=-3']), ('5(x+4)=2x-1', ['24--8', 'x^2=49', '2x=2x'])])
def test_no_progress(text, lines):
    """옮겨 적기만 했거나, 맞은 줄이 없거나, 답까지 맞으면 풀다 만 것으로 보지 않는지 확인한다."""
    assert find_rest(text, find_plan(text), lines) is None
