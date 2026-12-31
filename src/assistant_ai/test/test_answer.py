"""읽은 글을 문제와 풀이로 나누고 최종 답을 찾는 계산을 확인한다. 글은 130·131쪽 로봇 사진을 읽은 것이다."""
import pytest

from assistant_ai.answer import find_answer
from assistant_ai.ocr import is_looping

ASK = '일차방정식 5x+2a=2x-5의 해가 x=1일 때,\n상수 a의 값을 구하시오.'


@pytest.mark.parametrize('text,problem,answer', [
    ('2x-11=4x+1\nx=-6', '2x-11=4x+1', '-6'), ('(x+2)/4=(2x+3)/5\n\nx=-2/3', '(x+2)/4=(2x+3)/5', '-2/3'),
    ('x+5=3-8x(0)', 'x+5=3-8x', 'O'), ('-3(4-x)=3x-12(×)', '-3(4-x)=3x-12', 'X'),
    ('a=b이면 a+7=b+7이다.', 'a=b이면 a+7=b+7이다.', ''), (ASK, ASK, ''), (ASK + '\nx=1\na=-4\n5+2a=-3\n2a=-8', ASK, '-4'),
    ('3x-1=x+9, 2x+a=4x-6\n2x=10\nx=5\n10+a=14\na=4', '3x-1=x+9, 2x+a=4x-6', '4'),
    ('비례식 (5x-1):3=(3x+1):2를 만족시키는\nx의 값을 구하시오.\nx=5', '비례식 (5x-1):3=(3x+1):2를 만족시키는\nx의 값을 구하시오.', '5'),
    ('어떤 수 x의 4배에서 5를 뺀 값은\n7과 같다.', '어떤 수 x의 4배에서 5를 뺀 값은\n7과 같다.', '')])
def test_find_answer(text, problem, answer):
    """문제와 답을 나누고, 구하는 문자의 값만 답으로 보는지 확인한다."""
    assert find_answer(text) == (problem, answer)


@pytest.mark.parametrize('text', [
    '2x-11=4x+1\n24--8', '2x-11=4x+1\nx=-6\nx=3', '2(x-5)=5, (4+a)x=3\n5x=15\nx=3\n3a=-6',
    ASK + '\n-2x+1=9에 x=2를 대입하면\na=7', 'x-2=3x+4, x-a=4\n①x-2=3x+4를 풀면\n②a=7', '옳은 것은?\n①1\n②2\n③3\n④4\n⑤5'])
def test_unknown_answer(text):
    """답이 없거나 여럿이거나 빈칸을 채우는 문제면 안 풂('')이 아니라 정할 수 없음(None)인지 확인한다."""
    assert find_answer(text)[1] is None


def test_looping():
    """같은 줄의 반복만 찾고, 밑줄이나 짧은 반복은 정상으로 보는지 확인한다."""
    line = [5, 6, 7, 8, 9]
    assert is_looping([1, 2, 3] + line * 4)
    assert not is_looping([1, 2, 3] + line * 3) and not is_looping([4] * 40) and not is_looping(list(range(60)))
