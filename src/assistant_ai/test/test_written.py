"""문장 문제의 글을 나누고 학생이 쓴 답을 정답과 견주는 계산을 확인한다. 문제는 시험용으로 지은 것이다."""
from fractions import Fraction

import pytest

from assistant_ai.written import drop_printed, match_values, read_values, say_values, split_story

PARTS = '어떤 수의 두 배에 7을 더한 수는 그 수의 세 배보다 4만큼 크다고 한다.\n(1) 어떤 수를 x라 할 때, 방정식을 세우시오.{}\n(2) 어떤 수를 구하시오.{}'
ESSAY = '농장에 오리와 염소가 모두 10마리 있는데 다리의 수를 세어 보니 모두 28개였다. 오리와 염소가 각각 몇 마리인지 구하시오.'


def test_split_story():
    """소문항마다 '…시오.'까지를 인쇄된 문제로 보고, 마지막 물음 뒤에 쓴 글을 답으로 나누는지 확인한다."""
    assert split_story(PARTS.format('', '')) == (PARTS.format('', ''), '', '')
    assert split_story(PARTS.format('\n2x+7=3x+4', '\nx=3')) == (PARTS.format('', ''), 'x=3', '2x+7=3x+4')
    assert split_story(ESSAY + '\n오리:6마리\n염소:4마리') == (ESSAY, '오리:6마리\n염소:4마리', '')
    assert split_story('합이 30이고 차가 8인 두 자연수를 구하시오.\n19, 11').final == '19, 11'
    rubric = split_story(ESSAY + '\n채점 기준 1 방정식 세우기\n2x+4(10-x)=28\n채점 기준 2 답 구하기 6, 4')
    assert rubric.problem == ESSAY and rubric.final == '6, 4'  # 채점 기준 줄 옆에 쓴 답


@pytest.mark.parametrize('text,left', [
    ('연속하는 세 정수\n→ x, x+1, x+2\n또는 x-1, x, x+1', ''), ('방정식 세우기:\n3x=45', '3x=45'), ('x+(x+1)=□\n∴ x=□', ''), ('구하시오. 가나', '구하시오. 가나'), ('x=15\n14, 15, 16', 'x=15\n14, 15, 16')])
def test_drop_printed(text, left):
    """인쇄된 도움말과 이름표, 빈 칸이 있는 줄은 빼고 학생이 쓴 글은 남기는지 확인한다. 133쪽 03번의 도움말이 학생의 답으로 읽혔다."""
    assert drop_printed(text).strip() == left


@pytest.mark.parametrize('text', [
    '일차방정식 5x+2a=2x-5의 해가 x=1일 때,\n상수 a의 값을 구하시오.', '-3보다 5만큼 큰 수를 구하시오.', '2x-11=4x+1\nx=-6', '',
    '사과 여섯 개를 두 명이 똑같이 나누어 가질 때 한 명이 가지는 사과의 개수를 구하시오.\n① 1 ② 2 ③ 3\n④ 4 ⑤ 5'])
def test_not_story(text):
    """식을 주고 묻는 문제, 짧은 문제, 객관식은 문장 문제로 보지 않는지 확인한다."""
    assert split_story(text) is None


@pytest.mark.parametrize('text,expected', [
    ('소:8마리 닭:5마리', '소 8, 닭 5'), ('소 8마리, 닭 5마리', '소 8, 닭 5'), ('2x=16\nx=8', '8'), ('24+1=25', '25'), ('답: 25', '25'), ('3 km', '3'),
    ('0.5km', '1/2'), ('x=24\n25', '24, 25'), ('24,26,28', '24, 26, 28'), ('20년 후', '20'), ('소:x\n닭:13-x', ''), ('4x+2(13-x)=42', ''), ('1/0', ''), ('20.1/2', ''), ('', '')])
def test_read_values(text, expected):
    """답으로 쓴 수만 이름과 함께 읽고, 풀이에 쓴 식은 빼는지 확인한다. 적은 답은 다시 읽어도 같은 값이다."""
    assert say_values(read_values(text)) == expected == say_values(read_values(expected))


@pytest.mark.parametrize('written,rights,same', [
    ('8', [('수', 8)], True), ('24, 8', [('수', 8)], True), ('7', [('수', 8)], False), ('8, 24', [('수', 8)], None),
    ('소 8, 닭 5', [('소의 수', 8), ('닭의 수', 5)], True), ('닭 5, 소 8', [('소', 8), ('닭', 5)], True), ('소 5, 닭 8', [('소', 8), ('닭', 5)], False),
    ('8, 5', [('소', 8), ('닭', 5)], True), ('5, 8', [('소', 8), ('닭', 5)], None), ('소 8', [('소', 8), ('닭', 5)], None), ('1, 2', [('소', 8), ('닭', 5)], False),
    ('', [('수', 8)], None)])
def test_match_values(written, rights, same):
    """마지막에 쓴 수로 비교하고, 여러 개면 이름끼리 견주며, 순서가 다르거나 하나만 쓴 답은 정하지 않는지 확인한다."""
    assert match_values(read_values(written), [(name, Fraction(value)) for name, value in rights]) is same
