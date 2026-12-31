"""인쇄된 풀이의 빈칸에 들어갈 값을 정하고 쓴 것과 견주는 것을 GPT 없이 확인한다. GPT 대신 정해 둔 답을 돌려준다. 문제는 모두 새로 지었다."""
import pytest

from assistant_ai.fill import EMPTY, Entry
from assistant_ai.fill_value import FILL, FOLLOW, SETTLE, ask_values, check_values, find_values, label, looks_like, mark_entries, mend_sign

COUNT = '72의 약수의 개수를 구하시오.\n72=2^3×3^2이므로 (□+1)×(□+1)=□'
SIMPLE = '5x+3-2x+4를 간단히 하시오.\n5x+3-2x+4\n=5x-□x+3+□\n=□x+□'
MOVE = '3x-5=x+7을 푸시오.\n3x-x=7+□, 2x=□ ∴ x=□'
WORDS = '7+5=5+7은 덧셈의 □법칙이다.'


def say(*values, can=True):
    """GPT의 답처럼 만든다. 빈칸의 이름은 가, 나, 다 차례다."""
    return {'work': '', 'filled': '', 'can': can, 'answers': [{'name': name, 'value': value} for name, value in zip('가나다라마', values)]}


class Teller:
    """물을 때마다 정해 둔 답을 차례로 돌려주고, 무엇을 물었는지 적어 둔다."""

    def __init__(self, *answers):
        self.answers, self.asked = list(answers), []

    def tell(self, *questions):
        """story.Teller.tell처럼 물음마다 답 하나를 돌려준다."""
        self.asked += questions
        return [self.answers.pop(0) for _ in questions]


def test_label():
    """빈칸에 차례대로 이름을 붙이는지 확인한다."""
    assert label('2a=□, a=□') == '2a=[가], a=[나]'


@pytest.mark.parametrize('text,values,right,sure', [
    (COUNT, ['3', '2', '12'], True, {0, 1, 2}), (COUNT, ['3', '2', '6'], False, set()), (COUNT, ['5', '1', '12'], True, {0, 1, 2}),
    (SIMPLE, ['2', '4', '3', '7'], True, {0, 1, 2, 3}), (SIMPLE, ['2', '4', '7', '7'], False, set()),  # 끝줄은 등식이 아니라 같은 식이어야 한다
    (MOVE, ['5', '12', '6'], True, {0, 1, 2}), (MOVE, ['5', '12', '-6'], False, set()), (MOVE, ['-5', '2', '1'], False, set()),  # 뒤의 식끼리는 맞지만 문제의 해와 다르다
    ('(-3)+(+8)\n=+(□-3)\n=□', ['8', '11'], False, set()), ('(-3)+(+8)\n=+(□-3)\n=□', ['8', 'k'], True, {0}),  # 맞는 식에 있는 칸만 확인된 것이다
    ('(최대공약수)=2×□=□(개)', ['3', '6'], True, {0, 1}), ('|□|=4', ['-4'], True, {0}), ('(x+1):3=(x-1):2이면 2(x+1)=□(x-1)', ['3'], True, set()),
    (WORDS, ['교환'], True, set()), ('y=□x', ['3'], True, set())])
def test_check_values(text, values, right, sure):
    """빈칸에 값을 넣은 식을 계산해 어긋난 것을 거르고, 계산으로 확인된 칸만 알려 주는지 확인한다. 비례식과 말은 보지 않는다."""
    assert check_values(text, values) == (right, sure)


@pytest.mark.parametrize('text,values,expected', [
    ('9-2x=x+3을 푸시오.\n-2x-x=□-9, -3x=□ ∴ x=□', ['3', '6', '2'], ['3', '-6', '2']), ('6-(□)=9', ['3'], ['-3']), ('(-5)+(-7)=□', ['12'], ['-12']),
    (MOVE, ['-5', '12', '6'], ['5', '12', '6']), (MOVE, ['5', '12', '7'], []), (MOVE, ['-5', '-12', '6'], []),  # 두 칸을 바꿔야 맞는 것은 부호를 빠뜨린 것이 아니다
    ('y=□x', ['3'], [])])  # 맞는지 계산할 수 없는 칸은 고치지 않는다
def test_mend_sign(text, values, expected):
    """한 칸의 부호만 바꿔 식이 모두 맞을 때만 고치는지 확인한다."""
    assert mend_sign(text, values) == expected


def test_ask_values():
    """이름이 빠졌거나 수가 맞지 않거나 풀 수 없다고 한 답은 쓰지 않는지 확인한다."""
    assert ask_values(say('3', ' 2 '), 2) == ['3', '2']
    assert ask_values(say('3'), 2) is ask_values(say('3', '2', '1'), 2) is ask_values(say('3', ''), 2) is ask_values(say('3', '2', can=False), 2) is ask_values(None, 2) is None


@pytest.mark.parametrize('text,answers,expected,asked', [
    (WORDS, [say('교환'), say('교환')], ['교환'], 2), (COUNT, [say('3', '2', '12'), say('3', '2', '12')], ['3', '2', '12'], 2),
    (COUNT, [say('3', '2', '12'), say('3', '2', '6')], ['3', '2', '12'], 2),  # 하나는 식이 어긋나고, 남은 것은 모든 칸이 계산으로 확인된다
    (WORDS, [say('교환'), say('결합'), say('교환'), say('교환')], ['교환'], 4), (WORDS, [say('교환'), say('결합'), say('결합'), say('교환')], [], 4),
    (MOVE, [say('5', '12', '6'), say('-5', '12', '6')], ['5', '12', '6'], 2), ('4x+2=5x-□\n-x=□ ∴ x=□', [say('3', '5', '5'), say('3', '5', '5')], ['3', '-5', '5'], 2),  # 빠뜨린 부호는 다시 묻지 않고 고친다
    (COUNT, [None, None, None, None], [], 4), ('구하시오.', [], [], 0)])
def test_find_values(text, answers, expected, asked):
    """두 답이 같거나 계산으로 확인되면 바로 정하고, 갈리면 두 번 더 물어 많은 쪽을 고르고, 그래도 같으면 정하지 않는지 확인한다."""
    tell = Teller(*answers)
    assert find_values(text, tell) == expected and len(tell.asked) == asked
    assert [prompt for prompt, _ in tell.asked] == [FILL, FOLLOW, SETTLE, SETTLE][:asked]


def test_no_teller():
    """GPT를 쓸 수 없으면 값을 정하지 않는지 확인한다."""
    assert find_values(COUNT, None) == []


def test_misread_question():
    """문제의 수를 잘못 읽어(b=5를 b=500으로) 들어갈 값이 틀렸어도, 쓴 값들이 인쇄된 식과 맞으면 틀렸다고 하지 않는지 확인한다."""
    entries = [read('-2'), Entry('5', '5', frozenset({'5'}), False, True), read('3')]
    marks = [blank.mark for blank in mark_entries('a=-2, b=500, a+b\n구하시오.\na+b=(□)+□=□', ['-2', '500', '498'], entries)]
    assert marks == ['O', None, None]


def test_looks_like():
    """손으로 쓴 x가 2로 읽힌 것만 같은 것으로 보는지 확인한다."""
    assert looks_like('32', '3x') and not looks_like('33', '3x') and not looks_like('2', 'x') and not looks_like('32', '35')


def read(seen, alone=None, others=(), hidden=False, full=False):
    """칸 하나를 읽은 것이다. alone을 주지 않으면 두 가지로 똑같이 읽힌 것이다."""
    alone = seen if alone is None else alone
    return Entry(seen, None if alone == '?' else alone, frozenset({value for value in (seen, alone, *others) if value and value != '?'}), hidden, full)


@pytest.mark.parametrize('text,rights,entries,marks', [
    (COUNT, ['3', '2', '12'], [read('3'), read('2'), read('12')], ['O'] * 3), (COUNT, ['3', '2', '12'], [read('3'), EMPTY, read('6')], ['O', '', 'X']),
    (COUNT, ['3', '2', '12'], [read('2'), read('3'), read('12')], [None, None, 'O']),  # 곱하는 차례를 바꿔 쓴 것이다
    ('3x+2x=□', ['5x'], [read('5')], ['X']), ('3x+2x=□', ['5x'], [read('6x')], ['X']), ('3x+2x=□', ['5x'], [read('60')], [None]), ('□=2', ['3'], [read('2x')], [None]), ('x/4+x/6=5, 3x+2x=□, x=□', ['5x', '12'], [read('60'), read('12')], ['O', 'O']),
    ('a=□', ['6'], [read('8', '?')], [None]), ('a=□', ['6'], [read('6', '8')], ['O']), ('a=□', ['6'], [read('8', '6')], [None]), ('a=□', ['6'], [read('8', others=('6',))], [None]),
    ('a=□', ['12'], [read('12', '2')], ['O']), ('a=□', ['2'], [read('12', '2')], [None]),  # 1이 테두리와 함께 지워진 2는 믿지 않는다
    ('a=□', ['-3'], [read('3')], ['X']), ('a=□', ['-3'], [read('3', hidden=True)], [None]), ('a=□', ['3'], [read('-3', hidden=True)], [None]),
    ('a=□', ['-40'], [read('-4')], ['X']), ('a=□', ['-40'], [read('-4', full=True)], [None]), ('a=□', ['-40'], [read('-5', full=True)], ['X']),
    ('72=2^□×9', ['3'], [read('23')], ['X']), ('72=2^□×9', ['3'], [read('23', hidden=True)], [None]), ('a=□', ['7'], [read('70', full=True)], [None]),  # 앞이나 뒤에 인쇄된 글자가 함께 읽혔을 수 있다
    ('2×(□)=-2', ['-1'], [read('-6')], ['X']), ('2×(□)=-2', ['-1'], [read('-6', full=True)], [None]), ('2×(□)=-4', ['-2'], [read('-6', full=True)], ['X']), ('a=□', ['12'], [read('42', hidden=True)], [None]),  # 옆 글자에 닿은 1이다
    ('a=□', ['1326'], [read('32', hidden=True, full=True)], [None]), ('a=□', ['1326'], [read('32', full=True)], ['X']),  # 앞뒤가 모두 가려졌다
    ('a=□', ['-5/2'], [read('5')], [None]), ('a=□', ['-5/2'], [read('5/3')], ['X']), ('5-□=2', ['3'], [read('-3')], [None]), ('5+□=2', ['-3'], [read('3')], ['X']),
    ('방정식 □', ['2x+5=3x'], [read('2x+5=3x')], ['O']), ('어떤 수의 3배: □', ['3x'], [read('32')], ['O']),
    (WORDS, ['교환'], [read('교환')], ['O']), (WORDS, ['교환'], [read('결합')], ['X']), (WORDS, ['교환'], [read('고환')], [None]), (WORDS, ['교환'], [read('7')], [None]),
    ('a=□', ['4'], [read('하')], [None]), ('절댓값이 7인 수는 □, □이다.', ['7', '-7'], [read('-7'), read('7')], ['O', 'O']),
    ('절댓값이 7인 수는 □, □이다.', ['7', '-7'], [read('7'), read('7')], ['O', 'X']), ('12=□×□', ['3', '4'], [read('2'), read('6')], [None, None])])
def test_mark_entries(text, rights, entries, marks):
    """맞음은 한 가지로만 읽혀도, 틀림은 두 가지로 똑같이 읽히고 잘못 읽었을 까닭이 없을 때만 정하는지 확인한다."""
    assert [blank.mark for blank in mark_entries(text, rights, entries)] == marks
