"""GPT가 쓴 칠판 식을 로봇이 보드에 쓸 수 있는 줄로 바꾼다. ROS와 모델을 부르지 않는다.

로봇의 글씨체에는 한글이 없고, 한 줄이라도 쓸 수 없으면 판서 전체를 거절한다(assistant_robot의 board_check).
그래서 '가로:' 같은 이름표와 단위는 떼어 내고, 그래도 쓸 수 없는 줄과 계산이 틀린 줄은 미리 뺀다.
"""
import operator
import re

from assistant_ai.compare import BROKEN
from assistant_ai.equation import gap, measure, root
from assistant_ai.explain import to_board
from assistant_ai.solution import MOST_LINES
from assistant_ai.story import plain

WRITABLE = re.compile(r'(?!.*(?:GCD|LCM))[0-9A-Za-z+\-×÷=()/.,:|…→^<>≤≥≠π%]+')  # 로봇의 글씨체에 있는 글자다. GCD와 LCM은 중학교에서 쓰지 않는 이름이다
MOST_WIDE = 19  # 한 줄의 폭(글자 높이의 배수). 로봇의 가장 작은 글씨 14mm로 270mm 안에 쓸 수 있는 폭이 19.3이다
WIDTHS = {**dict.fromkeys('.,:|()', 0.35), '^': 0}  # 로봇 글씨체에서 잰 폭. 나머지는 숫자와 문자가 0.75, 연산자가 0.95다
HOLDS = {'=': operator.eq, '<': operator.lt, '>': operator.gt, '≤': operator.le, '≥': operator.ge, '≠': operator.ne}
SIGNS = (('\\times', '×'), ('\\div', '÷'), ('<=', '≤'), ('>=', '≥'), ('->', '→'), ('...', '…'), ('*', '×'), ('²', '^2'), ('³', '^3'), ('℃', '도'))
NAMES = (  # (보드에서 뺄 것, 대신 쓸 것). 차례대로 바꾼다
    (r'^\s*(?:[ㄱ-ㅎ][.:)]|[①-⑤㉠-㉤])\s*', ''),  # 'ㄴ. (-4)÷(-2)=2'
    (r'\s*(?:또는|일 ?때|이면)\s*,?\s*(?=[^가-힣]*=)', ', '),  # 'a=4 또는 a=-4'
    (r'(?:(?<=\d)\s*(?:[가-힣]{1,3}|km|cm|kg|g)|\s+(?:km|cm|kg|g))(?:\^?[23])?(?=\s*(?:$|[,=+\-×÷)]))', ''),  # '=80명', '60x km'
    (r'(^|,)\s*[가-힣][가-힣 ]*\s(?=[-\d(|A-Za-z])', r'\1 '),  # '가로 96÷24=4, 세로 72÷24=3'
    (r'^[^:=]*[가-힣][은는]\s+', ''),  # '6의 약수는 1, 2, 3, 6'
    (r'^[^:=]*[가-힣][^:=]*[:=]\s*|(?<=,)\s*[가-힣][^:=,]*:\s*(?=[^,]*=)', ''),  # '남학생: 200×2/5=80'
)


def write_line(equation):
    """식 하나를 보드에 쓸 LaTeX로 바꾼다. x/12나 a/b처럼 문자가 있는 분수도 세로로 쓴다."""
    return re.sub(r'(?<![\w}])(\d*[a-zA-Z]|\d+)/(\d+|[a-zA-Z])(?!\w)', r'\\frac{\1}{\2}', to_board(equation))


def holds(left, sign, right):
    """두 쪽이 sign으로 이어질 수 있는지 본다. 문자의 값에 달렸거나 읽을 수 없는 꼴이면 True다. 예: 'x+1=x+2'는 어떤 x로도 참이 아니므로 False"""
    try:
        if sign == '=' and re.search('[a-z]', left + right):
            return set(gap(f'{left}={right}')) != {''}
        return HOLDS[sign](measure(left), measure(right))
    except BROKEN:
        return True


def is_true(line):
    """판서할 줄의 계산이 맞는지 본다. 쉼표로 나눈 식마다 등호나 부등호로 이은 양쪽을 차례로 견준다."""
    parts = [re.split('([=<>≤≥≠])', part) for part in re.split(r',(?![^()]*\))', line)]
    return all(holds(left, sign, right) for part in parts for left, sign, right in zip(part[::2], part[1::2], part[2::2]))


def drop_names(line):
    """판서할 줄에서 보드에 쓸 수 없는 이름표와 단위를 뺀다. 식이나 여러 개의 수가 남지 않으면 받은 그대로 반환한다.

    예: '남학생: 200×2/5=80명' → '200×2/5=80', '45의 약수: 1, 3, 5' → '1, 3, 5', '60과 72의 최대공약수: 12'는 그대로
    """
    left = line
    for pattern, new in NAMES:
        left = re.sub(pattern, new, left)
    return left if re.search(r'[=,+×÷<>a-z]|[\d)][-(]', left) else line


def tidy_line(line):
    """GPT가 쓴 칠판 줄 하나를 우리 계산기의 표기로 바꾼다. 예: '넓이 = 1/2 * 4 * 3' → '1/2×4×3', '-12/(-3)=4' → '-12÷(-3)=4'

    '45: 3^2 5'처럼 수를 띄어서만 나눈 줄은 붙이면 다른 수가 되므로 빈 글로 바꾼다.
    """
    for old, new in SIGNS:
        line = line.replace(old, new)
    line = drop_names(line)
    if re.search(r'\d\s+\d', line):
        return ''
    line = re.sub(r'/(?=[-(])', '÷', re.sub(r'\)(?=\d)', ')×', plain(line)))
    return re.sub(r'(?<=[×÷])(-\d+(?:/\d+)?)', r'(\1)', line)


def is_writable(line):
    """로봇이 보드에 쓸 수 있는 글자와 폭이고 계산도 맞는 줄인지 확인한다. 세로로 쓰지 못한 분수('x/2y')가 남은 줄도 쓸 수 없다."""
    wide = sum(WIDTHS.get(one, 0.75 if one.isalnum() else 0.95) for one in line)
    return bool(WRITABLE.fullmatch(line)) and wide <= MOST_WIDE and '/' not in write_line(line) and is_true(line)


def is_chained(before, line):
    """'='로 시작하는 줄이 앞줄의 계산과 이어지는지 본다. 같은 문자로 된 식이면 정리한 결과가 같아야 한다. 문자에 수를 넣은 줄과 읽을 수 없는 줄은 넘어간다.

    예: '3x-(5-(2x-4+x))' 다음의 '=4x-5'는 False다. 맞는 값은 6x-9다(GPT가 실제로 이렇게 썼다).
    """
    one, two = before.split('=')[-1], line[1:].split('=')[0]
    try:
        return set(re.findall('[a-z]', one)) != set(re.findall('[a-z]', two)) or not gap(f'{one}={two}')
    except BROKEN:
        return True


def is_steady(board):
    """GPT가 쓴 칠판 줄들이 서로 맞는지 확인한다. 방정식의 해가 줄마다 다르거나 이어 쓴 계산의 값이 다르면 False다."""
    lines, roots = [line for line in map(tidy_line, board) if is_writable(line)], set()
    for line in lines:
        if line.count('=') == 1 and set(re.findall('[a-z]', line)) == {'x'}:
            try:
                roots.add(root(gap(line), 'x'))
            except BROKEN:
                continue
    return len(roots) < 2 and all(is_chained(before, line) for before, line in zip(lines, lines[1:]) if line.startswith('='))


def make_lines(board, answer=''):
    """GPT가 쓴 칠판 줄들을 보드에 쓸 LaTeX로 바꾼다. 계산이 틀린 줄(-7/3=-2.33)과 쓸 수 없는 줄은 뺀다.

    answer는 수나 식으로 된 답이다. 식에 보이지 않으면 마지막 줄에 답만 따로 쓴다.
    """
    lines = [line for line in map(tidy_line, board) if is_writable(line)]
    if is_writable(answer) and not any(line.endswith(answer) for line in lines):
        lines.append(answer)
    return [write_line(re.sub(r'\^(\d{2,})', r'^{\1}', line)) for line in lines[-MOST_LINES:]]
