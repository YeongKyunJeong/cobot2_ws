"""OCR이 읽은 계산식을 풀어 답, 힌트(1~2문장), 풀이(최대 5문장), 판서할 수식을 만든다. ROS와 외부 API를 사용하지 않는다.

정수·소수·분수의 사칙연산과 거듭제곱, 괄호로 묶은 계산을 다룬다. 분수로 정확히 계산하므로 답이 어림값이 되지 않는다.
"""
import re
from fractions import Fraction
from math import prod

from assistant_ai.equation import parse as calculate

NUMBER = r'\d+/\d+|\d+\.\d+|\d+'
POWER = r'[1-9](?!\d)'  # 지수는 한 자리만 다룬다. 교재에서 가장 큰 지수는 7이고, 잘못 읽은 아주 큰 지수는 계산이 끝나지 않는다
FACTOR = re.compile(rf'(?:\((?P<inside>[+-]?(?:{NUMBER}))\)|(?P<bare>{NUMBER}))(?:\^(?P<power>{POWER}))?')
GROUP = re.compile(rf'\((?![+-]?(?:{NUMBER})\))')  # 수 하나가 아니라 계산을 묶은 괄호의 시작


def clean(latex):
    """OCR의 LaTeX를 '(-9/20)÷(-6)^2' 꼴로 바꾼다. 등호가 있으면 앞쪽만 쓴다."""
    text = re.sub(r'\\\[|\\\]|\\\(|\\\)|\$|\\[,;! ]|\\(?:left|right|[Bb]igg?[lr]?|underline)(?![a-zA-Z])|\s', '', latex)
    text = re.sub(r'\\[dt]?frac\{(\d+)\}\{(\d+)\}', r'\1/\2', text)
    text = re.sub(r'\^\{(\w+)\}', r'^\1', text.replace(r'\div', '÷').replace(r'\times', '×').split('=')[0])
    text = re.sub(r'\\?[}\]]', ')', re.sub(r'\\?[{\[]', '(', text))  # 중괄호와 대괄호로 묶은 계산도 괄호다
    return re.sub(r'(?<=\d),(?=\d)', '.', text)  # 2.1을 2,1로 읽는 일이 잦다


def parse(text):
    """식을 [(부호, [(연산, 적힌 수, 지수)])]인 항의 목록으로 나눈다. 다룰 수 없는 식이면 None이다."""
    terms, place, sign, operator = [], 0, 1, '×'
    if text.startswith(('+', '-')):
        sign, place = (-1 if text[0] == '-' else 1), 1
    factors = []
    while found := FACTOR.match(text, place):
        factors.append((operator, found['inside'] or found['bare'], int(found['power'] or 1)))
        place = found.end()
        if place == len(text):
            return [*terms, (sign, factors)]
        mark, place = text[place], place + 1
        if mark in '×÷':
            operator = mark
        elif mark in '+-':
            terms.append((sign, factors))
            sign, factors, operator = (-1 if mark == '-' else 1), [], '×'
        else:
            return None
    return None


def show(value, first=False):
    """분수를 글자로 바꾼다. 음수는 식의 맨 앞이 아니면 괄호로 묶는다."""
    return f'({value})' if value < 0 and not first else str(value)


def join_terms(terms):
    """[(부호, 글자)]를 이어 식 하나로 만든다."""
    text = ''.join(f' {"-" if sign < 0 else "+"} {part}' for sign, part in terms)
    return ('-' if terms[0][0] < 0 else '') + text[3:]


def write_lines(flat, results, answer):
    """판서할 수식 줄을 LaTeX로 만든다. 나눗셈은 역수의 곱셈으로, 분수는 세로로, 곱하거나 더하는 음수는 괄호로 쓴다."""
    def line(terms):
        """[(부호, 수 목록)]을 식 하나로 만든다. 식 맨 앞에 혼자 있는 음수만 괄호를 뺀다."""
        return join_terms([(sign, '×'.join(show(value, first=not index and sign > 0 and len(numbers) == 1)
                                           for value in numbers))
                           for index, (sign, numbers) in enumerate(terms)]).replace(' ', '')
    lines = [line(flat), line([(sign, [value]) for sign, value in results]) if len(flat) > 1 else str(answer), str(answer)]
    kept = [text for index, text in enumerate(lines) if text not in lines[:index]]
    return [to_board(text) for text in kept[:1] + ['=' + text for text in kept[1:]]]


def to_board(text):
    """수식 한 줄을 보드에 쓸 LaTeX로 바꾼다. 분수는 세로로 쓰고, 분수를 묶은 괄호와 절댓값 기호는 분수 높이에 맞춘다."""
    if '\\' in text:
        return text  # 이미 바꾼 줄이다
    while end := re.search(r'\)/(\d+)', text):  # '(4x-2)/6'처럼 식을 수로 나눈 것
        start = next(place for place in range(end.start(), -1, -1) if text[place:end.start() + 1].count('(') == text[place:end.start() + 1].count(')'))
        text = f'{text[:start]}\\frac{{{text[start + 1:end.start()]}}}{{{end[1]}}}{text[end.end():]}'
    text = re.sub(r'\((\d+/\d+)\)(?!\^)', r'\1', text)
    text = re.sub(r'(\d+)/(\d+)', r'\\frac{\1}{\2}', text)
    return re.sub(r'\|(-?\\frac[^|]*)\|', r'\\left|\1\\right|', re.sub(r'\((-?\\frac[^)]*)\)', r'\\left(\1\\right)', text))


def open_groups(text):
    """괄호로 묶은 계산을 안쪽부터 풀어 (괄호가 없어진 식, 거듭제곱 문장, 괄호마다의 '식 = 값')을 반환한다."""
    def wrap(value):
        """계산한 값을 식에 다시 넣을 글자로 바꾼다."""
        return f'({value})' if value < 0 or value.denominator > 1 else str(value)
    powers, groups = [], []

    def raise_power(found):
        """거듭제곱 하나를 값으로 바꾸고 적어 둔다."""
        value = Fraction(found[1] or found[2]) ** int(found[3])
        powers.append(f'{found[0]} = {value}')
        return wrap(value)

    def work_out(found):
        """가장 안쪽 괄호 하나를 값으로 바꾸고 적어 둔다."""
        value = calculate(found[1]).get('', Fraction(0))
        groups.append(f'{found[1]} = {value}')
        return wrap(value)
    text = re.sub(rf'(?:\(([+-]?(?:{NUMBER}))\)|({NUMBER}))\^({POWER})', raise_power, text)
    while (changed := re.sub(GROUP.pattern + rf'((?:[^()]|\([+-]?(?:{NUMBER})\))+)\)', work_out, text)) != text:
        text = changed
    return text, powers, groups


def explain_groups(text):
    """괄호로 묶은 계산이 있는 식을 explain과 같은 꼴로 푼다. 다룰 수 없으면 None이다."""
    text = re.sub(r'(?<=\))/1(?!\d)', '', text)
    try:
        flat, powers, groups = open_groups(re.sub(r'(?<=\))/|/(?=\()', '÷', text))
        right = calculate(text).get('', Fraction(0))
    except (ValueError, ZeroDivisionError):
        return None
    groups = [group for group in groups if len(set(group.replace('(', '').replace(')', '').split(' = '))) > 1]
    if GROUP.search(flat):
        return None  # 괄호 짝이 맞지 않는다
    steps = [f'거듭제곱을 먼저 계산하면 {", ".join(powers)}입니다.'] if powers else []
    solved = explain(flat)
    if solved:
        answer, _, rest, lines = solved
    elif re.fullmatch(rf'\(?-?(?:{NUMBER})\)?', flat):  # 식 전체가 괄호 하나였다
        answer, rest, lines = str(right), [f'따라서 답은 {right}입니다.'], [to_board(str(right))]
    else:
        return None
    if answer != str(right) or not (groups or powers):
        return None
    told = [f'{"그다음 괄호" if index else "괄호"} 안을 {"" if index else "먼저 "}계산하면 {group}입니다.' for index, group in enumerate(groups)]
    lines = [to_board(group.replace(' ', '')) for group in groups][-(3 - len(lines)):] * (len(lines) < 3) + lines  # 남는 줄에 괄호 계산을 쓴다
    if len(steps) + len(told) + len(rest) > 5:
        told = [f'괄호 안을 안쪽부터 계산하면 {", ".join(groups)}입니다.']
    if len(steps) + len(told) + len(rest) > 5:
        rest = [step for step in rest if '역수의 곱셈' not in step]
    if len(steps) + len(told) + len(rest) > 5:
        return None
    hint = '거듭제곱을 먼저 계산하고, 괄호는 안쪽부터 풀어 보세요.' if powers else '괄호 안을 안쪽부터 먼저 계산해 보세요.'
    return answer, hint + ' 그다음 곱셈과 나눗셈을 하고, 덧셈과 뺄셈은 맨 나중에 하세요.', [*steps, *told, *rest], lines


def explain(latex):
    """식을 풀어 (답, 힌트, 풀이 문장 목록, 판서할 줄 목록)을 반환한다. 다룰 수 없거나 0으로 나누는 식이면 None이다."""
    text = clean(latex)
    if GROUP.search(text):
        return explain_groups(text)
    terms = parse(text)
    if not terms:
        return None
    everything = [factor for _, factors in terms for factor in factors]
    if len(everything) == 1 and everything[0][2] == 1:
        return None  # 수 하나는 계산식이 아니다
    if any('/' in number and int(number.split('/')[1]) == 0 for _, number, _ in everything):
        return None
    if any(mark == '÷' and Fraction(number) == 0 for mark, number, _ in everything):
        return None
    decimals = [number.lstrip('+') for _, number, _ in everything if '.' in number]
    powers = [(number.lstrip('+'), power) for _, number, power in everything if power > 1]
    divides = [number for mark, number, _ in everything if mark == '÷']
    values = [(sign, [(mark, Fraction(number) ** power) for mark, number, power in factors])
              for sign, factors in terms]
    flat = [(sign, [value if mark == '×' else 1 / value for mark, value in factors]) for sign, factors in values]
    results = [(sign, prod(numbers)) for sign, numbers in flat]
    answer = sum(sign * value for sign, value in results)
    steps, tips = [], []
    if decimals:
        steps.append(f'소수를 분수로 바꾸면 {", ".join(f"{number} = {Fraction(number)}" for number in decimals)}입니다.')
        tips.append(('소수를 분수로 바꾸고', '소수를 분수로 바꿔'))
    if powers:
        listed = ', '.join(f'{f"({number})" if number[0] == "-" or "/" in number else number}^{power} = '
                           f'{Fraction(number) ** power}' for number, power in powers)
        steps.append(f'거듭제곱을 먼저 계산하면 {listed}입니다.')
        tips.append(('거듭제곱을 먼저 계산하고', '거듭제곱을 먼저 계산해'))
    if divides:
        changed = join_terms([(sign, ' × '.join(show(value) for value in numbers)) for sign, numbers in flat])
        steps.append(f'나눗셈을 역수의 곱셈으로 바꾸면 {changed}입니다.')
        tips.append(('', '나눗셈은 역수의 곱셈으로 바꿔'))
    hints = [', '.join([more for more, _ in tips[:-1]] + [tips[-1][1]]) + ' 보세요.'] if tips else []
    if len(terms) == 1:
        minus = sum(value < 0 for value in flat[0][1]) + (terms[0][0] < 0)
        if minus and answer:
            steps.append(f'곱하는 음수가 {minus}개이므로 답의 부호는 {"-" if minus % 2 else "+"}입니다.')
            hints.append('음수가 몇 개인지 세어 답의 부호를 먼저 정하세요.')
        steps.append(f'숫자끼리 곱하고 약분하면 답은 {answer}입니다.' if answer else '어떤 수에 0을 곱해도 0이므로 답은 0입니다.')
        hints += [] if answer else ['곱하는 수 가운데 0이 있는지 살펴보세요.']
    else:
        if any(len(factors) > 1 for _, factors in terms):
            steps.append(f'곱셈과 나눗셈을 먼저 하면 {join_terms([(sign, show(value)) for sign, value in results])}입니다.')
            hints.append('덧셈과 뺄셈은 맨 나중에 하세요.')
        steps.append(f'앞에서부터 차례로 계산하면 답은 {answer}입니다.')
    if decimals and answer.denominator > 1 and not 10 ** 6 % answer.denominator:
        steps[-1] = steps[-1].replace('입니다.', f', 소수로는 {float(answer):g}입니다.')
    return str(answer), ' '.join(hints or ['앞에서부터 차례로 계산해 보세요.']), steps, write_lines(flat, results, answer)
