"""등식의 성질을 이용한 단계를 고르는 문제를, 잘못 읽힌 기호 없이 자리만으로 푸는지 확인한다. 문제는 시험용으로 지은 것이다."""
import pytest

from assistant_ai.long_solution import make_long_solution
from assistant_ai.multiple import find_right
from assistant_ai.process import hide_labels, name_labels, show_labels

BODY = '다음은 방정식 2x+9=5x-3을 푸는 과정이다. (7)～(14) 중 등식의 성질 (a=b\n.이고 c\\neq0이면 a/c=b/c이다. 를 이용한 곳을 모두 고른 것은?\n'
LINES = '2x+9=5x-3\n2x-5x=-3-9\n-3x=-12\nx=4\n'
CHOICES = '①(7)②(4)③(14)④(7). (4)⑤(4), (4)'


def test_hide_labels():
    """사진마다 다르게 읽힌 기호와 꺾쇠가 같은 글이 되고, 다른 문제의 글은 바꾸지 않는지 확인한다."""
    other = BODY.replace('(14)', '(∅)').replace('(a=b\n.이고', 'r_(a)=b이고').replace('를 이용', 'j를 이용')
    assert hide_labels(BODY + LINES + CHOICES).replace(' ', '') == hide_labels(other + LINES + CHOICES.replace('(14)', '(9)')).replace(' ', '')
    assert hide_labels('(7)+(4)의 값은?\n①(7)②(4)') == '(7)+(4)의 값은?\n①(7)②(4)'


@pytest.mark.parametrize('body,lines,mark', [
    (BODY, LINES, '③'), (BODY, '2x+9=5x-3\n2x-5x=-3-9\n-3x=-12\n', None),  # 마지막 줄을 못 읽었다
    (BODY.replace('a/c=b/c', 'ac=bc').replace('2x+9=5x-3', 'x/2-1=3'), 'x/2-1=3\nx-2=6\nx=6+2\nx=8\n', '①')])
def test_find_right(body, lines, mark):
    """나누거나 곱한 단계의 번호를 고르고, 과정을 다 읽지 못했으면 고르지 않는지 확인한다."""
    text = hide_labels(body + lines + CHOICES)
    assert find_right(text) == mark
    assert (make_long_solution(text) or [None])[0] == mark


def test_explain():
    """풀이에서 단계마다 한 일을 (가), (나), (다)로 말하는지 확인한다."""
    solution = make_long_solution(hide_labels(BODY + LINES + CHOICES))
    assert '(다)는 양변을 -3으로 나눈 것입니다.' in solution.steps and solution.lines == ['-3x=-12', 'x=4']


def test_show_labels():
    """화면에 보일 물음에는 가린 기호 대신 책의 이름을 쓰고, 단계를 셀 수 없으면 짐작하지 않는지 확인한다."""
    question = hide_labels(BODY + LINES + CHOICES).split('①')[0]
    assert '(?)~(?) 중' in question and '(가)~(다) 중' in show_labels(question) and '?)' not in show_labels(question)
    assert show_labels('(?)~(?) 중 고른 것은?') == '(?)~(?) 중 고른 것은?'


@pytest.mark.parametrize('fronts', ['⑦⑧⑨⑩⑪', '①②③④⑤', '㉠㉡㉢㉣㉤', '     '])
def test_name_labels(fronts):
    """빈칸과 선택지의 기호가 어떻게 읽혀도 차례대로 이름을 붙이고, 수가 맞지 않거나 다른 물음이면 그대로 두는지 확인한다."""
    choices = ''.join(f'{mark}{front.strip()}: {words}\n' for mark, front, words in zip('①②③④⑤', fronts, ('결합', '+2', '교환', '-7', '-14')))
    body = '다음은 계산하는 과정이다. ⑦~⑩에 알맞은 것은?\n(+3)×(-2) 곱셈의 ⑦법칙\n=(②)×(+3) 곱셈의 ⑨법칙\n=(-2)×(①)\n=③\n'
    named = name_labels(body + choices)
    assert named == ('다음은 계산하는 과정이다. (ㄱ)~(ㅁ)에 알맞은 것은?\n(+3)×(-2) 곱셈의 (ㄱ)법칙\n=(ㄴ)×(+3) 곱셈의 (ㄷ)법칙\n=(-2)×(ㄹ)\n=(ㅁ)\n'
                     '①(ㄱ): 결합\n②(ㄴ): +2\n③(ㄷ): 교환\n④(ㄹ): -7\n⑤(ㅁ): -14')
    other = body.replace('=③\n', '') + choices
    assert name_labels(other) == other and name_labels('값은?\n①1②2③3④4⑤5') == '값은?\n①1②2③3④4⑤5'
