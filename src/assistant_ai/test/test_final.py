"""인쇄된 식과 손으로 쓴 답을 따로 읽은 글에서 정답과 견줄 답을 고르는 규칙을 확인한다. OCR 모델을 쓰지 않는다."""
import pytest

from assistant_ai.final import SENTENCE, clean, find_near, is_readable, judge, pick_last, read_pieces, settle, split_equals, vote_printed
from assistant_ai.writing import Piece


def read(said):
    """사진 대신 들어 있는 글을 읽은 것으로 돌려준다."""
    return said


def test_clean():
    """다음 안내문, 긴 한글 줄, 순서 번호, 지운 자국의 한자는 빼고 학생이 쓴 줄만 남기는지 확인한다."""
    assert clean('① \n답: -7\n[05~07] 다음 수의 역수를 구하시오.\n力') == '-7' and clean('제4사분면') == '제4사분면' and clean('( )') == '' and clean('--22') == '=-22'


@pytest.mark.parametrize('pieces,expected', [
    ([('=3+4', False, 10, 30), ('=7', False, 45, 65)], '=3+4\n=7'), ([('a=3', False, 10, 30), ('b=9', False, 12, 32)], 'a=3, b=9'),
    ([('=3+4', False, 40, 60), ('7', True, 10, 30)], '7'), ([('4', False, 10, 30), ('맞힌 개수', False, 80, 100), ('19개', False, 84, 104)], '4'),
    ([('8개', False, 10, 30)], '8개'), ([('', True, 10, 30), ('5', False, 40, 60)], '5'), ([], '')])
def test_read_pieces(pieces, expected):
    """밑줄 위의 답을 먼저 쓰고, 위아래와 나란히 쓴 것을 이으며, 점수 칸은 빼는지 확인한다."""
    assert read_pieces([Piece(text, on_line, top, bottom, []) for text, on_line, top, bottom in pieces], read) == expected


@pytest.mark.parametrize('text,parts,expected', [('37', ['3', '7'], '3/7'), ('=-15\n8', ['15', '8'], '=-15/8'), ('37', [], '37'), ('2/5', ['2', '5'], '2/5')])
def test_mend_fraction(text, parts, expected):
    """분수의 가로선이 있는데 '/'가 없이 읽혔을 때만 분자와 분모를 따로 읽어 고치는지 확인한다."""
    assert read_pieces([Piece(text, False, 0, 30, parts)], read) == expected


@pytest.mark.parametrize('rows,expected', [
    ([('3+4=7', '')] * 3, [('3+4', '=7')] * 3), ([('3+4=5+', '=7')], [('3+4', '=5+\n=7')]), ([('3+4', '7')], [('3+4', '7')]),
    ([('3÷(-2)', ''), ('3=(-2)', ''), ('3÷(-2)', '')], [('3÷(-2)', ''), ('3', ''), ('3÷(-2)', '')]),
    ([('3×(=2)=5', '')] * 2, [('3×(-2)', '=5')] * 2)])
def test_split_equals(rows, expected):
    """식에 붙여 쓴 등호부터 학생이 쓴 것으로 옮기되, 적은 사진에만 있거나 괄호 안에 있는 등호는 잘못 읽은 것으로 보는지 확인한다."""
    assert split_equals(rows) == tuple(expected)


@pytest.mark.parametrize('texts,wholes,expected', [
    (['3+4', '3+4', '3+5'], [], ('3+4', True)), (['(-2)^3+1', '(-2)+1', '(-2)+1'], [], ('(-2)^3+1', False)), (['(-2)^3+1', '(-2)^3+1', '(-2)+1'], [], ('(-2)^3+1', True)),
    (['3+4', '3+4', '13+4', '3+', '3÷4'], [], ('3+4', True)), (['3+4', '3+4', '13+4', '13+4'], [], ('', False)), (['3+4', '3+4', '13+4', '13+4'], ['3+4 7'], ('3+4', True)), (['3+4', '5'], [], ('', False))])
def test_vote_printed(texts, wholes, expected):
    """지수는 가장 많이 읽힌 것을 쓰고, 절반을 넘는 식이 없으면 다른 식보다 많은 것을 쓰며, 비기면 정하지 않는지 확인한다."""
    assert vote_printed(texts, wholes) == expected


def test_find_near():
    """작은 지수를 놓쳤을 때의 값과 다른 사진대로 읽은 값은 넣고, 인쇄된 수 자신은 넣지 않는지 확인한다."""
    assert {1, 9 + 4} <= find_near('(-3)+4', ['(-3)+4', '5-4']) and 1 not in find_near('(-3)+4', ['(-3)+4']) and 2.5 not in map(float, find_near('2.5'))


@pytest.mark.parametrize('text,count,equation,last', [
    ('=-24+7\n=-17', 1, False, '-17'), ('=8+6=14', 1, False, '14'), ('a=3\nb=9', 2, False, 'a=3, b=9'), ('3x=12', 1, True, '3x=12'), ('', 1, False, ''), ('3, 5', 2, False, '3, 5')])
def test_pick_last(text, count, equation, last):
    """풀이 과정에서 마지막 답만 고르고, 답이 여러 개이거나 등식이면 그대로 두는지 확인한다."""
    assert pick_last(text, count, equation) == last


@pytest.mark.parametrize('final,rights,kind,mark', [
    ('-17', ['-17'], '', 'O'), ('0.5', ['1/2'], '', 'O'), ('17', ['-17'], '', 'X'), ('-3-5', ['-8'], '', '?'), ('2^2×21', ['2^2×3×7'], 'factor', '?'), ('2^2×3×7', ['2^2×3×7'], 'factor', 'O'),
    ('5x', ['5x'], '', 'O'), ('2x+3x', ['5x'], '', '?'), ('ㅁㅁ', ['7'], '', None), ('3÷(-2)+4', ['7'], '', None), ('3x-2', ['3x'], '', 'X'), ('제2사분면', ['제4사분면'], '', 'X'), ('음수', ['양수'], '', None)])
def test_judge(final, rights, kind, mark):
    """맞음, 틀림, 덜 계산함, 견줄 수 없음을 가르는지 확인한다."""
    assert judge(final, [('', value) for value in rights], kind) == mark


@pytest.mark.parametrize('texts,mark', [
    (['7', '7', '7'], 'O'), (['7', '7', '1'], 'O'), (['8', '8', '8'], 'X'), (['8', '8', '7'], None), (['8', '3', '1'], None), (['7', '', ''], None), (['=3+4\n=7', '7'], 'O'), (['=7\n=8', '=7\n=8'], None), (['', ''], None),
    (['7', '7', '', '', ''], 'O'), (['8', '8', '', ''], None)])
def test_settle(texts, mark):
    """두 장이 넘게 같아야 정하고, 정답이 한 번이라도 읽혔거나 절반이 안 되는 사진에만 보이는 답이면 틀렸다고 하지 않는지 확인한다."""
    assert settle(texts, [('', '7')])[0] == mark


def test_is_readable():
    """괄호 짝이 맞고 끊기지 않은 식만 온전하다고 보는지 확인한다."""
    assert is_readable('(-3)+4') and not is_readable('(-3+4') and not is_readable('3+') and not is_readable('')


@pytest.mark.parametrize('text,left', [
    ('모두 몇 명 있을까요?\n4', '4'), ('나머지를 구하세요.\n4', '4'), ('식으로 나타내시오\n4a', '4a'), ('x의 값은? 4', '4'), ('(1) 해를 구하시오.\n(2) 합을 구하시오. 4', '4'), ('x의 4배는 8이다. 4x=8', '4x=8'), ('답은 0.5이고 끝', None)])
def test_sentence(text, left):
    """여러 말투의 물음에서 마지막 문장의 끝을 찾는지 확인한다."""
    ends = list(SENTENCE.finditer(text))
    assert (text[ends[-1].end():].strip() if ends else None) == left
