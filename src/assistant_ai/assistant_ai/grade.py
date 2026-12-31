"""학생이 쓴 답을 직접 계산한 정답과 비교해 채점한다. ROS와 OCR 모델을 직접 부르지 않는다.

맞은 답을 틀렸다고 하는 일이 없도록, 글씨나 정답이 조금이라도 불확실하면 UNCERTAIN(다시 확인)으로 남긴다.
"""
import re
from collections import namedtuple
from fractions import Fraction

from assistant_ai.equation import INVERSE, OTHER, VALUES, solve_problem
from assistant_ai.factor import BARE, read_number
from assistant_ai.hint import Hint, make_hint
from assistant_ai.notice import KINDS, find_notices
from assistant_ai.solution import make_solution
from assistant_ai.vote import UNREAD, read_shots

# state는 GradeResult.grade_state(CORRECT, INCORRECT, BLANK, UNCERTAIN), answer는 계산한 정답('' 이면 계산하지 않음), reason은 UNCERTAIN인 이유, hint는 hint.Hint,
# kind는 안내문이 묻는 것(equation.ASKS의 이름)이다
Grade = namedtuple('Grade', 'state answer reason hint kind', defaults=[Hint(), ''])
MARKS = ('O', 'X')
UNFINISHED = '풀다 만 문제'  # 답은 없지만 쓴 데까지는 맞게 풀었을 때의 이유


def find_value(written):
    """학생 답을 정답과 비교할 값으로 바꾼다. 2/4와 0.5는 1/2과 같아진다. 1/0처럼 값이 없으면 None이다."""
    try:
        return written if written in MARKS else Fraction(written)
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def find_right(text, kind):
    """정답을 구한다. 안내문이 식의 값이나 약수의 개수, 최대공약수, 최소공배수를 물으면 풀이의 답을 쓴다. 풀 수 없으면 None이다."""
    if kind not in ('count', 'gcd', 'lcm') and not VALUES.fullmatch(kind):
        return solve_problem(text, kind if kind in (INVERSE, *KINDS.values()) else '')
    if not (solved := make_solution(text, kind)):
        return None
    value = find_value(solved.answer)  # 답이 0일 수도 있다
    return read_number(solved.answer) if value is None else value


def grade(reading, kind=''):
    """vote.Reading 하나를 채점해 Grade를 반환한다. kind는 안내문이 묻는 것이다."""
    if reading.reason:
        return Grade('UNCERTAIN', '', reading.reason)
    if reading.answer == '':
        return Grade('BLANK', '', '')
    marked, written = reading.answer in MARKS, find_value(reading.answer)
    if written is None:
        return Grade('UNCERTAIN', '', '답을 정하지 못함')
    if kind == OTHER or marked != (kind in KINDS.values()) or not kind and BARE.fullmatch(re.sub(r'\s', '', reading.text)):
        return Grade('UNCERTAIN', '', '안내문을 읽지 못함')
    right = find_right(reading.text, kind)
    if right is None:
        return Grade('UNCERTAIN', '', '풀 수 없는 문제')
    if written == right:
        return Grade('CORRECT', str(right), '')
    # 투표에서 진 사진대로 읽으면 맞는 답일 때는 잘못 읽은 것일 수 있으므로 틀렸다고 하지 않는다
    rights = {find_right(text, kind) for text, _ in reading.pairs} | {right}
    if (rights - {None}) & {written, *(find_value(answer) for _, answer in reading.pairs)}:
        return Grade('UNCERTAIN', str(right), '사진마다 다르게 읽힘')
    return Grade('INCORRECT', str(right), '')


def needs_notice(reading):
    """안내문을 봐야 무엇을 묻는지 알 수 있는 문제인지 판단한다. '…구하시오.', 식 두 개, 수를 계산하는 식은 글만 보고 안다."""
    text = re.sub(r'\s', '', reading.text)
    if reading.answer in MARKS or re.fullmatch(r'[-+]?[\d./]+|[\d^×]+(?:,[\d^×]+)+', text) or BARE.fullmatch(text):
        return True
    if re.search('[a-z]', reading.text) and '=' not in reading.text and not re.search('[가-힣]', reading.text):
        return True  # '3x+5'는 간단히 하기, 식의 값, 차수처럼 여러 가지를 물을 수 있다
    unsolved = reading.answer == '' or reading.reason == UNREAD
    return unsolved and not re.search('구하[시지]|,', reading.text) and bool(re.search('[=a-z]', reading.text))


def grade_page(shots, read, config):
    """한 쪽의 {번호: [Shot]}을 읽고 채점해 {번호: (Reading, Grade)}를 반환한다. read는 vote.read_shots와 같다."""
    readings = {number: read_shots(taken, number, read, config) for number, taken in sorted(shots.items())}
    asked = find_notices(shots, [number for number, reading in readings.items() if needs_notice(reading)], read, config)
    graded = {}
    for number, reading in readings.items():
        kind = asked.get(number, '')
        if number in asked and not kind and '=' not in reading.text:
            kind = OTHER  # 식이나 수만 있는데 '값을 구하시오'라고만 읽혔으면 조건('x=3일 때')을 놓친 것이다
        result = grade(reading, kind)
        hint = make_hint(reading, result.state, kind)
        reason = UNFINISHED if hint.partly and result.reason == UNREAD else result.reason
        graded[number] = reading, result._replace(hint=hint, reason=reason, kind='unknown' if reading.answer in MARKS and kind in ('', OTHER) else kind)
    return graded
