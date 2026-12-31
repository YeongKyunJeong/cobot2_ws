"""의도 분류, LLM 답의 변환, 풀이 결과의 정상·실패 입력을 검사한다."""
from pathlib import Path

import pytest
import yaml

from assistant_ai.equation import add_ask
from assistant_ai.intent import KEYWORDS as KEYS
from assistant_ai.intent import ask_number, ask_page, choose, find_number, find_page, interpret
from assistant_ai.llm import to_sentences
from assistant_ai.solver import introduce, solve

CONFIG = yaml.safe_load((Path(__file__).parents[1] / 'config/ai.yaml').read_text())
CONFIG = CONFIG['/**']['ros__parameters']
KEYWORDS = {key: CONFIG[key.lower() + '_keywords'] for key in KEYS}


@pytest.mark.parametrize('text,expected', [
    ('다 풀었어요.', ('GRADE', '', '')), ('왼쪽 다풀었어', ('GRADE', '', '')), ('오른쪽 다 풀었어요', ('GRADE', '', '')), ('다 풀었어', ('GRADE', '', '')), ('정리해주세요', ('CLEANUP', '', '')),
    ('3번 힌트 주세요', ('HINT', '', '3')), ('12번 풀어주세요', ('SOLVE', '', '12')),
    *((text, ('CLEANUP', '', '')) for text in ('정리해줘', '정리해 줘요.', '다 정리해주세요', '전부 다 정리해 줘')),
    *((text, ('SOLVE', '', '5')) for text in ('142쪽 5번 풀어 주세요', '142 페이지의 5번 풀어 주세요.', '142페이지에 있는 5번 문제 풀어줘', '왼쪽 페이지 5번 풀어 주세요', '오른쪽 5번 풀어줘')),
    ('141쪽, 13번 힌트 주세요', ('HINT', '', '13')), ('142쪽 다 풀었어요', ('UNKNOWN', '', '')), ('142쪽 정리해 주세요', ('UNKNOWN', '', '')),
    *((text, ('UNKNOWN', '', '')) for text in (
        '안녕', '채점해 주세요', '아직 다 풀었어요', '힌트 주세요', '번 힌트 주세요', '풀어주세요',
        '두 번 풀어주세요', '3번 풀이해 주세요', '끝났어요', '정리해 주세요 다 풀었어요')),
    ('수학 공부 준비해 줘', ('UNKNOWN', 'math', '')),
])
def test_interpret(text, expected):
    """대표 발화와 모호한 발화의 분류 결과를 확인한다."""
    assert interpret(text, KEYWORDS) == (*expected, [])


@pytest.mark.parametrize('text,items', [
    ('수학책 주세요', ['math_book']), ('펜 주세요.', ['pen']), ('지우개 좀 줄래요?', ['eraser']),
    ('펜과 지우개 주세요', ['pen', 'eraser']), ('지우개랑 펜 가져다줘', ['eraser', 'pen']),
    ('수학책, 펜, 지우개 주세요', ['math_book', 'pen', 'eraser']), ('펜 펜 주세요', ['pen']),
    ('펜 다시 가져다줘', ['pen']), ('펜 다시 주세요', ['pen']), ('볼펜 주세요', ['pen']), ('지우개 또 주세요', ['eraser']),
    ('공부 준비해주세요.', ['math_book', 'pen', 'eraser']), ('공부 준비해 줘', ['math_book', 'pen', 'eraser'])])
def test_fetch(text, items):
    """달라고 한 물건을 말한 순서대로 찾는지 확인한다."""
    assert interpret(text, KEYWORDS)[0::3] == ('FETCH', items)


@pytest.mark.parametrize('text', [
    '펜', '주세요', '칠판지우개 주세요', '칠판 지우개 주세요', '펜 주지 마세요', '펜 말고 지우개 주세요',
    '책상 주세요', '펜 쓰는 법 알려줘', '지우개로 지워 주세요', '친구가 펜 줬어요', '물 주세요',
    '랑 펜 주세요', '이랑 지우개 주세요', '하고 펜 주세요', '공부 준비 다 했어요', '공부 준비하지 마세요', '준비해 주세요'])
def test_not_fetch(text):
    """다른 말이 섞이면 로봇이 움직이는 명령으로 보지 않는지 확인한다."""
    assert interpret(text, KEYWORDS)[0] == 'UNKNOWN'


@pytest.mark.parametrize('text,items', [
    ('수학책 정리해 주세요', ['math_book']), ('펜 정리해주세요.', ['pen']), ('지우개 정리해 줘', ['eraser']), ('볼펜 정리해주세요', ['pen']),
    ('펜이랑 지우개 정리해주세요', ['pen', 'eraser']),
    ('지우개랑 펜 정리해 주세요', ['eraser', 'pen'])])
def test_return(text, items):
    """정리해 달라고 한 물건만 말한 순서대로 찾는지 확인한다."""
    assert interpret(text, KEYWORDS)[0::3] == ('RETURN', items)


@pytest.mark.parametrize('text', [
    '책상 정리해 주세요', '칠판지우개 정리해 주세요', '펜 정리하지 마세요', '펜 정리하고 지우개 주세요',
    '펜 주세요 정리해 주세요', '랑 펜 정리해 주세요', '펜 말고 지우개 정리해 주세요'])
def test_not_return(text):
    """다른 말이 섞이면 정리 명령으로 보지 않는지 확인한다."""
    assert interpret(text, KEYWORDS)[0] == 'UNKNOWN'


@pytest.mark.parametrize('intent,items,number', [
    ('FETCH', ['pen', 'eraser'], ''), ('RETURN', ['pen'], ''), ('RETURN', ['math_book', 'eraser'], ''), ('HINT', [], '3'), ('SOLVE', [], '3'),
    ('GRADE', [], ''), ('CLEANUP', [], '')])
def test_llm_sentence(intent, items, number):
    """LLM의 답에서 만든 명령 문장을 규칙이 같은 뜻으로 읽는지 확인한다."""
    question, command = to_sentences(intent, items, number)
    result = interpret(command, KEYWORDS)
    assert question.endswith('까요?') and (result[0], result[3], result[2]) == (intent, items, number)


def test_llm_again():
    """다시 달라는 말은 가져오기 문장에 남기고, 정리 문장에는 넣지 않는지 확인한다."""
    question, command = to_sentences('FETCH', ['pen'], '', True)
    assert '다시' in question and '다시' in command and interpret(command, KEYWORDS)[0::3] == ('FETCH', ['pen'])
    assert '다시' not in to_sentences('RETURN', ['pen'], '', True)[1]


def test_page_is_kept():
    """번호만 빠졌거나 LLM이 알아들은 문장에도 말한 쪽 번호가 남고, 쪽 번호가 필요 없는 명령에는 붙지 않는지 확인한다."""
    assert ask_number('142쪽 풀어 주세요', KEYWORDS) == ('number', '142쪽 N번 풀어 주세요')
    question, command = to_sentences('SOLVE', [], '5', page='142')
    assert question.startswith('142쪽 5번') and command == '142쪽 5번 풀어 주세요' and interpret(command, KEYWORDS)[0::2] == ('SOLVE', '5')
    assert to_sentences('HINT', [], '', page='142') == ('number', '142쪽 N번 힌트 주세요')
    assert to_sentences('CLEANUP', [], '', page='142')[1] == '다 정리해 주세요'


def test_llm_nothing():
    """명령이 아니거나 물건이 없는 답은 버리는지 확인한다."""
    for intent in ('NONE', 'FETCH', 'RETURN'):
        assert to_sentences(intent, [], '') is None


def test_solve():
    """계산식, 방정식, ○×문제는 안내·해설·판서 줄을 주고 모르는 문제는 판서 줄 없이 거절하는지 확인한다."""
    for text, answer, lines in (('(-2)^2 \\times 3', '12', ['4×3', '=12']), ('2x + 3 = 11', 'x=4', ['2x=11-3', '2x=8', 'x=4']),
                                (add_ask('x+5=3-8x', 'linear'), '○', ['9x+2=0']), (add_ask('4x-7', 'linear'), '×', [])):
        real = solve(text, '안내')
        assert (real['check_state'], real['answer'], real['board_lines']) == ('PASSED', answer, lines)
        assert real['explanation'].split('\n')[0] == '안내' and 2 <= real['explanation'].count('\n') <= 5
    for text in ('x^2=4', '어떤 수 x의 4배에서 5를 뺀 값은 7과 같다.', add_ask('x+5=3-8x', 'unknown'), ''):
        other = solve(text, '안내')
        assert other['code'] == 'NOT_IMPLEMENTED' and 'board_lines' not in other


def test_introduce():
    """안내에 문항 번호를 넣고, 번호를 모르면 빼는지 확인한다."""
    assert introduce('9', CONFIG['solve_intro']) == '9번 문제를 풀어 볼게요. 먼저 식을 잘 봐 주세요.'
    assert introduce('', CONFIG['solve_intro']) == '문제를 풀어 볼게요. 먼저 식을 잘 봐 주세요.'


NUMBERS = [('q2', '2번'), ('q3', '3번')]
CONFIRM = [('confirm', '맞아요'), ('retry', '아니에요')]
YES, NO = CONFIG['yes_words'], CONFIG['no_words']


@pytest.mark.parametrize('text,choices,expected', [
    ('3번이야', NUMBERS, 'q3'), ('3 번이요.', NUMBERS, 'q3'), ('5번이요', NUMBERS, None),
    ('네', NUMBERS, None), ('2번', [('a', '왼쪽 2번'), ('b', '오른쪽 2번')], None),
    ('네.', CONFIRM, 'confirm'), ('네, 맞아요', CONFIRM, 'confirm'),
    ('좋아요', CONFIRM, 'confirm'), ('그래.', CONFIRM, 'confirm'), ('그래서요', CONFIRM, None),
    ('아니요', CONFIRM, 'retry'), ('네 아니요', CONFIRM, None),
    ('네모예요', CONFIRM, None), ('감사합니다.', CONFIRM, None), ('', CONFIRM, None)])
def test_choose(text, choices, expected):
    """대답이 선택지 하나와 확실히 맞을 때만 고르는지 확인한다."""
    assert choose(text, choices, YES, NO) == expected


def test_ask_number():
    """번호만 빠진 문장과 LLM의 번호 없는 답이 번호를 묻는 같은 명령이 되는지 확인한다."""
    for text, intent in (('힌트 주세요', 'HINT'), ('풀어주세요.', 'SOLVE')):
        name, command = ask_number(text, KEYWORDS)
        assert name == 'number' and to_sentences(intent, [], '')[0] == name
        for sentence in (command, to_sentences(intent, [], '')[1]):
            assert interpret(sentence.replace('N', '3'), KEYWORDS)[::2] == (intent, '3')
    assert ask_number('3번 힌트 주세요', KEYWORDS) is None and ask_number('펜 주세요', KEYWORDS) is None


@pytest.mark.parametrize('text,expected', [
    ('왼쪽이요', '왼쪽'), ('오른 쪽 페이지예요.', '오른쪽'), ('왼쪽 말고 오른쪽', ''), ('왼쪽 아니에요', ''),
    ('둘 다요', ''), ('네', '')])
def test_find_page(text, expected):
    """한쪽만 분명히 말했을 때만 고르는지 확인한다."""
    assert find_page(text) == expected


def test_ask_page():
    """쪽이 빠진 채점 문장만 묻고, 쪽을 채운 문장은 채점 명령인지 확인한다."""
    name, command = ask_page('다 풀었어요.', KEYWORDS)
    assert name == 'page'
    for page in ('왼쪽', '오른쪽'):
        sentence = command.replace('PAGE', page)
        assert interpret(sentence, KEYWORDS)[0] == 'GRADE' and ask_page(sentence, KEYWORDS) is None
    assert ask_page('정리해 주세요', KEYWORDS) is None


@pytest.mark.parametrize('text,expected', [
    ('3번', ('3', True)), ('12번이요.', ('12', True)), ('7', ('7', True)), ('한 번', ('1', False)),
    ('삼번이요', ('3', False)), ('십이 번', ('12', False)), ('이십 번', ('20', False)),
    ('네 번', ('4', False)), ('네', ('', False)), ('2번 3번', ('', False)), ('번', ('', False)),
    ('몰라요', ('', False))])
def test_find_number(text, expected):
    """번호 하나만 찾고, 글자로 적힌 번호는 구분하는지 확인한다."""
    assert find_number(text) == expected
