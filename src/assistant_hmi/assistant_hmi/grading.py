"""학생이 적은 답을 AI 없이 정해진 규칙으로 읽어 정답과 비교한다.

입력은 문제 dict와 학생 답, 출력은 맞았는지 여부다. 읽을 수 없는 답은 오답으로 치지 않고
AnswerError를 내어 다시 적게 한다. 외부 접근은 없으며 답을 코드로 실행하지 않는다.
"""
import re
from fractions import Fraction
from math import gcd

# 키보드와 휴대폰마다 다르게 입력되는 기호를 하나로 맞춘다.
SYMBOLS = str.maketrans({'−': '-', '–': '-', '×': '*', '·': '*', '²': '^2', '³': '^3', ' ': None})
# 항 하나: 부호, 수(소수 또는 분수), 문자, 문자 뒤의 분모. 예: -3/2, 7x, 3x/2
TERM = re.compile(r'([+-]?)(?:([0-9]+\.[0-9]+)|([0-9]+)(?:/([0-9]+))?)?([a-z]?)(?:/([0-9]+))?')


class AnswerError(ValueError):
    """채점할 수 없는 답. 학생에게 보여 줄 안내 문장을 담는다."""


def is_correct(problem, submitted):
    """제출한 답이 맞는지 반환한다. 읽을 수 없으면 AnswerError를 낸다."""
    if problem['choices']:
        if submitted not in problem['choices']:
            raise AnswerError('선택지에서 골라 주세요')
        return submitted == problem['answer']
    if problem['kind'] == 'factors':
        return _factors(submitted) == _factors(problem['answer'])
    name, expected = _split_name(problem['answer'])
    given_name, given = _split_name(submitted)
    if name and given_name and name != given_name:
        raise AnswerError(f'{name}의 값을 적어 주세요')
    return _expression(given) == _expression(expected)


def _clean(text):
    """공백을 없애고 기호와 대소문자를 맞춘 문자열을 반환한다."""
    if re.search(r'[0-9]\s+[0-9]', text):  # 1 1/2이 11/2로 붙지 않게 한다.
        raise AnswerError('수를 띄어 쓰지 말고 적어 주세요')
    return text.translate(SYMBOLS).lower()


def _split_name(text):
    """'x = 4'를 ('x', '4')로 나눈다. 앞부분이 없으면 첫 값은 빈 문자열이다."""
    match = re.fullmatch(r'(?:([a-z])=)?(.*)', _clean(text), re.DOTALL)
    return match[1] or '', match[2]


def _expression(text):
    """수나 일차식을 {문자: 계수}로 바꾼다. 덜 계산한 식이면 끝까지 계산하게 안내한다."""
    text = re.sub(r'(?<=[0-9]),(?=[0-9]{3}(?![0-9]))', '', text)
    result, position = {}, 0
    while position < len(text) or not position:
        match = TERM.match(text, position)
        sign, decimal, whole, under, letter, after = match.groups()
        if not (decimal or whole or letter) or (position and not sign) or (under and after) \
                or (after and not letter):
            raise AnswerError('답을 읽지 못했어요. 예시처럼 적어 주세요')
        try:
            top, bottom = int(whole or 1), int(under or after or 1)
            value = Fraction(decimal) if decimal else Fraction(top, bottom)
        except (ValueError, ZeroDivisionError) as error:
            raise AnswerError('답을 읽지 못했어요. 예시처럼 적어 주세요') from error
        if letter in result or gcd(top, bottom) > 1:
            raise AnswerError('끝까지 계산해서 적어 주세요')
        result[letter] = -value if sign == '-' else value
        position = match.end()
    return {letter: value for letter, value in result.items() if value}


def _factors(text):
    """'2^2×3'을 {밑: 지수}로 바꾼다. 곱하는 순서와 거듭제곱 표시 여부는 구분하지 않는다."""
    result = {}
    for part in _clean(text).replace('x', '*').split('*'):
        match = re.fullmatch(r'([0-9]+)(?:\^([0-9]+))?', part)
        if not match:
            raise AnswerError('2^2×3처럼 적어 주세요')
        try:
            base, count = int(match[1]), int(match[2] or 1)
        except ValueError as error:
            raise AnswerError('2^2×3처럼 적어 주세요') from error
        result[base] = result.get(base, 0) + count
    return result
