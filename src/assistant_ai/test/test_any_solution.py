"""처음 보는 문제는 따로 물은 답이 모두 같을 때만 풀이를 내는지 확인한다. 인터넷을 쓰지 않는다. 문제는 시험용으로 지은 것이다."""
import pytest

from assistant_ai import any_solution
from assistant_ai.any_solution import AGAIN, CHECK, COUNT, EXPLAIN, SIMPLE, clean_words, is_sound, join_sentences, make_any_solution
from assistant_ai.story import Teller

ASK = '18과 24의 최대공약수를 구하시오.'


def answer(*values, work='', can=True, choice=0, **more):
    """GPT가 돌려줄 답을 만든다."""
    return {'work': work, 'can': can, 'choice': choice, 'answers': [{'name': '', 'value': value} for value in values], **more}


def explain(*values, board=(), step='두 수를 소인수분해합니다.', **more):
    """풀이까지 있는 답을 만든다."""
    return answer(*values, step1=step, step2='', step3='', step4='', board=list(board), **more)


def ask(told, text=ASK):
    """지시문마다 정해 둔 답을 돌려주는 Teller로 풀고 (풀이, 물은 지시문들)을 반환한다."""
    asked = []

    def send(prompt, sent):
        """물은 지시문을 적고 답을 돌려준다. 정답을 알려 주고 다시 물은 것은 'again'이다."""
        asked.append(prompt)
        return told['again'] if '검토를 마친 정답' in sent else told[prompt]

    return make_any_solution(text, Teller('', 1, send=send)), asked


def test_agreed():
    """셋의 답이 같으면 더 묻지 않고, 해설 끝에 답을 붙이고 맞는 식만 보드에 쓰는지 확인한다."""
    solution, asked = ask({EXPLAIN: explain('6', board=['18=2×3^2', '24=2×3', '최대공약수 6']), CHECK: answer('6'), COUNT: answer('6')})
    assert solution.answer == '6' and solution.steps == ['두 수를 소인수분해합니다.', '따라서 답은 6입니다.']
    assert solution.lines == ['18=2×3^2'] and sorted(asked) == sorted([EXPLAIN, CHECK, COUNT])


def test_different():
    """하나라도 다르면 다수가 같아도 풀이를 내지 않는지 확인한다."""
    assert ask({EXPLAIN: explain('6'), CHECK: answer('6'), COUNT: answer('72')})[0] is None


def test_wrong_work():
    """계산이 틀린 풀이는 빼고 둘에게 더 물으며, 답을 정하면 풀이를 다시 쓰게 하는지 확인한다."""
    told = {EXPLAIN: explain('72', work='-2^4=16이다'), CHECK: answer('6'), COUNT: answer('6'), AGAIN: answer('6'), SIMPLE: answer('6'), 'again': explain('6')}
    solution, asked = ask(told)
    assert solution.answer == '6' and len(asked) == 6
    assert ask({**told, 'again': explain('72')})[0] is None and ask({**told, SIMPLE: answer('3')})[0] is None


@pytest.mark.parametrize('text', ['오른쪽 그림에서 두 점 사이의 거리를 구하시오.', '다음 표는 점수를 나타낸 것이다. 평균을 구하시오.', '3x+5', '',
                                  '어떤 수 x의 3배는 12와 같다', '3x+5 (안내문을 알 수 없음)', '4는 짝수이다 (○, ×로 답하기)'])
def test_refuse_figure(text):
    """그림이나 표를 봐야 하거나 무엇을 묻는지 모르면 묻지도 않는지 확인한다."""
    assert ask({}, text) == (None, [])


def test_cannot():
    """하나라도 풀 수 없다고 하거나 통신이 안 되면 풀이를 내지 않는지 확인한다."""
    assert ask({EXPLAIN: explain('6'), CHECK: answer('6'), COUNT: answer(can=False)})[0] is None
    assert ask({EXPLAIN: explain('6'), CHECK: answer('6')})[0] is None and make_any_solution(ASK, None) is None


def test_choice():
    """객관식은 번호로 답하고, 선택지가 없는데 번호를 고르면 버리는지 확인한다."""
    told = {EXPLAIN: explain('2', choice=2), CHECK: answer('2', choice=2), COUNT: answer('둘', choice=2)}
    solution, _ = ask(told, '다음 중 가장 작은 소수는?\n①1\n②2\n③3\n④4\n⑤5')
    assert solution.answer == '②' and solution.steps[-1] == '따라서 답은 2번입니다.' and ask(told)[0] is None


@pytest.mark.parametrize('work,sound', [
    ('⑤ -2^4 = 16', False), ('x = 5 - 3 = 3', False), ('24×4 + 1 = 97  6. 다음', True), ('25 ÷ 4 = 6 나머지 1', True), ('-7/3=-2.33', True),
    ('n+1 = 97', True), ('1,200÷3 = 400', True), ('④ 36=2^3×3^2는 틀렸다', True)])
def test_is_sound(work, sound):
    """수의 계산이 틀린 풀이만 거르고, 어림한 값, 나머지, 문제에 적힌 등식은 거르지 않는지 확인한다."""
    assert is_sound({'work': work}, '④36=2^3×3^2') == sound


def test_words():
    """소리로 읽기 어려운 기호를 말로 바꾸고, 한 칸의 여러 문장을 하나로 잇는지 확인한다."""
    assert clean_words('①은 -2<=x<3입니다.') == '1번은 x는 -2 이상 3 미만입니다.' and clean_words('|-5|, (x+1)/4, 3cm²') == '-5의 절댓값, (x+1)÷4, 3제곱센티미터'
    assert join_sentences('1번은 -8입니다. 0은 아닙니다. 수를 셉니다. 답이 있습니다. 비교합니다.') == '1번은 -8이고, 0은 아니고, 수를 세고, 답이 있고, 비교합니다.'
    assert any_solution.LEAST_SAME == 3
