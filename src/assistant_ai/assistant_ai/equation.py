"""읽은 문제를 분수로 정확히 풀어 정답을 구한다. ROS와 OCR 모델을 부르지 않는다.

글은 vote.tidy로 정리한 것이어야 한다. 다룰 수 없거나 잘못 읽은 것으로 보이면 지어내지 않고 None을 반환한다.
"""
import re
from fractions import Fraction

TOKEN = re.compile(r'\d+/\d+|\d+\.\d+|\d+|[a-z]|[-+×÷/^()]')
MATH = r'([^가-힣,:=\[\]]+)'
EQUATION = rf'({MATH[1:-1]}={MATH[1:-1]})'
ASK = '값을구하[시지][오요]'
INVERSE = 'inverse'  # '역수를 구하시오'. ○×가 아니라 수로 답한다
SIMPLIFY = 'simplify'  # '다음을 계산하시오', '다음 식을 간단히 하시오'. 문자가 있는 식에만 쓴다
OTHER = 'other'  # 안내문은 읽었지만 다루지 않는 것을 묻는다. 예: '절댓값을 구하시오'. 엉뚱한 풀이를 하지 않도록 풀지 않는다
OMIT = 'omit'  # '곱셈 기호를 생략하여 나타내시오'
ORDER = 'order'  # '○ 안에 >, < 중 알맞은 것을 써넣으시오'
VALUES = re.compile(r'(?:[a-z]=[-+]?[\d./]+(?:,(?=[a-z])|$))+')  # '식의 값을 구하시오'의 조건. 예: 'x=1/2,y=-3'
SPOKEN = re.compile(r'(?:다음)?(?:[두세네]?(?:자연)?수)?((?:\d+(?:\^\d)?×)*\d+(?:\^\d)?(?:[,와과](?:\d+(?:\^\d)?×)*\d+(?:\^\d)?)*)(?:의|[을를])(소인수분해하|약수의개수를|최대공약수를|최소공배수를)(?:구하)?[시세여][오요라]\.?')
SPOKEN_KINDS = {'소인수분해': 'factor', '약수의개수': 'count', '최대공약수': 'gcd', '최소공배수': 'lcm'}
NUMBERS = ('power', 'factor', 'count', 'gcd', 'lcm')  # 자연수(거듭제곱은 분수도) 문제. factor.explain_factor가 푼다
# 문제 글 뒤에 붙이는 말. 화면에 그대로 나와도 사람이 읽을 수 있게 적는다. 마지막은 ○×로 답했는데 안내문을 못 읽은 문제다
ASKS = {'linear': '일차방정식이면 ○, 아니면 ×', 'identity': '항등식이면 ○, 아니면 ×', 'solution': '[ ] 안의 수가 해이면 ○, 아니면 ×',
        'true': '옳으면 ○, 아니면 ×', INVERSE: '역수 구하기', SIMPLIFY: '간단히 하기', OMIT: '곱셈, 나눗셈 기호 생략하기',
        'factor': '소인수분해하기', 'count': '약수의 개수 구하기', 'gcd': '최대공약수 구하기', 'lcm': '최소공배수 구하기',
        'power': '거듭제곱으로 나타내기', ORDER: '□ 안에 알맞은 부등호 써넣기', OTHER: '안내문을 알 수 없음', 'unknown': '○, ×로 답하기'}


def add(first, second, sign=1):
    """두 식을 더한다(sign이 -1이면 뺀다). 식은 {문자 묶음: 계수}이고 0인 항은 남기지 않는다."""
    total = {key: first.get(key, 0) + sign * second.get(key, 0) for key in {**first, **second}}
    return {key: value for key, value in total.items() if value}


def multiply(first, second):
    """두 식을 곱한다."""
    total = {}
    for one, value in first.items():
        for other, more in second.items():
            total = add(total, {''.join(sorted(one + other)): value * more})
    return total


def parse(text):
    """글을 식으로 바꾼다. 예: '2(x-5)' → {'x': 2, '': -10}. 읽을 수 없거나 뜻이 둘 이상이면 ValueError다."""
    tokens = TOKEN.findall(text)
    if ''.join(tokens) != text:
        raise ValueError(f'모르는 글자: {text}')
    value = read_sum(tokens)
    if tokens:
        raise ValueError(f'읽다가 남음: {text}')
    return value


def read_sum(tokens):
    """덧셈과 뺄셈을 읽는다. 읽은 만큼 tokens에서 뺀다."""
    total, sign = {}, 1
    if tokens and tokens[0] in '+-':
        sign = -1 if tokens.pop(0) == '-' else 1
    while True:
        total = add(total, read_product(tokens), sign)
        if not tokens or tokens[0] not in '+-':
            return total
        sign = -1 if tokens.pop(0) == '-' else 1


def read_product(tokens):
    """곱셈과 나눗셈을 읽는다. 문자나 괄호 앞의 곱셈 기호는 없어도 된다.

    '1/2x'는 (1/2)x인지 1/(2x)인지 알 수 없고, 'x2'는 x²을 잘못 읽은 것일 수 있어 다루지 않는다.
    """
    last = tokens[0] if tokens else ''
    total = read_power(tokens)
    divided = '/' in last and last != '/'
    while tokens and tokens[0] not in '+-)':
        mark = tokens.pop(0) if tokens[0] in '×÷/' else ''
        if not mark and (divided or tokens[0][0].isdigit()):
            raise ValueError('곱셈인지 알 수 없음')
        divided = mark in ('÷', '/') or bool(mark and tokens and '/' in tokens[0])
        value = read_power(tokens)
        if mark in ('÷', '/'):
            if set(value) != {''}:
                raise ValueError('0이나 문자로 나눔')
            value = {'': 1 / value['']}
        total = multiply(total, value)
    return total


def read_power(tokens):
    """수, 문자, 괄호 하나와 그 거듭제곱을 읽는다."""
    token = tokens.pop(0) if tokens else ''
    if token == '(':
        value = read_sum(tokens)
        if not tokens or tokens.pop(0) != ')':
            raise ValueError('괄호가 안 닫힘')
    elif token.isalpha():
        value = {token: Fraction(1)}
    elif re.match(r'0\d', token) or not token[:1].isdigit():
        raise ValueError(f'수가 아님: {token}')  # 05는 0.5의 점을 놓친 것일 수 있다
    else:
        value = add({}, {'': Fraction(token)})
    if tokens and tokens[0] == '^':
        power = tokens[1] if len(tokens) > 1 else ''
        if not re.fullmatch('[1-9]', power):
            raise ValueError('지수를 알 수 없음')
        del tokens[:2]
        base, value = value, {'': Fraction(1)}
        for _ in range(int(power)):
            value = multiply(value, base)
    return value


def gap(equation):
    """등식의 왼쪽에서 오른쪽을 뺀 식을 반환한다."""
    left, right = equation.split('=')
    return add(parse(left), parse(right), -1)


def put(value, letter, number):
    """식의 문자 자리에 수를 넣는다."""
    total = {}
    for key, factor in value.items():
        total = add(total, {key.replace(letter, ''): factor * number ** key.count(letter)})
    return total


def evaluate(text, known=None):
    """식의 문자 자리에 known {문자: 값}을 넣어 계산한 수를 반환한다. 값을 모르는 문자가 남으면 ValueError다. 예: 'a+b', {'a': 2, 'b': -3} → -1"""
    value = parse(text)
    for letter, number in (known or {}).items():
        value = put(value, letter, number)
    if not set(value) <= {''}:
        raise ValueError('값을 모르는 문자가 있음')
    return value.get('', Fraction(0))


def measure(text):
    """절댓값이 있을 수도 있는 수를 계산한다. 예: '|-6|' → 6. '÷5/4'처럼 맨 앞의 +가 ÷로 읽힌 것은 +로 본다."""
    return evaluate(re.sub(r'\|([^|]+)\|', lambda found: f'({abs(evaluate(found[1]))})', re.sub('^÷', '', text)))


def root(value, letter):
    """value=0을 만족하는 letter의 값을 구한다. letter에 대한 일차식이 아니면 ValueError다."""
    if letter not in value or not set(value) <= {letter, ''}:
        raise ValueError('일차방정식이 아님')
    return -value.get('', Fraction(0)) / value[letter]


def follows(first, second):
    """first=0이면 언제나 second=0인지 판단한다. 정할 수 없으면 ValueError다. 예: a-b=0이면 a+7-(b+7)=0이다."""
    def scaled(one, other):
        """other가 one에 0이 아닌 수를 곱한 식인지 확인한다."""
        return bool(one) and set(one) == set(other) and len({other[key] / one[key] for key in one}) == 1

    letters = set(''.join([*first, *second]))
    if not second or scaled(first, second) or any(scaled(multiply(first, {letter: Fraction(1)}), second) for letter in letters):
        return True  # 양변에 같은 수를 더하거나 곱한 것이다
    if any(scaled(multiply(second, {letter: Fraction(1)}), first) and letter not in ''.join(second) for letter in letters):
        return False  # ac=bc이면 a=b이다: c가 0이면 아니다
    if max(map(len, first), default=0) != 1 or max(map(len, second)) != 1:
        raise ValueError('등식의 성질로 판단할 수 없음')
    return False


MORE = re.compile(r'([-+]?[\d./]+)보다([-+]?[\d./]+)만큼(큰|작은)수(?:를구하[시지][오요])?')


def read_more(text):
    """'5보다-3만큼큰수'를 식 '5+(-3)'으로 바꾼다. 작은 수면 뺀다. 그런 문제가 아니면 빈 글이다."""
    found = MORE.fullmatch(text)
    if not found:
        return ''
    second = f'({found[2]})' if found[2][0] in '+-' else found[2]
    return f'{found[1]}{"+" if found[3] == "큰" else "-"}{second}'


def solve_problem(problem, kind=''):
    """문제를 풀어 정답을 반환한다. 값이면 Fraction, ○×문제면 'O'나 'X', 풀 수 없으면 None이다.

    kind는 안내문(notice.KINDS, INVERSE)이 묻는 것이다. '3x+5=2'처럼 식만 있는 문제는 kind가 없으면 x의 값을 구한다.
    """
    text = re.sub(r'\s', '', problem).rstrip('.')
    text = read_more(text) or text
    try:
        return 1 / Fraction(text) if kind == INVERSE else solve_mark(text, kind) if kind else solve_value(text)
    except (ValueError, ZeroDivisionError):
        return None


def solve_mark(text, kind):
    """○×문제의 정답을 구한다. 안내문이 묻는 것에 맞으면 'O', 아니면 'X'다."""
    if kind == 'true':
        found = re.fullmatch(rf'{EQUATION}이면{EQUATION}이다', text)
        good = follows(gap(found[1]), gap(found[2])) if found else None
    elif kind == 'solution':
        found = re.fullmatch(rf'{EQUATION}\[{MATH}\]', text)
        value = gap(found[1]) if found else {}
        number = parse(found[2]) if found else {}
        good = not put(value, 'x', number.get('', Fraction(0))) if set(''.join(value)) == {'x'} and set(number) <= {''} else None
    elif kind in ('linear', 'identity') and re.fullmatch(rf'{MATH}|{EQUATION}', text):
        value = gap(text) if '=' in text else parse(text)
        if not set(''.join(value)) <= {'x'}:
            return None
        # 등호가 없는 식은 방정식도 항등식도 아니다. 일차방정식은 한쪽으로 모아 정리했을 때 x의 일차식만 남아야 한다
        good = '=' in text and (not value if kind == 'identity' else 'x' in value and set(value) <= {'x', ''})
    else:
        good = None
    return None if good is None else 'O' if good else 'X'


def add_ask(text, kind):
    """문제 글 뒤에 묻는 것을 붙인다. kind가 빈 글이면 그대로다. 예: 'x+5=3-8x' → 'x+5=3-8x (일차방정식이면 ○, 아니면 ×)'"""
    return f'{text} ({f"{kind}일 때 식의 값" if VALUES.fullmatch(kind) else ASKS[kind]})' if kind else text


def split_ask(text):
    """add_ask가 붙인 말을 떼어 (문제 글, 묻는 것)을 반환한다. 붙은 말이 없으면 묻는 것이 빈 글이다.

    '12와 18의 최대공약수를 구하시오.'처럼 자연수 문제를 말로 쓴 것도 수와 묻는 것으로 나눈다. 예: ('12,18', 'gcd')
    """
    if spoken := SPOKEN.fullmatch(re.sub(r'\s', '', text)):
        return re.sub('[와과]', ',', spoken[1]), next(kind for words, kind in SPOKEN_KINDS.items() if words in spoken[2])
    for kind, words in ASKS.items():
        if text.endswith(f' ({words})'):
            return text.removesuffix(f' ({words})'), kind
    found = re.fullmatch(r'(.*) \(([^()]*)일 때 식의 값\)', text, re.S)
    return (found[1], found[2]) if found and VALUES.fullmatch(found[2]) else (text, '')


def fill(equation, value):
    """등식의 x 자리에 수를 괄호로 묶어 넣은 글을 반환한다. 예: '5x+2a=1', 2 → '5(2)+2a=1'"""
    gap(equation)  # 읽을 수 없는 등식이면 여기서 ValueError가 난다
    return equation.replace('x', f'({value})')


def find_phases(text):
    """값을 구하는 문제를 푸는 차례대로 [(먼저 할 일, 구할 문자, 등식)]으로 나눈다. 모르는 꼴이면 ValueError다.

    먼저 할 일은 ratio(비례식을 곱으로 고치기), substitute(주어진 해 넣기), pair(x만 있는 식 고르기), put(구한 해 넣기)이고 없으면 빈 글이다.
    """
    if found := re.fullmatch(rf'(?:일차)?방정식{EQUATION}의해가x={MATH}일때,?상수([a-z])의{ASK}', text):
        number = parse(found[2])
        if set(number) <= {''}:
            return [('substitute', found[3], fill(found[1], number.get('', Fraction(0))))]
    elif found := re.fullmatch(rf'(?:비례식)?{MATH}:{MATH}={MATH}:{MATH}(?:[를을]만족시키는x의{ASK})?', text):
        first, second, third, fourth = found.groups()
        return [('ratio', 'x', f'({first})({fourth})=({second})({third})')]
    elif found := re.fullmatch(rf'(?:두일차방정식)?{EQUATION},{EQUATION}(?:의해가서로같을때,?상수([a-z])의{ASK})?', text):
        # 해가 같은 두 식이다. x만 있는 식을 먼저 풀어 x와 상수가 있는 식에 넣는다
        plain, other = sorted((found[1], found[2]), key=lambda equation: len(set(''.join(gap(equation)))))
        letters = set(''.join(gap(other)))
        if len(letters) == 2 and 'x' in letters and found[3] in (None, *letters):
            return [('pair', 'x', plain), ('put', (letters - {'x'}).pop(), fill(other, root(gap(plain), 'x')))]
    elif re.fullmatch(EQUATION, text):
        return [('', 'x', text)]
    raise ValueError('모르는 꼴의 문제')


def find_constants(text):
    """x에 대한 항등식이 되게 하는 상수 두 개를 {문자: 값}으로 구한다. 예: 'ax-9=3x-b' → a=3, b=9. 그런 문제가 아니면 빈 dict다."""
    try:
        value = gap(re.sub(r'\s', '', text).rstrip('.'))
        parts = [{key.replace('x', ''): number for key, number in value.items() if ('x' in key) == front} for front in (True, False)]
        letters = [''.join(set(''.join(part))) for part in parts]
        if 'x' not in ''.join(value) or any(len(letter) != 1 for letter in letters) or letters[0] == letters[1] or any(key.count('x') > 1 for key in value):
            return {}
        return {letter: root(part, letter) for letter, part in sorted(zip(letters, parts))}
    except (ValueError, ZeroDivisionError):
        return {}


def solve_value(text):
    """값을 구하는 문제의 정답을 구한다."""
    if '=' in text:
        _, letter, equation = find_phases(text)[-1]
        return root(gap(equation), letter)
    if re.fullmatch(MATH, text) and re.search(r'[\d)][-+×÷^(]', text):  # 수 하나만 있으면 역수처럼 다른 것을 묻는 문제다
        value = parse(text)
        return value.get('', Fraction(0)) if set(value) <= {''} else None
    return None
