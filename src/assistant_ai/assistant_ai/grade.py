"""학생이 쓴 답을 직접 계산한 정답과 비교해 채점한다. ROS와 OCR 모델을 직접 부르지 않는다.

맞은 답을 틀렸다고 하는 일이 없도록, 글씨나 정답이 조금이라도 불확실하면 UNCERTAIN(다시 확인)으로 남긴다.
"""
import logging
import re
from collections import namedtuple
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction

import cv2

from assistant_ai import multiple
from assistant_ai.agree import find_answer, is_asked
from assistant_ai.answer import is_long
from assistant_ai.blank import read_blanks
from assistant_ai.circle import read_sign
from assistant_ai.compare import BROKEN, is_same, plain
from assistant_ai.equation import INVERSE, NUMBERS, OMIT, ORDER, OTHER, SIMPLIFY, VALUES, evaluate, solve_problem, split_ask
from assistant_ai.factor import BARE, read_number
from assistant_ai.fill import EMPTY, has_fills, read_fill
from assistant_ai.fill_value import BOX, find_values, mark_entries
from assistant_ai.final import MOST_HANGUL, clean, find_near, is_readable, read_halves, read_sentences, settle, split_equals, vote_printed
from assistant_ai.hint import Hint, make_hint
from assistant_ai.long_solution import make_long_solution
from assistant_ai.marking import find_choice, wipe_written
from assistant_ai.merge import clear_shots
from assistant_ai.notice import KINDS, find_notices
from assistant_ai.order import find_order, read_order
from assistant_ai.problem_store import add_notice, cut_printed
from assistant_ai.solution import make_solution
from assistant_ai.tail import read_final
from assistant_ai.vote import UNREAD, Reading, read_shots, vote_answer, vote_text
from assistant_ai.written import match_values, read_values, say_values, split_story

# state는 GradeResult.grade_state(CORRECT, INCORRECT, BLANK, UNCERTAIN), answer는 계산한 정답('' 이면 계산하지 않음), reason은 UNCERTAIN인 이유, hint는 hint.Hint,
# kind는 안내문이 묻는 것(equation.ASKS의 이름), words는 안내문의 글, written은 정답과 견준 학생의 답(답의 꼴이 정해져 있지 않은 문제일 때만)이다
Grade = namedtuple('Grade', 'state answer reason hint kind words written', defaults=[Hint(), '', '', ''])
MARKS = ('O', 'X')
UNFINISHED = '풀다 만 문제'  # 답은 없지만 쓴 데까지는 맞게 풀었을 때의 이유
CANNOT = '풀 수 없는 문제'
SPLIT = '사진마다 다르게 읽힘'
UNKNOWN = '안내문을 읽지 못함'
BLURRED = '지수가 흐림'
DIFFERENT = '칸에 쓴 것과 답이 다름'
FAILED = '채점하다 오류가 남'
FAULTS = (ArithmeticError, AttributeError, LookupError, TypeError, ValueError, cv2.error)  # 채점 취소와 모델의 오류(RuntimeError)는 넣지 않는다. 그때는 채점을 멈춰야 한다
CALCULATED = re.compile(r'[\d./()+\-×÷^\s]*[\d)]\s*[-+×÷^(][\d./()+\-×÷^\s]*')  # 수만 있는 계산식
OPEN = (INVERSE, SIMPLIFY, OMIT, OTHER, *NUMBERS)  # 수나 식으로 답하는 안내문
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
        if (right := multiple.find_right(text, tell, chosen)) or not tell or not chosen:
            return right
        agreed = find_answer(text, tell)  # 처음 보는 물음이다
        return multiple.MARKS[agreed.told['choice'] - 1] if agreed and agreed.told['choice'] else None
    if kind not in ('count', 'gcd', 'lcm') and not VALUES.fullmatch(kind):
        return solve_problem(text, kind if kind in (INVERSE, *KINDS.values()) else '')
    if not (solved := make_solution(text, kind)):
        return None
    value = find_value(solved.answer)  # 답이 0일 수도 있다
    return read_number(solved.answer) if value is None else value


def agree_values(text, tell):
    """agree가 정한 답을 [(이름, 수)]로 반환한다. 정하지 못했거나 답이 수가 아니면 None이다."""
    agreed = find_answer(cut_printed(text), tell) if tell else None
    try:
        return [(re.sub(r'\s', '', one['name']), evaluate(plain(one['value']))) for one in agreed.told['answers']] if agreed else None
    except BROKEN:
        return None


def grade_story(reading, tell):
    """문장 문제를 채점한다. 마지막 답만 본다. 문제를 통째로 읽었을 때도 같은 답이 나온 적이 있어야 틀렸다고 한다.

    두 방법으로 푼 답이 다르면 agree가 더 여러 방법으로 풀어 정한다. 틀렸다고 하기 전에도 agree의 답이 같은지 확인한다.
    """
    solved = tell.solve(reading.text) if tell else None
    if not (rights := solved or agree_values(reading.text, tell)):
        return Grade('UNCERTAIN', '', CANNOT)
    shown, same = say_values(rights), match_values(read_values(reading.answer), rights)
    if same:
        return Grade('CORRECT', shown, '')
    others = {answer for _, answer in reading.pairs if answer}
    doubt = same is None or reading.answer not in others or any(match_values(read_values(answer), rights) for answer in others)
    if not doubt and solved and (again := agree_values(reading.text, tell)):
        doubt = not match_values(again, rights)
    return Grade('UNCERTAIN', shown, SPLIT) if doubt else Grade('INCORRECT', shown, '')


def grade_blanks(blanks):
    """네모 칸을 채우는 문제를 채점한다. 한 칸이라도 뚜렷이 틀리면 틀림, 모두 맞아야 맞음, 모두 비었으면 안 풂이다."""
    marks, shown = {blank.mark for blank in blanks}, ', '.join(str(blank.right) for blank in blanks)
    if marks == {''}:
        return Grade('BLANK', '', '')
    if marks == {'O'} or 'X' in marks:
        return Grade('INCORRECT' if 'X' in marks else 'CORRECT', shown, '')
    return Grade('UNCERTAIN', shown, SPLIT if None in marks else UNFINISHED)


def grade_fill(fills, kind, words, tell):
    """인쇄된 풀이의 칸을 채우는 문제('따라해')를 채점한다. 칸에 들어갈 값은 인쇄된 글만 보고 구한다. kind와 words는 grade와 같다.

    답을 적는 밑줄에도 썼으면 그 답도 본다. 칸을 비웠거나 칸을 정하지 못했으면 밑줄의 답으로 정한다. 칸은 모두 맞는데 밑줄의 답만 틀린 것 같으면 다시 확인이다.
    """
    if all(entry == EMPTY for entry in fills.entries):
        result = Grade('BLANK', '', '')
    else:
        rights = find_values(fills.text + (f'\n({words.replace(BOX, "빈칸")})' if words else ''), tell)
        result = grade_blanks(mark_entries(fills.text, rights, fills.entries)) if rights else Grade('UNCERTAIN', '', CANNOT)
    if not fills.final or result.state == 'INCORRECT':
        return result
    final = grade(fills.final, kind, tell, '' if re.search('□|빈칸', words) else words)  # 칸을 채우라는 안내문은 밑줄의 답이 묻는 것이 아니다
    return final if result.state != 'CORRECT' else Grade('UNCERTAIN', result.answer, DIFFERENT) if final.state == 'INCORRECT' else result


def grade_order(reading):
    """두 수 사이의 칸에 부등호를 써넣는 문제를 채점한다. 두 수의 크기는 직접 계산해 견준다."""
    if reading.answer is None:
        return Grade('UNCERTAIN', '', reading.reason)
    right = find_order(reading.text)
    return Grade('CORRECT' if reading.answer == right else 'INCORRECT', right, '') if reading.answer else Grade('BLANK', '', '')


def solve_open(text, kind, words, tell):
    """답의 꼴이 정해져 있지 않은 문제의 (정답 [(이름, 값)], 정답을 정할 때 다르게 나온 답들)을 구한다. 구할 수 없으면 (None, 이유)다.

    풀이를 만들 때와 같은 글로 같은 차례로 푼다. 규칙으로 풀 수 있으면 계산하고, 처음 보는 유형이면 agree가 여러 방법으로 구해 정한다.
    """
    full = add_notice(cut_printed(text), kind, words)
    if solved := make_solution(*split_ask(full)) or make_long_solution(split_ask(full)[0]):
        return [('', solved.answer)], []
    if not is_asked(full):
        return None, UNKNOWN
    if not tell or not (agreed := find_answer(full, tell)):
        return None, CANNOT
    said = [[(one['name'], one['value']) for one in told['answers']] for told in (agreed.told, *agreed.others)]
    return said[0], said[1:]


def grade_open(reading, kind, words, tell):
    """답의 꼴이 정해져 있지 않은 문제(계산, 소인수분해, 식, 등식, 처음 보는 유형)를 채점한다. 사진마다 읽은 답을 정답과 견주어 투표한다."""
    if reading.reason == SPLIT or not is_readable(reading.text):
        return Grade('UNCERTAIN', '', SPLIT)
    if reading.answer == '':
        return Grade('BLANK', '', '')
    rights, others = solve_open(reading.text, kind, words, tell)
    if not rights:
        return Grade('UNCERTAIN', '', others)
    mark, written = settle([text for _, text in reading.finals], rights, kind, others)
    shown = ', '.join(f'{name} {value}'.strip() for name, value in rights)
    if mark == 'X' and (reading.reason or any(is_same([('', written)], [('', str(value))]) for value in find_near(reading.text, [text for text, _ in reading.finals]))):
        return Grade('UNCERTAIN', shown, BLURRED, written=written)  # 작은 지수나 식을 잘못 읽었으면 학생의 답이 맞을 수 있다
    state, reason = {'O': ('CORRECT', ''), 'X': ('INCORRECT', ''), '?': ('UNCERTAIN', UNFINISHED)}.get(mark, ('UNCERTAIN', SPLIT))
    return Grade(state, shown, reason, written=written)


def grade(reading, kind='', tell=None, words=''):
    """vote.Reading 하나를 채점해 Grade를 반환한다. kind는 안내문이 묻는 것, words는 안내문의 글, tell은 문장 문제를 푸는 story.Teller다."""
    if kind == ORDER:
        return grade_order(reading)
    if reading.fills:
        return grade_fill(reading.fills, kind, words, tell)
    story = split_story(reading.text)
    if reading.finals and not (story and reading.answer):
        return grade_open(reading, kind, words, tell)
    if reading.reason:
        return Grade('UNCERTAIN', '', reading.reason)
    if reading.blanks:
        return grade_blanks(reading.blanks)
    if reading.answer == '':
        return Grade('BLANK', '', '')
    if story:  # 수로 답하지 않는 문제('y=5x', '제4사분면')면 쓴 글 그대로 다시 견준다
        result = grade_story(reading, tell)
        return grade_open(reading, kind, words, tell) if result.reason == CANNOT and reading.finals else result
    marked, written = reading.answer in MARKS, find_value(reading.answer)
    if written is None:
        return Grade('UNCERTAIN', '', '답을 정하지 못함')
    if kind == OTHER or marked != (kind in KINDS.values()) or not kind and BARE.fullmatch(re.sub(r'\s', '', reading.text)):
        return Grade('UNCERTAIN', '', UNKNOWN)
    right = find_right(reading.text, kind, tell, reading.answer)
    if right is None and not marked and '①' not in reading.text:  # 계산기가 모르는 물음이다. 여러 방법으로 푼 답과 견준다
        return grade_open(reading._replace(finals=tuple((reading.text, answer) for _, answer in reading.pairs)), kind, words, tell)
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
    if reading.fills:
        return not is_asked(reading.text)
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


def is_open(reading, kind=''):
    """수나 식만 인쇄되어 있고 답의 꼴이 정해져 있지 않은 문제인지 판단한다. 해를 구하는 등식과 ○×로 답하는 문제는 아니다.

    '2x+3x' 옆에 '=5x'를 붙여 쓰면 등식처럼 읽히므로, 안내문(kind)이 식을 간단히 하라고 했으면 등호가 있어도 맞는 것으로 본다.
    """
    texts = [text for text, _ in reading.pairs] or [reading.text]
    if reading.answer in MARKS or any(answer in MARKS for _, answer in reading.pairs) or reading.blanks or reading.fills or 2 * sum(bool(re.search('[가-힣□①-⑤]', text)) for text in texts) >= len(texts):
        return False
    return kind in OPEN or bool(VALUES.fullmatch(kind)) or 2 * sum('=' in text and bool(re.search('[a-z]', text)) for text in texts) < len(texts)


def is_stuck(reading):
    """문제를 통째로 읽어서는 답이나 문제 글을 정하지 못했는지 판단한다. 글씨만 따로 읽어 다시 정한다. 객관식과 네모 칸 문제는 따로 읽는 방법이 있다."""
    if reading.answer in MARKS or reading.blanks or re.search('[□①-⑤]', reading.text):
        return False
    return reading.reason == UNREAD or reading.reason == SPLIT and not is_long(reading.text)


def read_open(reading, shots, number, look, config):
    """사진마다 (인쇄된 글, 학생이 쓴 글)을 따로 읽어 Reading.finals에 채운다. look은 자른 사진을 읽는 함수다."""
    if re.search('[가-힣]', reading.text):
        if sum(final is not None for _, final in reading.finals) > 1:
            return reading  # 답 자리를 이미 읽었다
        rows = [(reading.text, final) for final in read_sentences(shots, look, config, reading.text)] if reading.reason == UNREAD else []
    else:
        rows = read_halves(shots, number, look, config)
    return reading._replace(finals=tuple(rows))


def settle_open(reading, kind):
    """Reading.finals로 인쇄된 글과, 안 푼 문제인지를 정한다. 무엇을 묻는지 알아야 등호부터 학생이 쓴 것인지 알 수 있어 안내문을 읽은 뒤에 부른다.

    글씨 조각이 거의 비었어도 문제를 통째로 읽었을 때 무언가 있었으면 안 풀었다고 하지 않는다.
    문장으로 된 문제는 답 자리가 절반 넘게 비었고 글이 읽힌 사진이 한 장뿐이면 안 푼 것이다. 그 한 장은 인쇄된 그림을 글씨로 읽은 것이다(85쪽 16번).
    """
    if re.search('[가-힣]', reading.text):
        finals, parted = [written for _, written in reading.finals], re.search(r'^\(1\)', reading.text, re.M)
        seen = any(answer if parted else answer != '' for _, answer in reading.pairs)  # 소문항이 있으면 통째로 읽은 글에서는 답을 찾지 않아 언제나 None이다
        empty = 2 * finals.count('') > len(finals) > 1 and sum(bool(written) for written in finals) < 2 and not seen
        return reading._replace(reason='', answer='' if empty else reading.answer)
    printed = [text for text, _ in reading.finals]
    solving = kind in ('', OTHER) and 2 * sum('=' in text and bool(re.search('[a-z]', text)) for text in printed) > len(printed)  # 등식이 인쇄된 문제다
    rows = reading.finals if solving else split_equals(reading.finals)
    text, sure = vote_printed([printed for printed, _ in rows], [text for text, _ in reading.pairs])
    empty = reading.answer == '' and len(rows) > 1 and 2 * sum(written == '' for _, written in rows) > len(rows)
    return reading._replace(text=text or reading.text, answer='' if empty else None, reason=SPLIT if not text else '' if sure else BLURRED, finals=rows, works=())


def fill_answer(reading, shots, look, config):
    """객관식에서 고른 번호, 문장 문제의 마지막 답, 네모 칸에 쓴 것을 사진에서 찾아 Reading에 채운다. look은 자른 사진을 읽는 함수다.

    사진마다 찾은 답은 pairs에 더한다. 하나라도 정답과 같으면 틀렸다고 하지 않기 위해서다. 답을 이미 읽은 문제는 그대로 반환한다.
    인쇄된 글을 정하지 못한 객관식과 문장 문제도 답 자리는 본다. 아무것도 쓰지 않았으면 글과 상관없이 안 푼 것이다.
    """
    unsure = reading.reason if reading.reason != UNREAD else ''
    if unsure and not is_long(reading.text) or not reading.reason:
        return reading
    if not is_long(reading.text):  # 답을 정하지 못한 계산 문제는 풀이 과정의 네모 칸을 채우는 문제일 수 있다
        blanks = read_blanks(reading.text, shots, look, config)
        written = ', '.join('?' if blank.value is None else str(blank.value) for blank in blanks) if any(blank.mark != '' for blank in blanks) else ''
        return reading._replace(answer=written, reason='', blanks=tuple(blanks)) if blanks else reading
    if multiple.split_multiple(reading.text):
        number, checks = find_choice(shots, look, config, [problem for text, _ in reading.pairs if (problem := multiple.split_multiple(text))])
        answer, seen = multiple.MARKS[number - 1] if number else '' if number == 0 else None, [multiple.MARKS[check - 1] for check in checks if check]
    else:
        finals = read_final(shots, look, config, reading.text)
        answers = [answer for answer, _ in finals]
        answer, seen = vote_answer(answers, len(answers) >= config['blank_photos']), answers
        reading = reading._replace(finals=tuple((reading.text, final and clean(final, 2 * MOST_HANGUL)) for _, final in finals))
        if any(written != '' for _, written in reading.pairs) and answer == '':
            answer = None  # 답 자리는 비었는데 문제를 통째로 읽었을 때는 무언가 쓰여 있었다
        seen = [other for other in seen if other != answer]
    if unsure and answer != '':
        return reading._replace(finals=())
    return reading._replace(answer=answer, reason='' if answer is not None else UNREAD, pairs=[*reading.pairs, *((reading.text, one) for one in seen)])


def read_again(reading, shots, number, read, config, clean):
    """사진마다 다르게 읽히거나 온전히 읽히지 않은 문제를, 여러 장을 겹쳐 또렷하게 만든 사진으로 다시 읽는다. 그래도 정하지 못하면 처음 읽은 것을 그대로 반환한다.

    겹친 사진끼리도 다르면 처음 읽은 것까지 모아 투표한다. 겹친 사진에서 지수가 갈리면 믿지 않는다.
    처음에 읽은 답도 pairs에 남긴다. 처음에 무언가 쓰여 있었으면 다시 읽었을 때 비어 있어도 안 풀었다고 하지 않는다.
    """
    if not (clear := clear_shots(shots, config)):
        return reading
    again = read_shots(clear, number, read, {**config, 'blank_photos': len(clear)}, clean)
    pairs, reason = [*again.pairs, *reading.pairs], again.reason
    if reason not in ('', UNREAD):
        if (text := vote_text([text for text, _ in pairs])) is None or text.count('(') != text.count(')'):
            return reading._replace(pairs=pairs)
        again, reason = again._replace(text=text), UNREAD if is_long(text) or again.answer is None else ''
    if len({tuple(re.findall(r'\^(\d+)', text)) for text, _ in again.pairs}) > 1:
        reason = BLURRED
    lost = again.answer == '' and any(answer for _, answer in reading.pairs)
    return again._replace(answer=None if lost else again.answer, reason=UNREAD if lost and not reason else reason, pairs=pairs)


def can_fill(reading):
    """풀이의 칸을 채우는 문제일 수 있는지 판단한다. 객관식, ○×문제, 소문항이 있는 문제(마지막 답만 본다)는 아니다."""
    texts = [text for text, _ in reading.pairs] or [reading.text]
    marked = reading.answer in MARKS or any(answer in MARKS for _, answer in reading.pairs)
    return not marked and not any(re.search(r'[①-⑤]|^\s*\(1\)', text, re.M) for text in texts)


def read_problem(shots, number, read, config, look, whole=False):
    """문제 하나의 Shot 목록을 읽어 Reading을 반환한다. 답의 꼴이 정해져 있지 않은 문제로 보이면 두 장만 통째로 읽고, 식과 글씨를 따로 읽는다.

    whole이면 그렇게 보여도 끝까지 통째로 읽는다. 안내문을 읽고 나서 ○×로 답하는 문제인 것을 알았을 때 쓴다.
    """
    def clean(shot):
        """빈 곳에 크게 쓴 답 번호를 지운 사진을 만든다."""
        return wipe_written(shot, config)

    split = look and not whole
    reading = read_shots(shots, number, read, config, clean, (lambda pairs: is_open(Reading('', None, '', pairs))) if split else None)
    boxed = split and can_fill(reading) and has_fills(shots, config)
    if split and not boxed and is_open(reading):
        return read_open(reading, shots, number, look, config)
    if boxed and is_long(reading.text) and (filled := read_fill(shots, number, reading, look, config)):
        return filled
    if look and reading.reason not in ('', UNREAD):
        reading = read_again(reading, shots, number, read, config, clean)
    reading = fill_answer(reading, shots, look, config) if look else reading
    if boxed and not is_long(reading.text) and not reading.blanks and (filled := read_fill(shots, number, reading, look, config)):
        return filled  # 방정식 '따라해'는 read_blanks가 먼저 계산으로 채점한다
    return read_open(reading, shots, number, look, config) if split and is_stuck(reading) else reading


def check_sign(reading, shots, config):
    """○×로 답하는 문제에서, 읽은 답을 획의 모양으로 확인한 Reading을 반환한다. 괄호보다 크게 그린 표시는 모델이 건너뛰어 안 푼 것처럼 읽힌다."""
    sign = read_sign(shots, config)
    if sign in ('', reading.answer) or sign is None and reading.answer:
        return reading
    if sign and not reading.answer and reading.reason in ('', UNREAD):
        return reading._replace(answer=sign, reason='')
    return reading._replace(answer=None, reason=reading.reason or UNREAD)


def guard(work, spare, *args):
    """work(*args)의 결과를 반환한다. 코드에서 오류가 나면 기록하고 spare를 반환한다. 문제 하나 때문에 한 쪽을 모두 채점하지 못하는 일을 막는다."""
    try:
        return work(*args)
    except FAULTS:
        logging.getLogger(__name__).exception('채점하다가 오류가 났습니다. 그 문제는 다시 확인으로 둡니다.')
        return spare


def read_page(shots, read, config, look=None, each=map):
    """{번호: [Shot]}의 문제와 답을 읽어 {번호: Reading}을 반환한다. 인자는 grade_page와 같다."""
    return dict(zip(sorted(shots), each(lambda number: guard(read_problem, Reading('', None, FAILED), shots[number], number, read, config, look), sorted(shots))))


def grade_page(shots, read, config, look=None, tell=None, each=map):
    """한 쪽의 {번호: [Shot]}을 읽고 채점해 {번호: (Reading, Grade)}를 반환한다. read는 vote.read_shots와 같다.

    look은 자른 사진을 그대로 읽는 함수다. 없으면 객관식과 문장 문제의 답을 찾지 않는다. tell은 grade와 같다.
    each는 map처럼 여러 문제를 처리하는 함수다. together.Together.each를 주면 여러 문제를 동시에 읽는다.
    """
    readings = read_page(shots, read, config, look, each)
    unknown = [number for number, reading in readings.items() if needs_notice(reading) or reading.finals and not is_long(reading.text) or is_open(reading)]
    asked = guard(find_notices, {}, shots, unknown, read, config)
    # 문자가 있는 식인데 '값을 구하시오'라고만 읽혔으면 조건('x=3일 때')을 놓친 것이다
    kinds = {number: '' if number not in asked else OTHER if not asked[number].kind and '=' not in reading.text and not CALCULATED.fullmatch(reading.text) else asked[number].kind
             for number, reading in readings.items()}
    if look:
        def finish(number):
            """안내문까지 보고 답의 꼴이 정해져 있지 않은 문제로 채점할 것인지 정한다."""
            reading, kind = readings[number], kinds[number]
            if kind == ORDER:
                return read_order(shots[number], number, read, config)
            if kind in KINDS.values():
                return check_sign(read_problem(shots[number], number, read, config, look, True) if reading.finals or reading.fills else reading, shots[number], config)
            if not reading.finals and is_open(reading, kind):
                reading = read_open(reading, shots[number], number, look, config)
            return settle_open(reading, kind) if reading.finals else reading

        readings = dict(zip(readings, each(lambda number: guard(finish, readings[number], number), list(readings))))
    with ThreadPoolExecutor(ASKERS) as pool:
        results = dict(zip(readings, pool.map(lambda number: guard(grade, Grade('UNCERTAIN', '', FAILED), readings[number], kinds[number], tell, asked[number].words if number in asked else ''), readings)))
    graded = {}
    for number, reading in readings.items():
        kind, result = kinds[number], results[number]
        hint = guard(make_hint, Hint(), reading, result.state, kind)
        reason = UNFINISHED if hint.partly and result.reason == UNREAD else result.reason
        reading = reading._replace(answer=result.written) if result.written else reading
        graded[number] = reading, result._replace(hint=hint, reason=reason, kind='unknown' if reading.answer in MARKS and kind in ('', OTHER) else kind, words=asked[number].words if number in asked else '')
    return graded
