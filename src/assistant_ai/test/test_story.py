"""문장 문제를 푸는 Teller를 인터넷 없이 확인한다. GPT의 답은 정해 둔 가짜다."""
from http.client import IncompleteRead

import pytest

from assistant_ai.story import ANSWER, EQUATE, WRITE, Teller, find_key, lift_letter, solve_equation

EQUATED = {'x_means': '오리의 수(마리)', 'quantities': '오리 x마리, 염소 (10-x)마리', 'equation': '2x+4*(10−x)=28',
           'answers': [{'name': '오리', 'value': 'x'}, {'name': '염소', 'value': '10-x'}]}
ANSWERED = {'steps': '', 'answers': [{'name': '오리', 'value': '6'}, {'name': '염소', 'value': '4'}]}


def make_teller(equated=EQUATED, answered=ANSWERED, written=None):
    """지시문마다 정해 둔 답을 주는 Teller와 물은 기록을 만든다. 답이 예외면 그 예외를 낸다."""
    asked, replies = [], {EQUATE: equated, ANSWER: answered, WRITE: written}

    def send(prompt, text):
        """물은 것을 남기고 정해 둔 답을 준다."""
        asked.append((prompt, text))
        if isinstance(replies[prompt], Exception):
            raise replies[prompt]
        return replies[prompt]
    return Teller('시험', 1, send=send), asked


def test_solve():
    """세운 식을 직접 계산한 답과 GPT가 구한 답이 같을 때만 쓰고, 같은 문제는 다시 묻지 않는지 확인한다."""
    teller, asked = make_teller()
    assert teller.solve('문제') == [('오리', 6), ('염소', 4)] == teller.solve('문제') and len(asked) == 2
    assert make_teller(answered={'steps': '', 'answers': [{'name': '오리', 'value': '5'}, {'name': '염소', 'value': '5'}]})[0].solve('문제') is None


@pytest.mark.parametrize('answers, same', [
    ((('염소', '4'), ('오리', '6')), True), ((('오리의 수', '6'), ('염소의 수', '4')), True), ((('첫째', '6'), ('둘째', '4')), True),
    ((('오리', '4'), ('염소', '6')), False), ((('염소', '4'),), False)])
def test_same_names(answers, same):
    """순서나 이름의 표현이 달라도 같은 답으로 보고, 이름을 서로 바꿔 답하거나 하나가 빠지면 정하지 않는지 확인한다."""
    told = make_teller(answered={'steps': '', 'answers': [{'name': name, 'value': value} for name, value in answers]})[0].solve('문제')
    assert told == ([('오리', 6), ('염소', 4)] if same else None)


@pytest.mark.parametrize('equated', [
    {**EQUATED, 'equation': 'x+(10-x)=10'}, {**EQUATED, 'equation': '두 배'}, {**EQUATED, 'answers': []}, {}, {**EQUATED, 'answers': [{'name': '오리', 'value': 'y'}]}])
def test_broken_reply(equated):
    """늘 참인 식, 읽을 수 없는 식, 빠진 값처럼 쓸 수 없는 답이면 정하지 않는지 확인한다."""
    assert make_teller(equated, {'steps': '', 'answers': []} if equated.get('answers') == [] else ANSWERED)[0].solve('문제') is None


@pytest.mark.parametrize('error', [OSError('연결 안 됨'), TimeoutError('늦음'), IncompleteRead(b'')])
def test_no_internet(error):
    """통신이 안 되거나 도중에 끊기면 이유를 남기고 None이며, 다음에는 다시 묻는지 확인한다."""
    teller, asked = make_teller(error)
    assert teller.solve('문제') is None and type(error).__name__ in teller.error
    teller.solve('문제')
    assert [prompt for prompt, _ in asked].count(EQUATE) == 2 and [prompt for prompt, _ in asked].count(ANSWER) == 1


def test_no_key(monkeypatch):
    """키가 없으면 만들지 않고 바로 알리는지 확인한다."""
    monkeypatch.delenv('OPENAI_API_KEY', raising=False)
    with pytest.raises(ValueError):
        Teller('시험', 1)


@pytest.mark.parametrize('line', ['OPENAI_API_KEY=sk-ab_12', 'export OPENAI_API_KEY="sk-ab_12"', "# 키\nA=1\nOPENAI_API_KEY='sk-ab_12'  # 채점\nB=2"])
def test_find_key(monkeypatch, tmp_path, line):
    """환경 변수에 키가 없으면 .env에서 찾고, 환경 변수가 있으면 그것을 쓰며, 둘 다 없으면 빈 글인지 확인한다."""
    path = tmp_path / '.env'
    monkeypatch.delenv('OPENAI_API_KEY', raising=False)
    assert find_key(path) == ''
    path.write_text('#OPENAI_API_KEY=old\n', encoding='utf-8')
    assert find_key(path) == ''
    path.write_text(line + '\n', encoding='utf-8')
    assert find_key(path) == 'sk-ab_12'
    monkeypatch.setenv('OPENAI_API_KEY', '시험용')
    assert find_key(path) == '시험용'


def test_write():
    """문장 수와 같은 등식만 받고, 번호를 붙여 한 번에 묻는지 확인한다."""
    teller, asked = make_teller(written={'equations': [{'thought': '', 'equation': '3·x = 6'}, {'thought': '', 'equation': 'x+2=5'}]})
    assert teller.write(['x의 3배는 6이다.', 'x보다 2만큼 큰 수는 5이다.']) == ['3×x=6', 'x+2=5']
    assert asked == [(WRITE, '1. x의 3배는 6이다.\n2. x보다 2만큼 큰 수는 5이다.')] and teller.write(['하나']) is None


def test_letter_below():
    """x가 분모에 있는 식도 풀고, 방정식이 여러 개면 해가 같을 때만 받는지 확인한다."""
    assert lift_letter('12/x=3') == '12=(3)(x)' and lift_letter('x/2=3') == 'x/2=3'
    one = {'answers': [{'name': '', 'value': 'x'}]}
    assert solve_equation({'equation': '40/(500-x)=0.1', **one}) == [('', 100)] and solve_equation({'equation': '2x=4, x+1=3', **one}) == [('', 2)]
    with pytest.raises(ValueError):
        solve_equation({'equation': '2x=4, x=3', **one})
