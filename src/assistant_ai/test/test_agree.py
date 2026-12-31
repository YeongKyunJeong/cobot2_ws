"""여러 방법으로 따로 구한 답을 모아 하나로 정하는 규칙을 확인한다. 인터넷을 쓰지 않는다. 문제는 시험용으로 지은 것이다."""
import pytest

from assistant_ai.agree import AGAIN, CHECK, COUNT, JUDGE, PROGRAM, SEARCH, SIMPLE, clarify, find_answer, fit_question, is_asked, is_sound, lift_y, read_vote
from assistant_ai.story import Teller

ASK = '6으로 나누어도 9로 나누어도 나머지가 5인 자연수 가운데 가장 작은 두 자리의 수를 구하시오.'
CHOICES = '다음 중 가장 작은 소수는?\n①1\n②2\n③3\n④4\n⑤5'


def answer(*values, work='', can=True, choice=0):
    """말로 푼 GPT의 답을 만든다."""
    return {'work': work, 'can': can, 'choice': choice, 'answers': [{'name': '', 'value': value} for value in values]}


def code(text, can=True):
    """코드로 푼 GPT의 답을 만든다."""
    return {'plan': '', 'can': can, 'code': text}


def ask(told, text=ASK):
    """지시문마다 정해 둔 답을 돌려주는 Teller로 정답을 정하고 (정한 답의 값, 물은 지시문의 수)를 반환한다. 없는 지시문은 통신이 안 된 것으로 본다."""
    asked = []

    def send(prompt, sent):
        """물은 지시문을 적고 답을 돌려준다."""
        asked.append(prompt)
        return told[prompt]

    agreed = find_answer(text, Teller('', 1, send=send))
    return agreed and (agreed.told['choice'] or [one['value'] for one in agreed.told['answers']]), len(asked)


def test_same_at_once():
    """말로 푼 답 둘과 코드의 답이 모두 같으면 더 묻지 않는지 확인한다."""
    assert ask({CHECK: answer('23'), COUNT: answer('23'), PROGRAM: code('answer = 23')}) == (['23'], 3)


def test_code_corrects():
    """말로 푼 답이 틀려도 코드로 구한 답과 심판이 맞는 답을 고르게 하는지 확인한다. 코드의 답은 두 표다."""
    told = {CHECK: answer('5'), COUNT: answer('23'), PROGRAM: code('answer = next(n for n in range(10, 100) if n % 6 == 5 and n % 9 == 5)'),
            AGAIN: answer('5'), SIMPLE: answer('23'), SEARCH: code('answer = 23'), JUDGE: answer('23')}
    assert ask(told) == (['23'], 7)


def test_not_decided():
    """표가 갈려 가릴 수 없거나, 둘 넘게 풀 수 없다고 하거나, 답이 하나도 없으면 답을 지어내지 않는지 확인한다."""
    split = {CHECK: answer('5'), COUNT: answer('23'), PROGRAM: code('', False), AGAIN: answer('5'), SIMPLE: answer('23'), SEARCH: code('', False), JUDGE: answer('23')}
    assert ask(split) == (None, 7)
    assert ask({CHECK: answer(can=False), COUNT: answer(can=False), PROGRAM: code('answer = 1')}) == (None, 3) and ask({}) == (None, 3)


def test_figure():
    """그림이 나오는 문제는 모두가 같은 답을 낼 때만 답하는지 확인한다."""
    text = '오른쪽 그림과 같이 가로가 6, 세로가 4인 직사각형의 넓이를 구하시오.'
    agreed = {CHECK: answer('24'), COUNT: answer('24'), PROGRAM: code('answer = 24')}
    assert ask(agreed, text) == (['24'], 3)
    assert ask({**agreed, COUNT: answer(can=False)}, text) == ask({**agreed, COUNT: answer('20')}, text) == (None, 3)


def test_wrong_work():
    """풀이에 적힌 계산이 틀리면 답이 같아도 표로 치지 않는지 확인한다."""
    told = {CHECK: answer('16', work='-2^4 = 16'), COUNT: answer('16', work='-2^4 = 16'), PROGRAM: code('answer = -16'),
            AGAIN: answer('-16'), SIMPLE: answer('-16'), SEARCH: code('answer = -16'), JUDGE: answer('-16')}
    assert ask(told, '-2^4을 계산하시오.') == (['-16'], 7)


def test_wrong_board():
    """칠판에 쓴 식끼리 맞지 않는 답과, 구한 값이 선택지에 없는데 억지로 고른 답은 표로 치지 않는지 확인한다."""
    text, told = '방정식 3x+2=14를 푸시오.', {**answer('16/3', work='이항한다.'), 'board': ['3x+2=14', '3x=16', 'x=16/3']}
    assert read_vote(told, SIMPLE, text).weight == 0 and read_vote({**told, 'board': ['3x=16', 'x=16/3']}, SIMPLE, text).weight == 1
    forced = answer('-7/15', work='곱은 1/3이지만 선택지에 1/3은 없다. 가장 가까운 것을 고른다.')
    assert read_vote(forced, SIMPLE, text).weight == 0 and read_vote(answer('4', work='선택지에 4가 있다.'), SIMPLE, text).weight == 1


def test_choice():
    """객관식은 번호로 정하고, 번호가 없는 답은 버리는지 확인한다."""
    told = {CHECK: answer('2', choice=2), COUNT: answer('둘', choice=2), PROGRAM: code('checks = [False, True, True, False, True]\nchoice = checks.index(True) + 1\nanswer = choice')}
    assert ask(told, CHOICES) == (2, 3)
    assert ask({**told, PROGRAM: code('answer = 2'), AGAIN: answer('2'), SIMPLE: answer('2'), SEARCH: code('', False), JUDGE: answer('2', choice=2)}, CHOICES) == (2, 7)


@pytest.mark.parametrize('text,asked', [
    (ASK, True), ('두 수 가운데 큰 것은?', True), ('알맞은 수를 써넣어라.', True), ('-7 (다음 수의 절댓값을 구하시오)', True), ('3x+5x (간단히 하기)', True), ('3x+5', False), ('', False),
    ('어떤 수 x의 3배는 12와 같다', False), ('3x+5 (안내문을 알 수 없음)', False), ('4는 짝수이다 (○, ×로 답하기)', False)])
def test_is_asked(text, asked):
    """무엇을 묻는지 글에 있을 때만 묻는지 확인한다."""
    assert is_asked(text) == asked


@pytest.mark.parametrize('work,sound', [
    ('⑤ -2^4 = 16', False), ('x = 5 - 3 = 3', False), ('24×4 + 1 = 97  6. 다음', True), ('25 ÷ 4 = 6 나머지 1', True), ('-7/3=-2.33', True),
    ('n+1 = 97', True), ('1,200÷3 = 400', True), ('④ 36=2^3×3^2는 틀렸다', True), ('- 4=2^2', True), ('③ 5=6이 되어 거짓이다', True)])
def test_is_sound(work, sound):
    """수의 계산이 틀린 풀이만 거르고, 어림한 값, 나머지, 문제에 적힌 등식, 목록의 줄표, 거짓이라고 적은 줄은 거르지 않는지 확인한다."""
    assert is_sound({'work': work}, '④36=2^3×3^2') == sound


def test_words():
    """GPT가 거꾸로 읽는 말에 뜻을 덧붙이고, 물음에 맞지 않게 적은 답을 고치는지 확인한다."""
    assert '(10-(-3))' in clarify('10보다 -3만큼 작은 수를 구하시오.') and '공배수' in clarify('타일을 이어 붙여 정사각형을 만든다.') and clarify(ASK) == ASK
    assert [lift_y(value) for value in ('5x', '3x=2y', 'xy=36', 'y=2x+1')] == ['y=5x', 'y=(3/2)x', 'y=36/x', 'y=2x+1']
    assert fit_question(answer('5x'), 'x와 y 사이의 관계식을 구하시오.')['answers'][0]['value'] == 'y=5x'
    assert fit_question(answer('7시 12분'), '7시 몇 분에 다시 만나는지 구하시오.')['answers'][0]['value'] == '12분'
