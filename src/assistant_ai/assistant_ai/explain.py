"""OCR이 읽은 계산식을 풀어 답, 힌트(1~2문장), 풀이(최대 5문장), 판서할 수식을 만든다. ROS와 외부 API를 사용하지 않는다.

정수·소수·분수의 사칙연산과 거듭제곱만 다룬다. 분수로 정확히 계산하므로 답이 어림값이 되지 않는다.
"""
import re
from fractions import Fraction
from math import prod

NUMBER = r'\d+/\d+|\d+\.\d+|\d+'
FACTOR = re.compile(rf'(?:\((?P<inside>[+-]?(?:{NUMBER}))\)|(?P<bare>{NUMBER}))(?:\^(?P<power>\d+))?')


def clean(latex):
    """OCR의 LaTeX를 '(-9/20)÷(-6)^2' 꼴로 바꾼다. 등호가 있으면 앞쪽만 쓴다."""
    text = re.sub(r'\\\[|\\\]|\\\(|\\\)|\$|\\[,;! ]|\\(?:left|right|[Bb]igg?[lr]?|underline)(?![a-zA-Z])|\s', '', latex)
    text = re.sub(r'\\[dt]?frac\{(\d+)\}\{(\d+)\}', r'\1/\2', text)
    text = text.replace(r'\div', '÷').replace(r'\times', '×').replace('{', '').replace('}', '').split('=')[0]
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
    lines = [re.sub(r'(\d+)/(\d+)', r'\\frac{\1}{\2}', text) for text in lines]
    lines = [re.sub(r'\((-\\frac[^)]*)\)', r'\\left(\1\\right)', text) for text in lines]  # 괄호를 분수 높이에 맞춘다
    kept = [text for index, text in enumerate(lines) if text not in lines[:index]]
    return kept[:1] + ['=' + text for text in kept[1:]]


def explain(latex):
    """식을 풀어 (답, 힌트, 풀이 문장 목록, 판서할 줄 목록)을 반환한다. 다룰 수 없거나 0으로 나누는 식이면 None이다."""
    terms = parse(clean(latex))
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
        if minus:
            steps.append(f'곱하는 음수가 {minus}개이므로 답의 부호는 {"-" if minus % 2 else "+"}입니다.')
            hints.append('음수가 몇 개인지 세어 답의 부호를 먼저 정하세요.')
        steps.append(f'숫자끼리 곱하고 약분하면 답은 {answer}입니다.')
    else:
        if any(len(factors) > 1 for _, factors in terms):
            steps.append(f'곱셈과 나눗셈을 먼저 하면 {join_terms([(sign, show(value)) for sign, value in results])}입니다.')
            hints.append('덧셈과 뺄셈은 맨 나중에 하세요.')
        steps.append(f'앞에서부터 차례로 계산하면 답은 {answer}입니다.')
    return str(answer), ' '.join(hints or ['앞에서부터 차례로 계산해 보세요.']), steps, write_lines(flat, results, answer)
