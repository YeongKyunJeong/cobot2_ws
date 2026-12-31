"""다르게 적은 같은 답을 같다고, 다른 답을 다르다고 하는지 확인한다."""
import pytest

from assistant_ai.compare import canon, is_agreed, is_same, plain, split_values


def same(one, two):
    """이름 없는 답 두 개를 견준다."""
    return is_same([('', one)], [('', two)])


@pytest.mark.parametrize('one,two', [
    ('0.5', '1/2'), ('-4/8', '-1/2'), ('y=3/2x', '3x=2y'), ('y=12/x', 'xy=12'), ('3≤x', 'x≥3'), ('-1<x≤4', '4>=x>-1'), ('(2, -1)', '(2,-1)'), ('A(3, 0)', '(3,0)'),
    ('제4사분면', '4사분면'), ('1,200', '1200'), ('36cm^2', '36'), ('15분', '15'), ('-3°C', '-3'), ('5℃', '5°C'), ('2x+3', '3+2x'), ('5', 'x=5'), ('○', 'O'), ('2^3×5', '40'), ('양수', '양수이다'),
    ('3, 5', '5, 3'), ('ㄱ, ㄷ', 'ㄱ과 ㄷ'), ('4 또는 -4', '-4, 4')])
def test_same(one, two):
    """분수와 소수, 식의 차례, 부등호의 방향, 단위, 말끝이 달라도 같은 답으로 보는지 확인한다."""
    assert same(one, two) and same(two, one)


@pytest.mark.parametrize('one,two', [
    ('1/2', '1/3'), ('-3', '3'), ('x≥3', 'x>3'), ('x≥3', 'x≤3'), ('(2, -1)', '(-1, 2)'), ('제1사분면', '제2사분면'), ('2x+3', '2x-3'), ('y=2x', 'y=x/2'), ('3, 5', '3'), ('○', '×'), ('', ''),
    ('양수', '음수')])
def test_different(one, two):
    """값이나 방향, 개수가 다르면 다른 답으로 보는지 확인한다."""
    assert not same(one, two)


def test_names():
    """이름이 있는 답은 이름끼리 견주고, 이름이 없는 쪽이 있으면 값만 견주는지 확인한다."""
    assert is_same([('a', '3'), ('b', '5')], [('', 'b=5, a=3')]) and not is_same([('a', '3'), ('b', '5')], [('a', '5'), ('b', '3')])
    assert is_same([('소', '9'), ('닭', '5')], [('', '9'), ('', '5')])


def test_choice():
    """객관식은 적은 글이 달라도 번호가 같으면 같은 답으로 보는지 확인한다."""
    first, second = ({'choice': 3, 'answers': [{'name': '', 'value': value}]} for value in ('x=1', '1'))
    assert is_agreed(first, second) and not is_agreed(first, {**second, 'choice': 2}) and not is_agreed(first, {**second, 'choice': 0})


def test_forms():
    """여러 개를 적은 답을 나누고, 모르는 꼴은 글 그대로 두는지 확인한다."""
    assert split_values('', '1,200') == [('', '1200')] and split_values('', '7, (2, 3)') == [('', '7'), ('', '(2, 3)')] and split_values('', 'a=1, b=-2') == [('a', '1'), ('b', '-2')]
    assert canon('늘 참이다.') == ('말', '늘참') and plain(' 2 * 3 ≦ 7. ') == '2×3≤7'
