"""읽은 글을 문제와 풀이로 나누고 최종 답을 찾는 계산을 확인한다. 글은 130·131쪽 로봇 사진을 읽은 것이다."""
import pytest

from assistant_ai.answer import find_answer, find_work, is_long
from assistant_ai.ocr import is_looping

ASK = '일차방정식 5x+2a=2x-5의 해가 x=1일 때,\n상수 a의 값을 구하시오.'


@pytest.mark.parametrize('text,problem,answer', [
    ('2x-11=4x+1\nx=-6', '2x-11=4x+1', '-6'), ('(x+2)/4=(2x+3)/5\n\nx=-2/3', '(x+2)/4=(2x+3)/5', '-2/3'),
    ('x+5=3-8x(0)', 'x+5=3-8x', 'O'), ('-3(4-x)=3x-12(×)', '-3(4-x)=3x-12', 'X'),
    ('a=b이면 a+7=b+7이다.', 'a=b이면 a+7=b+7이다.', ''), (ASK, ASK, ''), (ASK + '\nx=1\na=-4\n5+2a=-3\n2a=-8', ASK, '-4'),
    ('3x-1=x+9, 2x+a=4x-6\n2x=10\nx=5\n10+a=14\na=4', '3x-1=x+9, 2x+a=4x-6', '4'),
    ('비례식 (5x-1):3=(3x+1):2를 만족시키는\nx의 값을 구하시오.\nx=5', '비례식 (5x-1):3=(3x+1):2를 만족시키는\nx의 값을 구하시오.', '5'),
    ('어떤 수 x의 4배에서 5를 뺀 값은\n7과 같다.', '어떤 수 x의 4배에서 5를 뺀 값은\n7과 같다.', ''),
    ('(-3)+□=5', '(-3)+□=5', ''), ('2x+3=x-7, ax-5=5', '2x+3=x-7, ax-5=5', ''), ('(-8)÷4', '(-8)÷4', ''),  # 등호가 있어도 인쇄된 문제일 뿐이다
    # 답만 수로 썼거나, 손글씨 x가 2나 곱하기로 읽힌 것. 검산으로 쓴 '2=2'는 x=의 값이 따로 있으므로 답이 아니다
    ('2x-11=4x+1\n-6', '2x-11=4x+1', '-6'), ('2x-11=4x+1\n-2x=12\n2=-6', '2x-11=4x+1', '-6'), ('2x-11=4x+1\n×=-6', '2x-11=4x+1', '-6'), ('2x-11=4x+1\n2=120', '2x-11=4x+1', '120'), ('2x-11=4x+1\n-13/12', '2x-11=4x+1', '-13/12'),
    # 답 앞에 쓴 말, 마침표, 같은 값을 두 번 쓴 것
    ('2x-11=4x+1\n답:-6', '2x-11=4x+1', '-6'), ('2x-11=4x+1\n-2x=12\n따라서 x=-6', '2x-11=4x+1', '-6'), ('2x-11=4x+1\n∴x=-6.', '2x-11=4x+1', '-6'),
    ('2x-11=4x+1\nx=-12/2\nx=-6', '2x-11=4x+1', '-6'), ('2x-11=4x+1\nx=-12/2=-6', '2x-11=4x+1', '-12/2'),
    ('x+3=4x\nx=1\n4=4', 'x+3=4x', '1'), (ASK + '\n2a=-8\n-4', ASK, '-4')])
def test_find_answer(text, problem, answer):
    """문제와 답을 나누고, 구하는 문자의 값만 답으로 보는지 확인한다."""
    assert find_answer(text) == (problem, answer)


@pytest.mark.parametrize('text', [
    '2x-11=4x+1\n24--8', '2x-11=4x+1\nx=-6\nx=3', '2(x-5)=5, (4+a)x=3\n5x=15\nx=3\n3a=-6',
    '0.3(x+1)=3-0.6x2=9', '(-8)÷4=-2',  # 옆에 쓴 답이 식에 붙어 읽혔다
    ASK + '\n2=-4', '13+(-29-(-2)^2)÷7/3\n-1',  # 구하는 문자는 a인데 2로 읽혔다, 계산 문제의 답은 아직 읽지 않는다
    '0.3(x+1)=3-0.6x\n132',  # 지우지 못한 쪽 번호일 수 있다
    ASK + '\n-2x+1=9에 x=2를 대입하면\na=7', 'x-2=3x+4, x-a=4\n①x-2=3x+4를 풀면\n②a=7', '옳은 것은?\n①1\n②2\n③3\n④4\n⑤5'])
def test_unknown_answer(text):
    """답이 없거나 여럿이거나 빈칸을 채우는 문제면 안 풂('')이 아니라 정할 수 없음(None)인지 확인한다."""
    assert find_answer(text)[1] is None


def test_long():
    """문장 문제와 객관식만 답을 사진에서 따로 찾고, 문장 문제는 마지막 물음 뒤에 쓴 답을 찾는지 확인한다. 문제는 시험용으로 지은 것이다."""
    story = '어떤 수의 두 배에 7을 더한 수는 그 수의 세 배보다 4만큼 크다고 한다.\n(1) 어떤 수를 x라 할 때, 방정식을 세우시오.{}\n(2) 어떤 수를 구하시오.{}'
    asked = story.format('', '')
    assert is_long(asked) and is_long('해가 가장 큰 것은?\n①x=1\n②x=2\n③x=3\n④x=4\n⑤x=5') and not is_long(ASK) and not is_long('2x-11=4x+1')
    assert find_answer(asked) == (asked, '') and find_answer(story.format('\n2x+7=3x+4', '\nx=3')) == (asked, '3')
    assert find_answer(story.format('\n2x+7=3x+4', '')) == (asked, None)  # 식만 쓰고 답은 쓰지 않았다
    assert find_work(story.format('\n2x+7=3x+4', '\nx=3')) == ''


def test_looping():
    """같은 줄의 반복만 찾고, 밑줄이나 짧은 반복은 정상으로 보는지 확인한다."""
    line = [5, 6, 7, 8, 9]
    assert is_looping([1, 2, 3] + line * 4)
    assert not is_looping([1, 2, 3] + line * 3) and not is_looping([4] * 40) and not is_looping(list(range(60)))
