"""문제와 학생 풀이에 맞는 힌트를 고르고, 답을 말하지 않고, 모르면 비우는지 확인한다."""
import re
from pathlib import Path

import pytest

from assistant_ai.equation import INVERSE, SIMPLIFY
from assistant_ai.hint import CONSTANTS, MARKS, STEPS, Hint, make_hint
from assistant_ai.notice import KINDS
from assistant_ai.reading import add_particle, to_speech
from assistant_ai.vote import UNREAD, Reading

ASK = '일차방정식 {}의 해가 x={}일 때, 상수 {}의 값을 구하시오.'
PAIR = '2x+3=x-7,ax-5=5'
DOCS = Path(__file__).resolve().parents[3] / 'docs/ros2_interfaces.md'
PROBLEMS = [
    '2x-11=4x+1', '3x=12', '5(x+4)=2x-1', '0.05x-0.4=0.2x+1.1', '(2/5)x-1=(1/3)x', '(x+2)/4=(2x+3)/5', '0.3x-4/5=(1/2)x+0.6', '(1/4)(x-4)=0.4x+0.5',
    '비례식 (5x-1):3=(3x+1):2를 만족시키는\nx의 값을 구하시오.', ASK.format('m(x+2)-3x=-2x+7', 3, 'm'), PAIR, '(-3)^2×4+(-28)÷7', '5-7+3']


def hint(text, state='BLANK', *lines, reason='', kind=''):
    """사진 세 장이 lines를 똑같이 읽었을 때의 힌트를 만든다."""
    return make_hint(Reading(text, '', reason, (), ['\n'.join(lines)] * 3), state, kind)


@pytest.mark.parametrize('text,first,second', [
    ('2x-11=4x+1', '이항, 곧 등호 반대쪽으로', '양변을 x 앞의 수로'), ('5(x+4)=2x-1', '분배법칙에 따라', '그다음 이항해서 x는 왼쪽'),
    ('0.05x-0.4=0.2x+1.1', '양변에 100을 곱하면 소수가', '그다음 이항해서'), ('(2/5)x-1=(1/3)x', '최소공배수인 15를 곱하면', '그다음 이항해서'),
    ('0.3x-4/5=(1/2)x+0.6', '소수를 분수로 바꾸고, 양변에 분모의 최소공배수인 10을', '그다음 이항해서'), (PROBLEMS[8], '바깥쪽 두 항의 곱과', '두 곱을 등호로 이어'),
    (PROBLEMS[9], 'x 자리에 3을 넣어요', 'm은 왼쪽'), (PAIR, 'x만 있는 방정식을 먼저', '그다음 구한 x의 값을 다른 방정식에'), (PROBLEMS[11], '거듭제곱을 먼저', '맨 나중에')])
def test_start(text, first, second):
    """안 푼 문제에는 핵심 개념을 먼저, 이어서 필요한 일을 두 문장으로 말하는지 확인한다."""
    one, two = hint(text).text.split('. ')
    assert first in one and second in two


@pytest.mark.parametrize('text,lines,done,then', [
    (PAIR, ['x=-10', '-10a-5=5'], 'x의 값을 다른 방정식에 넣은 것까지', '이항해서 a는 왼쪽, 숫자는 오른쪽으로 모으고, 양변을 a 앞의 수로'),
    (PAIR, ['x=-10'], 'x의 값을 구한 것까지', '구한 x의 값을 다른 방정식에 넣고'), ('5(x+4)=2x-1', ['5x+20=2x-1'], '괄호를 푼 것까지', '이항해서 x는'),
    ('5(x+4)=2x-1', ['5x+20=2x-1', '3x=-21'], '항을 옮긴 것까지', '양변을 x 앞의 수로 나눠'),
    ('(x+2)/4=(2x+3)/5', ['5(x+2)=4(2x+3)'], '분수를 없앤 것까지', '분배법칙으로 괄호를 풀고, 이항해서')])
def test_partly(text, lines, done, then):
    """풀다 만 문제에는 맞게 푼 곳과 다음에 필요한 개념을 말하고, 틀린 문제에는 거기서부터 다시 하라고 말하는지 확인한다."""
    unfinished, wrong = hint(text, 'UNCERTAIN', *lines, reason=UNREAD), hint(text, 'INCORRECT', *lines, 'x=999')
    assert unfinished.partly and unfinished.text.startswith(f'{done} 맞았어요. 이제 ') and then in unfinished.text
    assert wrong.text.startswith(f'{done} 맞았어요. 거기서부터 다시 ') and then in wrong.text and wrong.lines == (*lines, 'x=999')


def test_causes():
    """남은 일이 하나일 때만 틀린 원인을 적고, 안 푼 문제에는 적지 않는지 확인한다."""
    made = hint('5(x+4)=2x-1', 'INCORRECT', '3x=-21')
    assert (made.concepts[0], made.causes) == ('solve_complex', ('solve_equation',))  # 대표 개념을 맨 앞에 두어도 원인은 남은 일의 개념이다
    assert hint('5(x+4)=2x-1', 'INCORRECT', '5x+20=2x-1').causes == hint('5(x+4)=2x-1', 'INCORRECT').causes == ()
    assert hint('5(x+4)=2x-1', 'UNCERTAIN', '3x=-21', reason=UNREAD).causes == ()


def test_wrong_line_is_not_blamed():
    """틀린 줄만 읽혔으면 글씨를 잘못 읽은 것일 수 있으므로 처음 개념부터 말하는지 확인한다."""
    assert hint('5(x+4)=2x-1', 'INCORRECT', '5x+4=2x-1').text == hint('5(x+4)=2x-1').text


@pytest.mark.parametrize('kind', [*KINDS.values(), INVERSE])
def test_marks(kind):
    """○×문제와 역수 문제에는 안내문이 묻는 개념을 말하는지 확인한다."""
    made = hint('x+5=3-8x', kind=kind)
    assert made.text == MARKS[kind][1] and made.concepts and hint('x+5=3-8x', 'CORRECT', kind=kind).text == ''


def test_constants():
    """항등식이 되게 하는 상수를 구하는 문제에는 양변을 비교하라고 말하는지 확인한다."""
    made = hint('ax-9=3x-b')
    assert made.text == CONSTANTS[1] and made.concepts == CONSTANTS[0] and hint('ax-9=3x-b', 'CORRECT').text == ''


def test_correct_has_concepts_only():
    """맞은 문제에는 힌트 없이 개념만 남기는지 확인한다."""
    made = hint('2x-11=4x+1', 'CORRECT', 'x=-6')
    assert made == Hint('', ('solve_equation', 'transpose'), (), ('x=-6',))


@pytest.mark.parametrize('text,kind,first', [
    # 교재에서 그 문제를 실은 묶음의 제목과 같은 개념이다
    ('(+15)-(+9)', '', 'subtract'), ('(-8)+5', '', 'add'), ('5-7+3', '', 'subtract'), ('-2보다 5만큼 큰 수', '', 'add'), ('-2보다 5만큼 작은 수', '', 'subtract'),
    ('(-2)^3×5', '', 'signed_power'), ('(-2/3)÷(4/9)×(-2)^2', '', 'divide'), ('(-2)^2×5+(-36)÷9', '', 'mixed_calculation'),
    ('(8x-12)÷4', SIMPLIFY, 'expression_multiply'), ('-2(3x-1)', SIMPLIFY, 'expression_multiply'), ('(3x+4)+(5x-9)', SIMPLIFY, 'expression_add'), ('3x+5-2x', SIMPLIFY, 'like_terms'),
    ('x+9=-2', '', 'transpose'), ('2x-11=4x+1', '', 'solve_equation'), ('5(x+4)=2x-1', '', 'solve_complex'), ('(x-5)+3=2x', '', 'solve_complex'), ('0.5x+3=0.2x', '', 'solve_complex'),
    ('(3/5)x-2=(1/4)x', '', 'solve_complex'), (PROBLEMS[8], '', 'solve_complex'), ('2:3=x:6', '', 'solve_equation'), (PROBLEMS[9], '', 'equation_meaning'), (PAIR, '', 'equation_meaning')])
def test_main_concept_first(text, kind, first):
    """그 문제의 대표 개념이 맨 앞에 있고, 같은 개념이 두 번 들어가지 않는지 확인한다."""
    for state in ('BLANK', 'CORRECT', 'INCORRECT'):
        concepts = hint(text, state, kind=kind).concepts
        assert concepts[0] == first and len(set(concepts)) == len(concepts)


def test_no_bracket_left():
    """분모를 곱하면 앞의 수가 없어지는 괄호에는 분배법칙을 말하지 않고, 남는 괄호에는 말하는지 확인한다."""
    assert 'distributive' not in hint('(x-4)/3=-2').concepts and '분배법칙' not in hint('(x-4)/3=-2').text
    assert 'distributive' in hint('(x+3)/4=(2x+1)/5').concepts and '분배법칙' in hint('(x+3)/4=(2x+1)/5').text


@pytest.mark.parametrize('text,reason', [
    ('2x-11=4x+1', '사진마다 다르게 읽힘'), ('', ''), ('x^2=4', ''), ('3x+5', ''), ('어떤 수 x의 4배에서 5를 뺀 값은\n7과 같다.', ''), ('ax-9=bx-c', ''), ('3', ''), ('4÷0', ''),
    ('x+1/0=3', ''), ('(3x+2)-□=', ''), ('(-2)^123456789×3', '')])  # 하나라도 예외를 내거나 끝나지 않으면 그 쪽의 채점이 모두 사라진다
def test_unknown(text, reason):
    """글을 믿을 수 없거나 모르는 꼴이면 힌트를 지어내지 않는지 확인한다."""
    assert hint(text, reason=reason) == Hint()


def test_concepts_are_registered():
    """쓰는 개념 ID가 모두 팀 문서의 목록에 있는지 확인한다."""
    known = set(re.findall('`([a-z_]+)`', DOCS.read_text().split('## 6. 개념 ID')[1]))
    used = {concept for step in STEPS.values() for concept in step.concepts} | {concept for concepts, _ in [*MARKS.values(), CONSTANTS] for concept in concepts}
    assert used | {concept for text in PROBLEMS for concept in hint(text).concepts} <= known


@pytest.mark.parametrize('text', PROBLEMS)
def test_speakable(text):
    """힌트가 두 문장을 넘지 않고, 음성으로 읽을 때 채우지 못한 자리나 기호가 남지 않는지 확인한다."""
    made = hint(text).text
    assert made.count('.') <= 2 and not re.search(r'[{}\d=()]', to_speech(made))


def test_particle():
    """소리 내어 읽은 끝소리에 맞는 조사를 붙이는지 확인한다."""
    assert [add_particle(word, '을', '를') for word in ('10', '15', '-2/3', '0.5', 'x', 'm')] == ['10을', '15를', '-2/3를', '0.5를', 'x를', 'm을']
