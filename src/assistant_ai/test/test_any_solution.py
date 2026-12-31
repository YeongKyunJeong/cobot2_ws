"""처음 보는 문제의 해설을 정한 정답에 맞게 만들고, 틀린 해설은 내보내지 않는지 확인한다. 인터넷을 쓰지 않는다. 문제는 시험용으로 지은 것이다."""
import pytest

from assistant_ai.agree import AGAIN, CHECK, COUNT, JUDGE, PROGRAM, SEARCH, SIMPLE
from assistant_ai.any_solution import CONFIRM, EXPLAIN, REVIEW, SHORT, clean_words, is_fine, join_sentences, make_any_solution, say_answer
from assistant_ai.story import Teller

ASK = '18과 24의 공약수 가운데 가장 큰 수를 구하시오.'
CLEAR = {'mine': '', 'checks': []}  # 검사자가 틀린 곳을 찾지 못했다


def answer(*values, work='', can=True, choice=0, **more):
    """GPT가 돌려줄 답을 만든다."""
    return {'work': work, 'can': can, 'choice': choice, 'answers': [{'name': '', 'value': value} for value in values], **more}


def explain(*values, board=(), step='두 수를 소인수분해해요.', **more):
    """해설까지 있는 답을 만든다."""
    return answer(*values, step1=step, step2='', step3='', step4='', board=list(board), **more)


def code(text):
    """코드로 푼 답을 만든다."""
    return {'plan': '', 'can': bool(text), 'code': text}


def slip(said, real):
    """검사자가 찾은 틀린 곳 하나를 만든다."""
    return {'mine': '', 'checks': [{'said': said, 'real': real, 'same': False}]}


def ask(told, text=ASK):
    """지시문마다 정해 둔 답을 돌려주는 Teller로 풀고 (풀이, 물은 지시문들)을 반환한다. 값이 목록이면 물을 때마다 차례로 돌려준다."""
    asked, left = [], {prompt: list(one) if isinstance(one, list) else one for prompt, one in told.items()}

    def send(prompt, sent):
        """물은 지시문을 적고 답을 돌려준다. 정답을 알려 주고 다시 쓰게 한 것은 'again'이다."""
        asked.append('again' if '검토를 마친 정답' in sent else prompt)
        one = left[asked[-1]]
        return one.pop(0) if isinstance(one, list) else one

    return make_any_solution(text, Teller('', 1, send=send)), asked


GOOD = {EXPLAIN: explain('6', board=['18=2×3^2', '24=2×3', '최대공약수 6']), CHECK: answer('6'), COUNT: answer('6'), PROGRAM: code('answer = 6'), REVIEW: CLEAR}


def test_agreed():
    """모두 같으면 더 묻지 않고, 해설 끝에 답을 붙이고 맞는 식만 보드에 쓰는지 확인한다."""
    solution, asked = ask(GOOD)
    assert solution.answer == '6' and solution.steps[0] == '두 수를 소인수분해해요.' and '답은 6' in solution.steps[-1] and len(solution.steps) == 2
    assert solution.lines == ['18=2×3^2', '6'] and sorted(asked) == sorted([EXPLAIN, CHECK, COUNT, PROGRAM, REVIEW])


def test_other_answer():
    """해설을 쓴 답이 정한 정답과 다르면 정답을 알려 주고 다시 쓰게 하는지 확인한다."""
    told = {**GOOD, EXPLAIN: explain('72', step='두 수를 곱해요.'), 'again': explain('6', step='공통인 소인수를 곱해요.'),
            AGAIN: answer('6'), SIMPLE: answer('6'), SEARCH: code('answer = 6'), JUDGE: answer('6')}
    solution, asked = ask(told)
    assert solution.answer == '6' and solution.steps[0] == '공통인 소인수를 곱해요.' and asked.count('again') == 1


def test_wrong_words():
    """답은 맞아도 해설에 틀린 말이 있으면 고쳐 쓰게 하고, 끝내 고쳐지지 않으면 답만 알려 주는지 확인한다."""
    fixed = explain('6', step='18은 2와 3의 제곱의 곱이에요.')
    solution, asked = ask({**GOOD, REVIEW: [slip('18은 2×3', '18은 2×3^2'), CLEAR], 'again': fixed})
    assert solution.steps[0] == '18은 2와 3의 제곱의 곱이에요.' and asked.count('again') == 1
    never = {**GOOD, REVIEW: slip('18은 2×3', '18은 2×3^2'), 'again': fixed, CONFIRM: {'checks': [{'sentence': 1, 'check': '', 'right': False}]}}
    solution, _ = ask(never)
    assert solution.steps[0] == SHORT and solution.answer == '6'
    solution, _ = ask({**never, CONFIRM: {'checks': [{'sentence': 1, 'check': '', 'right': True}]}})  # 다른 검사자는 모두 맞다고 했다
    assert solution.steps[0] == '18은 2와 3의 제곱의 곱이에요.'


def test_no_answer():
    """정답을 정하지 못하거나 물을 수 없거나 무엇을 묻는지 모르면 풀이를 내지 않는지 확인한다."""
    assert ask({})[0] is None and make_any_solution(ASK, None) is None
    for text in ('3x+5', '', '어떤 수 x의 3배는 12와 같다', '3x+5 (안내문을 알 수 없음)', '4는 짝수이다 (○, ×로 답하기)'):
        assert ask({}, text) == (None, [])


def test_choice():
    """객관식은 번호로 답하고 마지막 문장에서 번호를 말하는지 확인한다."""
    pick = 'checks = [False, True, True, False, True]\nchoice = checks.index(True) + 1\nanswer = choice'
    told = {EXPLAIN: explain('2', choice=2), CHECK: answer('2', choice=2), COUNT: answer('둘', choice=2), PROGRAM: code(pick), REVIEW: CLEAR}
    solution, _ = ask(told, '다음 중 가장 작은 소수는?\n①1\n②2\n③3\n④4\n⑤5')
    assert solution.answer == '②' and '답은 2번' in solution.steps[-1]


@pytest.mark.parametrize('said,real,fine', [
    ('-2^4은 -16이에요', '16', True), ('7-(-9)=16이에요', '16', True), ('4x+6=5x-3', '5x-3=4x+6', True), ('18=2×3', '18=2×3^2', False), ('그 수는 9예요', '3', False),
    ('8에서 -2를 빼면 10이 돼요.', '8에서 -2를 빼면 10이 된다', True), ('5x-1에서 -x+2를 빼면 6x-3이 돼요.', '5x-1에서 (-x+2)를 빼면 5x-1+x-2=6x-3이 돼요.', True),
    ('16과 30의 최대공약수는 5예요.', '15와 30의 최대공약수는 15예요.', False), ('16과 30의 최대공약수는 15예요.', '15와 30의 최대공약수는 15예요.', False),
    ('점 (-4, 7)을 지나니까 x에 -4, y에 5를 넣어요.', '점 (-4, 5)를 지나니까 x에 -4, y에 5를 넣어요.', False), ('6을 두 번 곱하면 25가 돼요.', '5를 두 번 곱하면 25가 돼요.', False),
    ('제3사분면은 x와 y가 모두 양수인 곳이에요.', '제3사분면은 x와 y가 모두 음수인 곳이에요.', False), ('a+b가 0보다 작으면 a와 b는 둘 다 음수예요.', 'a+b가 0보다 작으면 a와 b의 합이 음수예요.', False),
    ('x는 2이고 y는 5예요.', 'x는 5이고 y는 2예요.', False)])
def test_is_fine(said, real, fine):
    """검사자가 틀렸다고 해도 적힌 계산이 맞거나 같은 식이면 맞는 말로 보는지 확인한다."""
    assert is_fine(said, real) == fine


def test_keep_answer():
    """여러 방법으로 확인한 정답만 다른 값으로 바꾸라는 지적은 따르지 않고, 다른 수가 틀렸다는 지적은 따르는지 확인한다."""
    answers = ['-9/2']
    assert is_fine('절댓값이 큰 순서대로 두 번째는 -9/2예요.', '절댓값이 큰 순서대로 두 번째는 13/3이에요.', answers)
    assert not is_fine('절댓값이 큰 순서대로 두 번째는 13/3이에요.', '절댓값이 큰 순서대로 두 번째는 -9/2예요.', answers) and not is_fine('5에서 4를 빼면 -9/2예요.', '5에서 3을 빼면 2예요.', answers) and not is_fine('12는 2×3', '12는 2^2×3', ['6'])


def test_board():
    """칠판 식이 서로 맞지 않으면 정답을 알려 주고 다시 쓰게 하고, 끝까지 맞지 않으면 칠판 없이 말로만 설명하는지 확인한다."""
    text, wrong = '방정식 3x+2=14를 푸시오.', explain('4', board=['3x+2=14', '3x=16', 'x=4'], step='양변에서 2를 빼요.')
    told = {EXPLAIN: wrong, CHECK: answer('4'), COUNT: answer('4'), PROGRAM: code('answer = 4'), REVIEW: CLEAR, 'again': explain('4', board=['3x=12', 'x=4'], step='2를 이항해요.')}
    solution, asked = ask(told, text)
    assert solution.steps[0] == '2를 이항해요.' and solution.lines == ['3x=12', 'x=4'] and asked.count('again') == 1
    solution, asked = ask({**told, 'again': wrong}, text)
    assert solution.steps[0] == '양변에서 2를 빼요.' and solution.lines == ['4'] and asked.count('again') == 2


def test_say_answer():
    """고른 선택지의 값이 해설에 나오지 않았으면 번호 뒤에 값을 붙이는지 확인한다."""
    text, pick = '다음 중 정수는 모두 몇 개인가?\n①1개\n②2개\n③3개\n④4개\n⑤5개', {'choice': 3, 'answers': [{'name': '', 'value': '3개'}]}
    assert say_answer(pick, text, ['정수를 골라요.']) == '답은 3번, 3개' and say_answer(pick, text, ['정수는 3개예요.']) == '답은 3번'
    assert say_answer(pick, text.replace('3개', '정수는 유리수이다'), []) == '답은 3번'


def test_filler():
    """선택지에서 찾아보자고만 하는 마지막 문장은 빼는지 확인한다."""
    told = {**GOOD, EXPLAIN: {**GOOD[EXPLAIN], 'step2': '선택지에서 이 수와 같은 것을 찾아요.'}}
    assert len(ask(told)[0].steps) == 2 and '선택지' not in ' '.join(ask(told)[0].steps)


def test_words():
    """소리로 읽기 어려운 기호를 말로 바꾸고, 한 칸의 여러 문장을 하나로 잇는지 확인한다."""
    assert clean_words('①은 -2<=x<3이에요.') == '1번은 x는 -2 이상 3 미만이에요.' and clean_words('|-5|, (x+1)/4, 3cm²') == '-5의 절댓값, (x+1)÷4, 3제곱센티미터'
    assert clean_words('-2≤x예요.') == 'x는 -2 이상이에요.' and clean_words('x<-1/2이에요.') == 'x는 -1/2 미만이에요.' and clean_words('|-5|와 |3|를 비교해요.') == '-5의 절댓값과 3의 절댓값을 비교해요.'
    assert join_sentences('1번은 -8이에요. 0은 아니에요. 답이 있어요. 비교해요.') == '1번은 -8이고, 0은 아니고, 답이 있고, 비교해요.'
