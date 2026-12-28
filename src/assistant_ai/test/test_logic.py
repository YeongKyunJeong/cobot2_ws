"""의도 분류와 모의 풀이의 정상·실패 입력을 검사한다."""
import pytest

from assistant_ai.intent import interpret
from assistant_ai.solver import solve

KEYWORDS = {'PREPARE': ['준비'], 'SOLVE': ['풀이', '풀어'],
            'CLEANUP': ['정리', '끝났'], 'math': ['수학']}
EXAMPLE = {'problem': '2x+3=11', 'explanation': 'e', 'answer': 'x=4',
           'board_lines': ['x=4']}


@pytest.mark.parametrize('text,expected', [
    ('수학 공부 준비해 줘', ('PREPARE', 'math', '')),
    ('3번 문제 풀이를 써 줘', ('SOLVE', '', '3')),
    ('공부 끝났어. 정리해 줘', ('CLEANUP', '', '')),
    ('안녕', ('UNKNOWN', '', '')),
    ('정리하고 다시 준비해', ('UNKNOWN', '', '')),
])
def test_interpret(text, expected):
    """대표 발화와 모호한 발화의 분류 결과를 확인한다."""
    assert interpret(text, KEYWORDS) == expected


def test_solve():
    """예제만 판서 줄을 돌려주고 다른 문제는 거절하는지 확인한다."""
    assert solve('2x + 3 = 11', EXAMPLE)['check_state'] == 'PASSED'
    other = solve('x+1=2', EXAMPLE)
    assert other['code'] == 'NOT_IMPLEMENTED' and 'board_lines' not in other
