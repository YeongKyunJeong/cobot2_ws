"""문장으로 된 문제의 글을 인쇄된 문제와 학생이 쓴 마지막 답으로 나누고, 답을 정답과 견준다. 글만 다룬다.

마지막 물음의 답만 본다. 도중에 세운 식은 맞았는지 보지 않는다(2026-12-31 결정).
"""
import re
from collections import namedtuple
from fractions import Fraction

from assistant_ai.choices import MARKS

# problem은 인쇄된 문제, final은 마지막 물음 뒤에 쓴 글, work는 그 앞에 쓴 글
Story = namedtuple('Story', 'problem final work')
ASKED = re.compile(r'구하(?:[시지][오요]|기|여라)\s*[.,]?')  # 서술형은 채점 기준 줄의 '…구하기' 옆에 답을 쓴다
END = re.compile(r'[시지][오요]\s*[.,]?')
LEAST_HANGUL = 15  # 한글이 이보다 적으면 '-3보다 5만큼 큰 수를 구하시오'처럼 바로 계산하는 문제다
VALUE = r'[-+]?\d+(?:\.\d+)?(?:/\d+)?'
UNIT = r'(?:[가-힣]{1,3}|[a-zA-Z%]{1,2}(?:\^?[23])?)?'


def drop_printed(text):
    """물음 뒤의 글에서 책에 인쇄된 것을 뺀다. 말풍선의 도움말('연속하는 세 정수 → x, x+1'), 빈 네모 칸(□)이 있는 줄, '방정식 세우기:' 같은 이름표다."""
    text = re.sub(r'(?:^[^\n\d]*\n)?^\s*(?:[→➔➜➡⇒]|또는).*$', '', text, flags=re.M)
    return '\n'.join(line for line in text.split('\n') if '□' not in line and not re.fullmatch(r'[가-힣\s]+:', line.strip()))


def split_story(text):
    """vote.tidy로 정리한 글을 Story로 나눈다. 문장으로 된 문제가 아니면 None이다.

    인쇄된 문제는 첫 '…구하시오.'까지다. (1), (2)가 있으면 물음마다 '…시오.'까지가 인쇄된 글이고 그 뒤는 학생이 쓴 글이다.
    """
    if any(mark in text for mark in MARKS) or not (asked := list(ASKED.finditer(text))):
        return None
    before, final = text[:asked[-1].end()], drop_printed(text[asked[-1].end():]).strip()
    parts = re.split(r'^(?=\(\d\))', before, flags=re.M)
    printed, work = [], []
    if len(parts) > 1:
        for part in parts[1:]:
            ends = list(END.finditer(part))
            cut = ends[-1].end() if ends else len(part)
            printed.append(part[:cut].strip())
            work.append(drop_printed(part[cut:]).strip())
        printed.insert(0, parts[0].strip())
    else:
        first = next((found for found in asked if not found[0].startswith('구하기')), asked[-1])
        printed, work = [before[:first.end()].strip()], [before[first.end():].strip()]
    problem = '\n'.join(printed)
    if len(re.findall('[가-힣]', problem)) < LEAST_HANGUL or '=' in problem:
        return None
    return Story(problem, final, '\n'.join(filter(None, work)))


def read_values(text):
    """학생이 쓴 글에서 답으로 볼 [(이름, 수)]를 차례로 찾는다. 이름이 없으면 빈 글이다. '2x=16'이나 '닭:13-x' 같은 풀이는 뺀다.

    예: '소:8마리 닭:5마리' → [('소', 8), ('닭', 5)], '2x=16\\nx=8' → [('x', 8)], '24+1=25' → [('', 25)]
    """
    found = []
    for part in re.split(r'[\n,]|(?<=[가-힣]) +(?=[가-힣])', text):
        part = re.sub(r'^(?:정?답|따라서|그러므로)[:=]?', '', re.sub(r'[\s∴"\'.]+(?!\d)|\s', '', part))
        name, sign, right = re.fullmatch(r'(?:(.*)([=:]))?(.*)', part).groups()
        amount = re.fullmatch(rf'([가-힣]*?)({VALUE}){UNIT}', right)
        # 등호 왼쪽은 문자 하나나 이름, 또는 수만 있는 계산이어야 답이다
        if not amount or sign and not re.fullmatch(r'[a-z]|[가-힣]+|[-+×÷/().\d]+', name) or sign and amount[1]:
            continue
        name = name if sign and not re.search(r'\d', name) else amount[1]
        try:
            found.append((name, Fraction(amount[2])))
        except (ValueError, ZeroDivisionError):  # '20.1/2'처럼 소수와 분수가 섞여 읽혔거나 분모가 0이다
            continue
    return found


def say_values(values):
    """[(이름, 수)]를 한 줄로 적는다. 문자 이름은 뺀다. 예: [('소', 8), ('닭', 5)] → '소 8, 닭 5', [('x', 3)] → '3'"""
    return ', '.join(f'{name} {value}' if re.fullmatch('[가-힣 ]+', name) else str(value) for name, value in values)


def match_values(values, rights):
    """학생 답 [(이름, 수)]가 정답 [(이름, 수)]와 같으면 True, 다르면 False, 알 수 없으면 None이다.

    물은 것이 하나면 마지막에 쓴 수가 답이다. 여러 개면 이름끼리 견주고, 이름이 없으면 물은 순서로 견준다.
    """
    if not values:
        return None
    if len(rights) == 1:
        right, numbers = rights[0][1], [value for _, value in values]
        return True if numbers[-1] == right else None if right in numbers else False
    named = [(name, value) for name, value in values if re.search('[가-힣]', name)]
    values = named or values
    pairs = [(value, right) for word, right in rights for name, value in named if name in re.sub(r'\s', '', word) or re.sub(r'\s', '', word) in name]
    if len(pairs) == len(rights) == len(values):
        return all(value == right for value, right in pairs)
    numbers, wanted = [value for _, value in values], [right for _, right in rights]
    if numbers == wanted:
        return True
    return None if set(numbers) & set(wanted) else False  # 하나만 썼거나 순서가 다르다

