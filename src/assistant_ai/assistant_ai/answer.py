"""읽은 글을 인쇄된 문제와 학생이 쓴 풀이로 나누고, 풀이에서 최종 답을 찾는다. ROS와 OCR 모델을 부르지 않는다.

글은 vote.tidy로 정리한 것이어야 한다. 지금은 'x=-6'처럼 문자의 값을 쓰는 답과 괄호 안의 ○, ×만 찾는다.
"""
import re

HANGUL = re.compile('[가-힣]')
VALUE = r'[-+]?\d+(?:\.\d+)?(?:/\d+)?'
SIGNS = {**dict.fromkeys('O0o○ㅇ', 'O'), **dict.fromkeys('X×x✕', 'X')}


def split_work(text):
    """(문제, 풀이, 답을 찾을 수 있는 문제인지)를 반환한다.

    문제는 '…구하시오.'까지이고, 그런 말이 없으면 첫 줄과 이어지는 한글 줄까지다. 나머지는 학생이 쓴 풀이다.
    문제 뒤에 인쇄된 한글 설명이 또 있으면 빈칸을 채우는 문제다. 상자 안의 글씨는 여러 장에서 똑같이 틀리게 읽혀
    (6을 7로) 답을 찾지 않는다. 선택지와 소문항이 있는 문제의 답도 아직 찾지 않는다.
    """
    if len(set(re.findall('[①-⑤]', text))) > 3 or re.search(r'^\(1\)', text, re.M):
        return text, '', False
    if asked := re.search(r'구하[시지][오요]\.?', text):
        problem, work = text[:asked.end()], text[asked.end():]
    else:
        lines = [line for line in text.split('\n') if line.strip()]
        count = 1
        while HANGUL.search(lines[0]) and count < len(lines) and HANGUL.search(lines[count]):
            count += 1
        problem, work = '\n'.join(lines[:count]), '\n'.join(lines[count:])
    return problem.strip(), work.strip(), not HANGUL.search(work)


def find_work(text):
    """정리한 글에서 학생이 쓴 풀이를 반환한다. 인쇄된 설명이 섞여 있어 가려낼 수 없으면 빈 글이다."""
    _, work, known = split_work(text)
    return work if known else ''


def find_answer(text):
    """정리한 글에서 (문제, 답)을 반환한다. 답이 ''이면 쓴 것이 없고, None이면 썼지만 하나로 정할 수 없다.

    구하는 문자는 '상수 a'의 a, 없으면 문제에 있는 x가 아닌 문자, 그것도 없으면 x다.
    """
    problem, work, known = split_work(text)
    if not known:
        return problem, None
    if sign := re.search(r'\s*\(([O0o○ㅇX×x✕])\)$', problem):
        return problem[:sign.start()], SIGNS[sign[1]]
    if not work:
        return problem, ''
    letters = set(re.findall('[a-z]', problem)) - {'x'}
    asked = re.search(r'상수\s*([a-z])', problem)
    letter = asked[1] if asked else letters.pop() if len(letters) == 1 else 'x'
    # '3a=-6'이나 '10+a=14'의 a는 답이 아니다. 손글씨 등호는 쌍점으로 읽히기도 한다
    values = set(re.findall(rf'(?<![\w)+\-*/×÷^.]){letter}\s*[=:]\s*({VALUE})(?![\w(+\-×÷^/.])', work))
    return problem, values.pop() if len(values) == 1 else None
