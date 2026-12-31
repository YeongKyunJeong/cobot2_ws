"""객관식 문제의 글을 본문과 선택지로 나누고, 직접 계산해 맞는 번호를 찾는다. ROS와 OCR 모델, LLM을 직접 부르지 않는다.

맞는 선택지가 꼭 하나일 때만 정한다. 글자를 잘못 읽으면 맞는 것이 없거나 둘이 되는 일이 많아 함께 걸러진다.
학생이 체크한 선택지는 글자가 가려져 안 읽히기도 하므로 하나까지는 모르는 채로 다룬다.
"""
import re
from collections import Counter, namedtuple
from fractions import Fraction

from assistant_ai.choices import MARKS
from assistant_ai.equation import EQUATION, MATH, evaluate, find_constants, gap, read_more, root, solve_mark, solve_value
from assistant_ai.process import pick_used

# body는 본문, choices는 ①~⑤의 글 다섯 개(''은 안 읽힌 것), written은 선택지 뒤나 물음 옆에 학생이 더 쓴 글, columns는 한 줄에 놓인 선택지 수(모르면 0)
Multiple = namedtuple('Multiple', 'body choices written columns')
# 선택지마다 맞는지 정하는 물음과 그 이름. 앞에서부터 찾는다. '옳'은 '옮'으로도 읽힌다
ASKS = ((r'일차방정식(?:인|이아닌)것', 'linear'), (r'항등식(?:인|이아닌)것|모든x의값에대하여항상참', 'identity'), (r'안의수가.*방정식의해|방정식중(?:에서)?,?해가x=[-+]?[\d./]+(?:인|[이가]아닌)것', 'solution'),
        (r'이항한것', 'move'), (r'등식으로나타낸것', 'write'), (r'[옳옮](?:은|지.{1,2}은)것', 'true'))
OPPOSITE = re.compile(r'(?:아닌|[옳옮]지.{1,2}은|틀린|잘못된)것은')
AMOUNT = re.compile(r'(?:[a-z]=)?([-+]?\d+(?:\.\d+)?(?:/\d+)?)(?:[가-힣]{1,3}|[a-z]{1,2}(?:\^[23])?)?')  # '-7/5', 'x=24', '14cm', '3개'


def drop_badge(text):
    """번호 옆 장식('실수 주의', '서술형', '출제율 85%')을 읽은 짧은 첫 줄을 뺀다."""
    first, _, rest = text.strip().partition('\n')
    return rest.strip() if rest.strip() and len(first) < 8 and not re.search('[-+=×÷?]', first) else text.strip()


def find_columns(tail):
    """선택지 글에서 한 줄에 놓인 선택지 수(1, 2, 3, 5)를 찾는다. 빠진 번호가 있어 둘 이상이 맞거나 모르는 배치면 0이다."""
    rows = [marks for line in tail.split('\n') if (marks := re.findall(f'[{MARKS}]', line))]
    fits = []
    for columns in (1, 2, 3, 5):
        lines = [MARKS[start:start + columns] for start in range(0, 5, columns)]
        fits += [columns] if [seen for line in lines if (seen := [mark for mark in line if mark in tail])] == rows else []
    return fits[0] if len(fits) == 1 else 0


def split_multiple(text):
    """vote.tidy로 정리한 글을 Multiple로 나눈다. 선택지 ①~⑤가 하나씩 있지 않으면 None이다. 하나까지는 빠져도 된다."""
    found = [found.start() for found in re.finditer(f'[{MARKS}]', text)]
    starts = next((found[-count:] for count in (5, 4) if len({text[start] for start in found[-count:]}) == count), None)
    if not starts:
        return None
    body, tail, written = drop_badge(text[:starts[0]]), text[starts[0]:], []
    if beside := re.search(r'(?<=\?)[ \t]*([①-⑤1-5])[ \t]*$', body, re.M):  # '…아닌 것은? 5'의 5는 학생이 쓴 답이다
        body, written = body[:beside.start()] + body[beside.end():], [beside[1]]
    marks, contents = re.findall(f'[{MARKS}]', tail), [part.strip() for part in re.split(f'[{MARKS}]', tail)[1:]]
    lines = contents[-1].split('\n')
    count = 1
    while count < len(lines) and re.search('[가-힣]', lines[0]) and re.search('[가-힣→]', lines[count]):
        count += 1  # 마지막 선택지는 문장일 때만 다음 줄로 이어진다. 그 밖의 줄은 학생이 쓴 풀이다
    contents[-1], written = '\n'.join(lines[:count]), written + [line for line in lines[count:] if line.strip()]
    columns = find_columns(tail)
    if columns == 5 or columns == 1 and max(map(len, contents)) < 10:
        columns = 0  # 짧은 선택지는 읽으면서 두 줄이 한 줄로 이어지거나, 한 줄이 여러 줄로 나뉘기도 한다
    known = dict(zip(marks, contents))
    return Multiple(body, tuple(known.get(mark, '') for mark in MARKS), '\n'.join(written), columns)


def join_multiple(body, choices):
    """본문과 선택지 다섯 개를 한 글로 합친다. 선택지는 한 줄에 하나씩 적는다."""
    return '\n'.join([body, *(mark + choice for mark, choice in zip(MARKS, choices))])


def squeeze(text):
    """비교하고 계산하기 좋게 띄어쓰기와 끝의 마침표를 없애고, 한글 물음에서 잘못 읽히는 마침표를 쉼표로 맞춘다."""
    return re.sub(r'(?<=[가-힣a-z])\.(?=[a-z가-힣])', ',', re.sub(r'\s', '', text)).rstrip('.')


def read_amount(text):
    """선택지나 답의 수를 단위를 떼고 Fraction으로 읽는다. 수 하나가 아니면 None이다. 예: 'x=24' → 24, '14cm' → 14"""
    found = AMOUNT.fullmatch(squeeze(text))
    try:
        return Fraction(found[1]) if found else None
    except ZeroDivisionError:
        return None


def put_root(problem):
    """'다음 방정식 중 해가 x=2인 것은?'의 선택지마다 '[2]'를 붙여 '[ ] 안의 수가 해인 것은?'과 같게 만든다. 다른 물음이면 그대로다."""
    found = re.search(r'방정식중(?:에서)?,?해가x=([-+]?[\d./]+)', squeeze(problem.body))
    return problem._replace(choices=[f'{choice} [{found[1]}]' if choice else '' for choice in problem.choices]) if found else problem


def restate(body):
    """객관식 물음을 equation.solve_value가 아는 주관식 문제로 바꾼다. 모르는 물음이면 빈 글이다.

    예: '일차방정식 2x=6을 풀면?' → '2x=6', '다음 비례식을 만족시키는 x의 값은? 1:x=2:3' → '비례식1:x=2:3를만족시키는x의값을구하시오'
    """
    text, value = squeeze(body), '값을구하시오'
    if found := re.fullmatch(rf'(?:일차)?방정식{EQUATION}(?:[을를]풀면|의해는)\?', text):
        return found[1]
    if found := re.fullmatch(rf'(?:다음을)?{MATH}[을를](?:계산하면|계산한값은)\?', text) or re.fullmatch(rf'다음(?:식)?을계산하면\?{MATH}', text):
        return found[1]
    if found := re.fullmatch(rf'(?:다음)?비례식을만족시키는x의값은\?({MATH}:{MATH}={MATH}:{MATH})', text):
        return f'비례식{found[1]}를만족시키는x의{value}'
    if found := re.fullmatch(rf'(?:다음)?두일차방정식의해가서로같을때,?상수([a-z])의값은\?{EQUATION},{EQUATION}', text):
        return f'두일차방정식{found[2]},{found[3]}의해가서로같을때,상수{found[1]}의{value}'
    return re.sub(r'값은\?$', value, text) if re.search(r'(?<!절댓)값은\?$', text) else ''


def find_value(body):
    """값을 묻는 객관식의 답을 계산한다. 모르는 물음이면 None이다."""
    text = squeeze(body)
    try:
        if found := re.fullmatch(rf'등식{EQUATION}[이가]?x에대한항등식일때,?상수[a-z],[a-z]에대하여([-+a-z\d/()]+)의값은\?', text):
            known = find_constants(found[1])
            return evaluate(found[2], known) if known else None
        if found := re.fullmatch(rf'(?:일차)?방정식{EQUATION}의해가x=([a-z])이고,?(?:일차)?방정식{EQUATION}의해가x=([a-z])일때,?([-+a-z\d/()]+)의값은\?', text):
            return evaluate(found[5], {found[2]: root(gap(found[1]), 'x'), found[4]: root(gap(found[3]), 'x')})
        return solve_value(plain) if (plain := restate(body)) else None
    except (ValueError, ZeroDivisionError):
        return None


def is_same(first, second):
    """두 등식의 뜻이 같은지 판단한다. 한쪽으로 모은 식이 0이 아닌 수의 곱만큼만 다르면 같다. 예: '5x=5500'과 'x=1100'"""
    one, other = gap(first), gap(second)
    return bool(one) and set(one) == set(other) and len({other[key] / one[key] for key in one}) == 1


def judge(choice, kind):
    """선택지 하나가 물음에 맞는지 정한다. 맞으면 'O', 아니면 'X', 알 수 없으면 None이다."""
    text = squeeze(choice)
    try:
        if kind == 'move':  # 이항은 등호 반대쪽으로 부호를 바꿔 옮기는 것이라 한쪽으로 모은 식이 그대로다
            before, after = text.split('→')
            return 'O' if gap(before) == gap(after) else 'X'
        if kind == 'true' and not re.search('이면', text):  # '-3보다 5만큼 큰 수 → (-3)+(+5)=2'처럼 이어 쓴 것이 모두 같은 수인지 본다
            values = {evaluate(read_more(part) or part) for part in re.split('[→=]', text)}
            return ('O' if len(values) == 1 else 'X') if re.search('[→=]', text) else None
        return solve_mark(text, kind)
    except (ValueError, ZeroDivisionError):
        return None


def pick_extreme(body, choices):
    """'가장 큰 수', '나머지 넷과 다른 하나'처럼 선택지끼리 견주는 물음에 맞는 선택지를 표시한 목록을 반환한다. 모르는 물음이면 빈 목록이다."""
    text = squeeze(body)
    asked = re.fullmatch(r'다음중(?:계산결과[가를]|수중)?(절댓값이)?(?:(?:나머지넷과다른(하나|것))|가장(큰|작은)(?:수|것))는?은?\?', text)
    if not asked:
        return []
    try:  # 안 읽힌 선택지가 있으면 견줄 수 없다. 빈 글은 ValueError다
        numbers = [abs(value) if asked[1] else value for value in (evaluate(squeeze(choice)) for choice in choices)]
    except (ValueError, ZeroDivisionError):
        return []
    if asked[2]:
        counts = Counter(numbers)
        return [counts[number] == 1 for number in numbers] if len(counts) == 2 else []
    return [number == (max if asked[3] == '큰' else min)(numbers) for number in numbers]


def find_right(text, tell=None, chosen=''):
    """객관식 글의 맞는 번호(①~⑤)를 찾는다. 맞는 것이 꼭 하나가 아니거나 모르는 물음이면 None이다.

    tell은 story.Teller다. 주면 문장을 식으로 옮겨야 하는 문제도 푼다. chosen은 학생이 고른 번호다. 안 읽힌 선택지 하나를 뺀
    넷이 모두 답이 아니고 학생이 고른 것이 그 하나면, 체크에 가려 안 읽힌 그 선택지가 맞는 것으로 본다.
    """
    if not (problem := split_multiple(text)):
        return None
    asked, problem = squeeze(problem.body), put_root(problem)
    kind = next((name for words, name in ASKS if re.search(words, asked)), '')
    if kind == 'write':
        good = check_writing(problem.choices, tell)
    elif kind:
        good = [judge(choice, kind) for choice in problem.choices]
    elif fits := pick_used(problem.body, problem.choices) or pick_extreme(problem.body, problem.choices):
        good = ['O' if fit else 'X' for fit in fits]
    else:
        value = find_value(problem.body)
        if value is None and tell:
            told = tell.solve(problem.body)
            value = told[0][1] if told and len(told) == 1 else None
        amounts = [read_amount(choice) for choice in problem.choices]
        good = [None if None in (value, amount) else 'O' if amount == value else 'X' for amount in amounts]
    hidden = [mark for mark, choice in zip(MARKS, problem.choices) if not choice]
    if any(one is None and mark not in hidden for mark, one in zip(MARKS, good)) or len(good) < 5:
        return None
    wanted = 'X' if kind and OPPOSITE.search(asked) else 'O'
    fits = [mark for mark, one in zip(MARKS, good) if one == wanted and mark not in hidden] or [mark for mark in hidden if mark == chosen]
    return fits[0] if len(fits) == 1 else None


def check_writing(choices, tell):
    """'문장 → 등식' 꼴인 선택지마다 문장만 보고 세운 식과 적힌 식의 뜻이 같은지 본다."""
    pairs = [[part.strip() for part in choice.split('→')] for choice in choices if choice]
    written = tell.write([pair[0] for pair in pairs]) if tell and all(len(pair) == 2 for pair in pairs) else None
    if not written:
        return []
    try:
        good = iter(['O' if is_same(squeeze(pair[1]), mine) else 'X' for pair, mine in zip(pairs, written)])
    except (ValueError, ZeroDivisionError):
        return []
    return [next(good) if choice else None for choice in choices]
