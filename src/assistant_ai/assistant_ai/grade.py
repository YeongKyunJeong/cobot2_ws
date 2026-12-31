"""학생이 쓴 답을 직접 계산한 정답과 비교해 채점한다. ROS와 OCR 모델을 직접 부르지 않는다.

맞은 답을 틀렸다고 하는 일이 없도록, 글씨나 정답이 조금이라도 불확실하면 UNCERTAIN(다시 확인)으로 남긴다.
"""
import re
from collections import namedtuple
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction

from assistant_ai import multiple
from assistant_ai.answer import is_long
from assistant_ai.blank import read_blanks
from assistant_ai.equation import INVERSE, OTHER, VALUES, solve_problem
from assistant_ai.factor import BARE, read_number
from assistant_ai.hint import Hint, make_hint
from assistant_ai.marking import find_choice, wipe_written
from assistant_ai.notice import KINDS, find_notices
from assistant_ai.solution import make_solution
from assistant_ai.tail import read_final
from assistant_ai.vote import UNREAD, read_shots, vote_answer
from assistant_ai.written import match_values, read_values, say_values, split_story

# state는 GradeResult.grade_state(CORRECT, INCORRECT, BLANK, UNCERTAIN), answer는 계산한 정답('' 이면 계산하지 않음), reason은 UNCERTAIN인 이유, hint는 hint.Hint,
# kind는 안내문이 묻는 것(equation.ASKS의 이름), words는 안내문의 글이다
Grade = namedtuple('Grade', 'state answer reason hint kind words', defaults=[Hint(), '', ''])
MARKS = ('O', 'X')
UNFINISHED = '풀다 만 문제'  # 답은 없지만 쓴 데까지는 맞게 풀었을 때의 이유
CANNOT = '풀 수 없는 문제'
SPLIT = '사진마다 다르게 읽힘'
ASKERS = 8  # 한꺼번에 푸는 문제 수. 문장 문제는 GPT의 답을 기다리기만 하므로 함께 묻는다


def find_value(written):
    """학생 답을 정답과 비교할 값으로 바꾼다. ○, ×와 객관식 번호는 그대로이고 2/4와 0.5는 1/2과 같아진다. 1/0처럼 값이 없으면 None이다."""
    try:
        return written if written in (*MARKS, *multiple.MARKS) else Fraction(written)
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def find_right(text, kind, tell=None, chosen=''):
    """정답을 구한다. 안내문이 식의 값이나 약수의 개수, 최대공약수, 최소공배수를 물으면 풀이의 답을 쓴다. 풀 수 없으면 None이다.

    객관식이면 맞는 번호(①~⑤)다. tell과 chosen은 multiple.find_right와 같다.
    """
    if multiple.split_multiple(text):
        return multiple.find_right(text, tell, chosen)
    if kind not in ('count', 'gcd', 'lcm') and not VALUES.fullmatch(kind):
        return solve_problem(text, kind if kind in (INVERSE, *KINDS.values()) else '')
    if not (solved := make_solution(text, kind)):
        return None
    value = find_value(solved.answer)  # 답이 0일 수도 있다
    return read_number(solved.answer) if value is None else value


def grade_story(reading, tell):
    """문장 문제를 채점한다. 마지막 답만 본다. 문제를 통째로 읽었을 때도 같은 답이 나온 적이 있어야 틀렸다고 한다."""
    if not (rights := tell.solve(reading.text) if tell else None):
        return Grade('UNCERTAIN', '', CANNOT)
    shown, same = say_values(rights), match_values(read_values(reading.answer), rights)
    if same:
        return Grade('CORRECT', shown, '')
    others = {answer for _, answer in reading.pairs if answer}
    doubt = same is None or reading.answer not in others or any(match_values(read_values(answer), rights) for answer in others)
    return Grade('UNCERTAIN', shown, SPLIT) if doubt else Grade('INCORRECT', shown, '')


def grade_blanks(blanks):
    """네모 칸을 채우는 문제를 채점한다. 한 칸이라도 뚜렷이 틀리면 틀림, 모두 맞아야 맞음, 모두 비었으면 안 풂이다."""
    marks, shown = {blank.mark for blank in blanks}, ', '.join(str(blank.right) for blank in blanks)
    if marks == {''}:
        return Grade('BLANK', '', '')
    if marks == {'O'} or 'X' in marks:
        return Grade('INCORRECT' if 'X' in marks else 'CORRECT', shown, '')
    return Grade('UNCERTAIN', shown, SPLIT if None in marks else UNFINISHED)


def grade(reading, kind='', tell=None):
    """vote.Reading 하나를 채점해 Grade를 반환한다. kind는 안내문이 묻는 것, tell은 문장 문제를 푸는 story.Teller다."""
    if reading.reason:
        return Grade('UNCERTAIN', '', reading.reason)
    if reading.blanks:
        return grade_blanks(reading.blanks)
    if reading.answer == '':
        return Grade('BLANK', '', '')
    if split_story(reading.text):
        return grade_story(reading, tell)
    marked, written = reading.answer in MARKS, find_value(reading.answer)
    if written is None:
        return Grade('UNCERTAIN', '', '답을 정하지 못함')
    if kind == OTHER or marked != (kind in KINDS.values()) or not kind and BARE.fullmatch(re.sub(r'\s', '', reading.text)):
        return Grade('UNCERTAIN', '', '안내문을 읽지 못함')
    right = find_right(reading.text, kind, tell, reading.answer)
    if right is None:
        return Grade('UNCERTAIN', '', CANNOT)
    if written == right:
        return Grade('CORRECT', str(right), '')
    # 투표에서 진 사진대로 읽으면 맞는 답일 때는 잘못 읽은 것일 수 있으므로 틀렸다고 하지 않는다
    rights = {find_right(text, kind) for text, _ in reading.pairs} | {right}
    if (rights - {None}) & {written, *(find_value(answer) for _, answer in reading.pairs)}:
        return Grade('UNCERTAIN', str(right), SPLIT)
    return Grade('INCORRECT', str(right), '')


def needs_notice(reading):
    """안내문을 봐야 무엇을 묻는지 알 수 있는 문제인지 판단한다. '…구하시오.', 식 두 개, 수를 계산하는 식은 글만 보고 안다."""
    if is_long(reading.text):
        return False
    text = re.sub(r'\s', '', reading.text)
    if reading.answer in MARKS or re.fullmatch(r'[-+]?[\d./]+|[\d^×]+(?:,[\d^×]+)+', text) or BARE.fullmatch(text):
        return True
    if re.search('[a-z]', reading.text) and '=' not in reading.text and not re.search('[가-힣]', reading.text):
        return True  # '3x+5'는 간단히 하기, 식의 값, 차수처럼 여러 가지를 물을 수 있다
    if not re.search('[시지][오요]|\\?|=', reading.text) and solve_problem(reading.text) is None:
        return True  # '(3, -2)', '12, 18'처럼 무엇을 묻는지 글에 없고 계산기가 모르는 것
    unsolved = reading.answer == '' or reading.reason == UNREAD
    return unsolved and not re.search('구하[시지]|,', reading.text) and bool(re.search('[=a-z]', reading.text))


def fill_answer(reading, shots, look, config):
    """객관식에서 고른 번호, 문장 문제의 마지막 답, 네모 칸에 쓴 것을 사진에서 찾아 Reading에 채운다. look은 자른 사진을 읽는 함수다.

    사진마다 찾은 답은 pairs에 더한다. 하나라도 정답과 같으면 틀렸다고 하지 않기 위해서다. 답을 이미 읽은 문제는 그대로 반환한다.
    """
    if reading.reason != UNREAD:
        return reading
    if not is_long(reading.text):  # 답을 정하지 못한 계산 문제는 풀이 과정의 네모 칸을 채우는 문제일 수 있다
        blanks = read_blanks(reading.text, shots, look, config)
        written = ', '.join('?' if blank.value is None else str(blank.value) for blank in blanks) if any(blank.mark != '' for blank in blanks) else ''
        return reading._replace(answer=written, reason='', blanks=tuple(blanks)) if blanks else reading
    if multiple.split_multiple(reading.text):
        number, checks = find_choice(shots, look, config, [problem for text, _ in reading.pairs if (problem := multiple.split_multiple(text))])
        answer, seen = multiple.MARKS[number - 1] if number else '' if number == 0 else None, [multiple.MARKS[check - 1] for check in checks if check]
    else:
        answers = read_final(shots, look, config)
        answer, seen = vote_answer(answers, len(answers) >= config['blank_photos']), answers
        if any(written != '' for _, written in reading.pairs) and answer == '':
            answer = None  # 답 자리는 비었는데 문제를 통째로 읽었을 때는 무언가 쓰여 있었다
        seen = [other for other in seen if other != answer]
    return reading._replace(answer=answer, reason='' if answer is not None else UNREAD, pairs=[*reading.pairs, *((reading.text, one) for one in seen)])


def read_page(shots, read, config, look=None, each=map):
    """{번호: [Shot]}의 문제와 답을 읽어 {번호: Reading}을 반환한다. 인자는 grade_page와 같다."""
    def read_number(number):
        """문제 하나를 읽어 Reading을 반환한다."""
        reading = read_shots(shots[number], number, read, config, lambda shot: wipe_written(shot, config))
        return fill_answer(reading, shots[number], look, config) if look else reading

    return dict(zip(sorted(shots), each(read_number, sorted(shots))))


def grade_page(shots, read, config, look=None, tell=None, each=map):
    """한 쪽의 {번호: [Shot]}을 읽고 채점해 {번호: (Reading, Grade)}를 반환한다. read는 vote.read_shots와 같다.

    look은 자른 사진을 그대로 읽는 함수다. 없으면 객관식과 문장 문제의 답을 찾지 않는다. tell은 grade와 같다.
    each는 map처럼 여러 문제를 처리하는 함수다. together.Together.each를 주면 여러 문제를 동시에 읽는다.
    """
    readings = read_page(shots, read, config, look, each)
    asked = find_notices(shots, [number for number, reading in readings.items() if needs_notice(reading)], read, config)
    # 식이나 수만 있는데 '값을 구하시오'라고만 읽혔으면 조건('x=3일 때')을 놓친 것이다
    kinds = {number: '' if number not in asked else OTHER if not asked[number].kind and '=' not in reading.text else asked[number].kind for number, reading in readings.items()}
    with ThreadPoolExecutor(ASKERS) as pool:
        results = dict(zip(readings, pool.map(lambda number: grade(readings[number], kinds[number], tell), readings)))
    graded = {}
    for number, reading in readings.items():
        kind, result = kinds[number], results[number]
        hint = make_hint(reading, result.state, kind)
        reason = UNFINISHED if hint.partly and result.reason == UNREAD else result.reason
        graded[number] = reading, result._replace(hint=hint, reason=reason, kind='unknown' if reading.answer in MARKS and kind in ('', OTHER) else kind, words=asked[number].words if number in asked else '')
    return graded
