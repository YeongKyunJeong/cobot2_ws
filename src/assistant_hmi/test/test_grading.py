"""학생이 여러 방식으로 적은 답을 올바르게 채점하는지 시험한다. DB는 쓰지 않는다."""
import pytest

from assistant_hmi.grading import AnswerError, is_correct


def problem(answer, kind='value', choices=()):
    """채점에 필요한 항목만 있는 문제를 반환한다."""
    return {'answer': answer, 'kind': kind, 'choices': list(choices)}


@pytest.mark.parametrize('answer, submitted, expected', [
    ('x = 4', '4', True), ('x = 4', 'X=4', True), ('x = 4', '4.0', True), ('x = 4', '-4', False),
    ('-3/2', '-1.5', True), ('-3/2', '−3/2', True), ('-3/2', '3/2', False),
    ('10000', '10,000', True), ('5', 'x = 5', True), ('0', '0', True), ('4', '0', False),
    ('7x + 2', '2+7x', True), ('7x + 2', '9x', False), ('7x + 2', '7x', False),
    ('7x + 2', '7y+2', False), ('y = 3x', '3x', True),
    ('x/2', '1/2x', True), ('3x', '3', False),
])
def test_value(answer, submitted, expected):
    """같은 값을 다르게 적은 답은 맞고, 부호나 항이 다르면 틀리다."""
    assert is_correct(problem(answer), submitted) is expected


@pytest.mark.parametrize('submitted', [
    '', '모르겠어요', '4 5', '1 1/2', '500×a', '3/0', '2x+3x', '6/4', '6x/2', '1/2x/3', 'y=4', '--4', '(4)',
    '__import__("os")', '9' * 5000, '4\n+', '٤'])
def test_unreadable_value(submitted):
    """읽을 수 없거나 덜 계산한 답은 틀렸다고 하지 않고 다시 적게 한다."""
    with pytest.raises(AnswerError):
        is_correct(problem('x = 4'), submitted)


@pytest.mark.parametrize('submitted, expected', [
    ('2^2×3×5', True), ('5*3*2²', True), ('2x2x3x5', True), ('4×3×5', False), ('2×3×5', False)])
def test_factors(submitted, expected):
    """순서와 쓰는 방식은 달라도 되지만 끝까지 소수로 나눠야 맞다."""
    assert is_correct(problem('2^2×3×5', 'factors'), submitted) is expected


def test_choice_and_unreadable_factors():
    """고르기는 선택지만 받고, 읽을 수 없는 소인수분해는 다시 적게 한다."""
    choice = problem('17', choices=['1', '17'])
    assert is_correct(choice, '17') and not is_correct(choice, '1')
    for wrong in (choice, problem('2^2×3', 'factors')):
        for submitted in ('2 더하기 3', '9' * 5000 + 'a'):
            with pytest.raises(AnswerError):
                is_correct(wrong, submitted)
