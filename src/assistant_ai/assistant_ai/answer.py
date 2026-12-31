"""읽은 글을 인쇄된 문제와 학생이 쓴 풀이로 나누고, 풀이에서 최종 답을 찾는다. ROS와 OCR 모델을 부르지 않는다.

글은 vote.tidy로 정리한 것이어야 한다. 글에서는 'x=-6'처럼 문자의 값을 쓰는 답과 괄호 안의 ○, ×를 찾는다.
객관식에서 고른 번호와 문장 문제의 마지막 답은 사진에서 따로 찾는다(marking, tail).
"""
import re
from fractions import Fraction

from assistant_ai.multiple import split_multiple
from assistant_ai.written import read_values, say_values, split_story, take_given

HANGUL = re.compile('[가-힣]')
VALUE = r'[-+]?\d+(?:\.\d+)?(?:/\d+)?'
LEAD = re.compile(r'^\s*(?:정?답|따라서|그러므로|∴)\s*[:=]?\s*', re.M)  # 풀이 줄의 맨 앞에 쓰는 말
SIGNS = {**dict.fromkeys('O0o○ㅇ', 'O'), **dict.fromkeys('X×x✕', 'X')}


def is_long(text):
    """답을 사진에서 따로 찾는 문제(객관식, 문장으로 된 문제)인지 판단한다."""
    return bool(split_multiple(text) or split_story(text))


def split_work(text):
    """(문제, 풀이, 답을 찾을 수 있는 문제인지)를 반환한다.

    문제는 '…구하시오.'와 그 아래에 인쇄된 수나 조건까지이고, 그런 말이 없으면 첫 줄과 이어지는 한글 줄까지다. 나머지는 학생이 쓴 풀이다.
    문제 뒤에 인쇄된 한글 설명이 또 있으면 네모 칸을 채우는 문제다. 칸 안의 글씨는 여러 장에서 똑같이 틀리게 읽혀(6을 7로)
    여기서 답을 찾지 않고 blank.py가 칸마다 따로 읽는다. 선택지와 소문항이 있는 문제의 답도 grade.fill_answer가 사진에서 찾는다.
    """
    if len(set(re.findall('[①-⑤]', text))) > 3 or re.search(r'^\(1\)', text, re.M):
        return text, '', False
    if asked := re.search(r'구하[시지][오요]\.?', text) or re.search(r'[시지][오요]\s*\.?(?=\s*(?:\n|\(단|$))', text):
        given = '' if '□' in text else take_given(text[:asked.end()], text[asked.end():])[0]
        problem, work = text[:asked.end()] + given, text[asked.end() + len(given):]
    else:
        lines = [line for line in text.split('\n') if line.strip()]
        count = 1
        while HANGUL.search(lines[0]) and count < len(lines) and HANGUL.search(lines[count]):
            count += 1
        problem, work = '\n'.join(lines[:count]), '\n'.join(lines[count:])
    work = LEAD.sub('', work.strip())
    return problem.strip(), work, not HANGUL.search(work)


def is_joined(problem):
    """옆에 쓴 답이 인쇄된 식에 붙어 읽혔는지 판단한다. 등호가 둘인 식이나, 등호가 없어야 할 계산식 뒤에 값이 있는 것이다. 예: '3-0.6x2=9', '(-8)÷4=-2'."""
    if re.search('[,가-힣□]', problem):
        return False
    return problem.count('=') > 1 or bool(re.fullmatch(rf'[\d.()+\-×÷^/]+={VALUE}', problem))


def to_number(value):
    """수를 적은 글을 비교할 수 있는 값으로 바꾼다. '2.5/3'이나 '1/0'처럼 바꿀 수 없으면 글 그대로다."""
    try:
        return Fraction(value)
    except (ValueError, ZeroDivisionError):
        return value


def find_work(text):
    """정리한 글에서 학생이 쓴 풀이를 반환한다. 인쇄된 설명이 섞여 있어 가려낼 수 없거나 문장 문제면 빈 글이다."""
    _, work, known = split_work(text)
    return work if known and not split_story(text) else ''


def find_answer(text):
    """정리한 글에서 (문제, 답)을 반환한다. 답이 ''이면 쓴 것이 없고, None이면 썼지만 하나로 정할 수 없다.

    구하는 문자는 '상수 a'의 a, 없으면 문제에 있는 x가 아닌 문자, 그것도 없으면 x다.
    """
    if story := split_story(text):  # 여기서 읽은 답은 사진에서 따로 읽은 답을 확인할 때 쓴다
        return story.problem, say_values(read_values(story.final)) or (None if story.final or story.work else '')
    problem, work, known = split_work(text)
    if not known:
        return problem, None
    if sign := re.search(r'\s*\(([O0o○ㅇX×x✕])\)$', problem):
        return problem[:sign.start()], SIGNS[sign[1]]
    if not work:
        return problem, None if is_joined(problem) else ''
    letters = set(re.findall('[a-z]', problem)) - {'x'}
    asked = re.search(r'상수\s*([a-z])', problem)
    letter = asked[1] if asked else letters.pop() if len(letters) == 1 else 'x'
    # '3a=-6'이나 '10+a=14'의 a는 답이 아니다. 손글씨 등호는 쌍점으로 읽히기도 한다
    values = re.findall(rf'(?<![\w)+\-*/×÷^.]){letter}\s*[=:]\s*({VALUE})(?![\w(+\-×÷^/]|\.\d)', work)
    if not values and '=' in problem:
        # 손글씨 x가 2나 곱하기로 읽혀 마지막 줄이 '2=-6'이 되었거나, 답을 '3'처럼 수만 쓴 것이다. 세 자리 수만 있으면 쪽 번호일 수 있어 받지 않는다
        misread = r'[2X×]\s*[=:]\s*' if letter == 'x' else '(?!)'
        last = re.fullmatch(rf'{misread}({VALUE})|(?![-+]?\d{{3}})({VALUE})', work.split('\n')[-1].strip())
        return problem, last and (last[1] or last[2])
    # 'x=6/2' 다음에 'x=3'처럼 같은 값을 다시 쓴 것은 답이 하나다. 값이 다르면 어느 것이 답인지 정하지 않는다
    return problem, values[-1] if len({to_number(value) for value in values}) == 1 else None
