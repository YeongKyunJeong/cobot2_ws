"""문자가 있는 식의 풀이를 만든다: 간단히 하기, □에 들어갈 식, 식의 값, 곱셈·나눗셈 기호의 생략. 해설 문장과 보드에 쓸 수식을 함께 낸다.

LLM, ROS, 외부 API를 사용하지 않는다. 다룰 수 없는 식이면 ValueError다.
"""
import re
from fractions import Fraction
from math import lcm

from assistant_ai.equation import parse
from assistant_ai.explain import NUMBER, explain, to_board
from assistant_ai.reading import add_particle
from assistant_ai.steps import split_terms

DIVIDE = re.compile(rf'÷(?:\(([-+]?(?:{NUMBER}))\)|({NUMBER}))')  # 수로 나누는 곳
PART = r'(?:[^()]|\([-+]?\d+/\d+\))'  # 괄호 안의 글자. 분수 계수의 괄호는 글자처럼 다룬다
BRACKET = re.compile(rf'\(({PART}*[a-z]{PART}*)\)')  # 문자가 든 가장 안쪽 괄호
SHARE = re.compile(r'\((?=[^()]*[a-z])([^()]+)\)/(\d+)')  # (2x+5)/3처럼 분자가 식인 분수


def show_item(key, value):
    """항 하나를 부호까지 붙여 적는다. 예: ('x', 1/2) → '+(1/2)x'"""
    size = abs(value)
    number = '' if key and size == 1 else f'({size})' if key and size.denominator > 1 else str(size)
    return ('-' if value < 0 else '+') + number + re.sub(r'(\w)\1', r'\1^2', key)


def show_items(items):
    """항 목록 [(문자, 수)]을 이어 적는다."""
    return ''.join(show_item(key, value) for key, value in items).removeprefix('+') or '0'


def open_brackets(text):
    """괄호를 풀어 항 목록 [(문자, 수)]을 적힌 순서대로 반환한다."""
    items = []
    for term in split_terms(text):
        value, inside = parse(term), BRACKET.search(term)
        order = [key for part in split_terms(inside[1]) for key in parse(part)] if inside else []
        items += sorted(value.items(), key=lambda item: order.index(item[0]) if item[0] in order else len(order))
    return items


def add_up(items):
    """같은 문자끼리 더해 문자, 수의 순서로 놓는다."""
    total = {}
    for key, value in items:
        total[key] = total.get(key, 0) + value
    return sorted(((key, value) for key, value in total.items() if value), key=lambda item: (-len(item[0]), item[0]))


def say_brackets(text):
    """괄호를 푸는 방법을 말로 고른다. 풀 괄호가 없으면 빈 글이다."""
    if not (found := BRACKET.findall(text)) or all(len(parse(inside)) < 2 for inside in found):
        return ''
    if BRACKET.search(BRACKET.sub('x', text)):
        return '안쪽 괄호부터 차례로 풀면'
    if any(set(map(abs, multiples(term))) - {1} for term in split_terms(text)):
        return '분배법칙으로 괄호를 풀면'
    return '괄호 앞이 -이면 괄호 안의 부호를 모두 바꾸므로' if any(-1 in multiples(term) for term in split_terms(text)) else '괄호를 풀면'


def multiples(term):
    """항 하나에서 문자가 든 괄호에 곱해진 수를 반환한다. 괄호가 없으면 빈 목록이다."""
    found = BRACKET.search(term)
    inside, outside = (parse(found[1]), parse(term)) if found else ({}, {})
    return [outside.get(key, 0) / value for key, value in inside.items()][:1] if len(inside) > 1 else []


def explain_share(text):
    """분자가 식인 분수의 덧셈과 뺄셈을 통분해서 푼다. (해설 문장, 보드 줄)을 반환한다."""
    terms = [(re.fullmatch(rf'([-+]?){SHARE.pattern}', term), term) for term in split_terms(text)]
    if len(terms) < 2 or not all(found for found, _ in terms):
        raise ValueError('분수 꼴의 식이 아님')
    bottom = lcm(*(int(found[3]) for found, _ in terms))
    top = ''.join(f'{found[1] or "+"}{"" if int(found[3]) == bottom else bottom // int(found[3])}({found[2]})'
                  for found, _ in terms).removeprefix('+')
    opened = open_brackets(top)
    total, answer = show_items(add_up(opened)), show_items(add_up(open_brackets(text)))
    steps = [f'분모의 최소공배수인 {add_particle(str(bottom), "으로", "로")} 통분합니다.', f'분자의 괄호를 풀면 {show_items(opened)}입니다.',
             f'동류항끼리 계산하면 분자는 {total}입니다.', f'분자의 각 항을 {add_particle(str(bottom), "으로", "로")} 나누면 답은 {answer}입니다.']
    return answer, steps, [f'({top})/{bottom}', f'({show_items(opened)})/{bottom}', answer]


def explain_expression(text):
    """식을 간단히 한 (답, 해설 문장, 보드 줄)을 만든다. 더 간단히 할 것이 없으면 ValueError다. 보드 줄은 첫 줄부터 처음 식과 같은 식이다."""
    if SHARE.search(text):
        return explain_share(text)
    steps, lines, whole = [], [], parse(text)
    changed = DIVIDE.sub(lambda found: '×' + re.sub(r'^(-.*|.*/.*)$', r'(\1)', str(1 / Fraction(found[1] or found[2]))), text)
    if '÷' in changed or not re.search('[a-z]', text) or re.search('[(×]', text) and max(map(len, whole), default=0) > 1:
        raise ValueError('간단히 할 수 없음')
    if changed != text:
        for number, other in dict.fromkeys(DIVIDE.findall(text)):
            by, times = str(Fraction(number or other)), str(1 / Fraction(number or other))
            steps.append(f'{add_particle(by, "으로", "로")} 나누는 것은 {add_particle(times, "을", "를")} 곱하는 것과 같습니다.')
        lines.append(changed)
    opened, words = open_brackets(changed), say_brackets(changed)
    names = list(dict.fromkeys(key for key, _ in opened))
    shown = show_items(opened)
    answer = shown if len(names) == len(opened) else show_items(add_up(opened))
    if words and shown != answer:
        steps.append(f'{words} {shown}입니다.')
        lines.append(shown)
    grouped = show_items(sorted(opened, key=lambda item: (not item[0], names.index(item[0]))))
    if grouped not in (shown, answer):
        steps.append(f'동류항끼리 모으면 {grouped}입니다.')
        lines.append(grouped)
    act = '동류항끼리 계산하면' if len(opened) > len(names) else words or '수끼리 곱하면'
    if not steps and answer == re.sub(r'(?<![\d)])1(?=[a-z])', '', text):
        raise ValueError('이미 간단한 식')
    return answer, [*steps, f'{act} 답은 {answer}입니다.'], [*lines, answer]


def make_lines(text, lines, most):
    """보드 줄을 most개까지 줄이고 둘째 줄부터 '='를 붙인다. 처음 식과 값이 다른 줄이 있으면 None이다."""
    whole = parse(text)
    if any(parse(line) != whole for line in lines):
        return None
    lines = lines if len(lines) <= most else [*lines[:most - 1], lines[-1]]
    return [line if not place else f'={line}' for place, line in enumerate(lines)]


def explain_box(text):
    """□가 하나 든 덧셈, 뺄셈에서 □에 들어갈 식을 구한다. 예: '□+(7x-1)=4x+5' → -3x+6. explain_expression과 같은 꼴이며 넷째 값은 계산한 식이다."""
    sides = text.replace('(□)', '□').split('=')
    if text.count('□') != 1 or len(sides) != 2 or not all(sides):  # 한쪽이 비었으면 잘려서 못 읽은 것이다
        raise ValueError('□가 하나인 등식이 아님')
    near, far = sides if '□' in sides[0] else sides[::-1]
    terms = split_terms(near)
    box = next(term for term in terms if '□' in term)
    if box.lstrip('+-') != '□':
        raise ValueError('□에 곱한 수가 있음')
    rest = [term if term[0] in '+-' else f'+{term}' for term in terms if term != box]
    far = far if len(split_terms(far)) == 1 or not box.startswith('-') else f'({far})'
    if box.startswith('-'):  # A-□=B이면 □=A-B다
        work = ''.join(rest).removeprefix('+') + (f'-{far}' if far[0] != '-' else f'-({far})')
    else:
        work = far + ''.join(('-' if term[0] == '+' else '+') + term[1:] for term in rest)
    answer, steps, lines = explain_expression(work)
    how = '왼쪽 식에서 오른쪽 식을 뺀 것' if box.startswith('-') else '나머지 항을 등호 반대쪽으로 옮겨 부호를 바꾼 것'
    return answer, [f'네모에 들어갈 식은 {how}과 같습니다.', *steps], [work, *(line for line in lines if line != work)], work


def explain_at(text, values):
    """문자에 수를 넣어 식의 값을 구한다. values는 {문자: Fraction}이다. (답, 해설 문장, 보드 줄)을 반환한다."""
    if set(re.findall('[a-z]', text)) != set(values):
        raise ValueError('문자의 값을 모두 알지 못함')
    filled = re.sub(r'(?<=[\w)])(?=[a-z(])', '×', text)
    filled = re.sub('[a-z]', lambda found: f'({values[found[0]]})' if values[found[0]] < 0 or values[found[0]].denominator > 1 else str(values[found[0]]), filled)
    filled = re.sub(r'(?<=\))/|/(?=\()', '÷', filled)
    filled = filled[1:-1] if re.fullmatch(r'\(-?[\d/]+\)', filled) else filled
    names = ', '.join(f'{letter} 자리에 {add_particle(str(value), "을", "를")}' for letter, value in values.items())
    solved = explain(filled)
    if not solved:
        raise ValueError('넣은 식을 계산할 수 없음')
    answer, _, steps, lines = solved
    if len(steps) > 4:
        steps = [step for step in steps if '곱하는 음수' not in step]
    first = to_board(filled)
    if len(lines) < 3 and lines[0] != first and '=' not in lines[0]:
        lines = [first, f'={lines[0]}', *lines[1:]]
    return answer, [f'{names} 넣습니다.', *steps], lines


FACTOR = re.compile(rf'(?P<number>{NUMBER})|(?P<letter>[a-z])|(?P<open>\()')


class Product:
    """수, 문자, 묶은 괄호의 곱과 몫. powers는 {문자나 괄호: 지수}이고 음수 지수는 분모에 있다는 뜻이다."""

    def __init__(self, number=1, powers=()):
        """0제곱이 된 문자는 뺀다."""
        self.number, self.powers = Fraction(number), {key: power for key, power in dict(powers).items() if power}

    def times(self, other, sign=1):
        """other를 곱한다. sign이 -1이면 나눈다."""
        if sign < 0 and not other.number:
            raise ValueError('0으로 나눔')
        return Product(self.number * other.number ** sign, {key: self.powers.get(key, 0) + sign * other.powers.get(key, 0) for key in {**self.powers, **other.powers}})

    def parts(self):
        """(부호, 분자, 분모)를 글자로 반환한다. 문자는 알파벳 순서로, 괄호는 맨 뒤에 쓴다."""
        def side(number, sign):
            """분자나 분모 하나를 적는다."""
            keys = sorted((key for key, power in self.powers.items() if power * sign > 0), key=lambda key: (len(key), key))
            words = ''.join(key + (f'^{abs(self.powers[key])}' if abs(self.powers[key]) > 1 else '') for key in keys)
            return words if number == 1 and words else f'{number}{words}'
        return '-' if self.number < 0 else '', side(abs(self.number.numerator), 1), side(self.number.denominator, -1)


def read_product(text):
    """×, ÷와 붙여 쓴 곱셈으로 된 항 하나를 [(부호, Product)]로 읽는다. 붙여 쓴 것은 한 덩어리로 본다: a÷2b는 a÷(2b)다."""
    groups, place, sign, last = [], 0, 1, ''
    while place < len(text):
        found = FACTOR.match(text, place)
        if not found:
            raise ValueError(f'모르는 글자: {text}')
        place = found.end()
        if found['open']:
            depth = 1
            while depth and place < len(text):
                depth += (text[place] == '(') - (text[place] == ')')
                place += 1
            inside = text[found.end():place - 1]
            if depth or not inside:
                raise ValueError('괄호가 안 닫힘')
            one = Product(1, {f'({inside})': 1}) if len(split_terms(inside)) > 1 else read_term(inside)
        else:
            one = Product(found['number']) if found['number'] else Product(1, {found['letter']: 1})
        if power := re.match(r'\^([1-9])', text[place:]):
            place += 2
            one = Product(one.number ** int(power[1]), {key: value * int(power[1]) for key, value in one.powers.items()})
        if last in ('', '×', '÷'):
            groups.append((sign, one))
        else:
            groups[-1] = groups[-1][0], groups[-1][1].times(one, -1 if last == '/' else 1)
        last = text[place] if place < len(text) and text[place] in '×÷/' else '붙임'
        place += last != '붙임'
        sign = -1 if last == '÷' else 1
    if last != '붙임':
        raise ValueError('읽다가 끊김')
    return groups


def read_term(term):
    """부호까지 붙은 항 하나를 Product로 계산한다."""
    total = Product(-1 if term[0] == '-' else 1)
    for sign, one in read_product(term.lstrip('+-')):
        total = total.times(one, sign)
    return total


def explain_omit(text):
    """곱셈, 나눗셈 기호를 생략한 (답, 해설 문장, 보드 줄)을 만든다. 예: 'a÷b÷(-7)' → -a/(7b)"""
    def show(one, first):
        """Product 하나를 보드에 쓸 LaTeX로 바꾼다. 음수는 맨 앞이 아니면 괄호로 묶는다."""
        sign, top, bottom = one.parts()
        top, bottom = (side[1:-1] if re.fullmatch(r'\([^()]*\)', side) and bottom != '1' else side for side in (top, bottom))
        word = sign + (top if bottom == '1' else rf'\frac{{{top}}}{{{bottom}}}')
        return word if first or not sign else rf'\left({word}\right)'
    if not re.search('[a-z]', text) or not re.search('[×÷]', text):
        raise ValueError('생략할 기호가 없음')
    turned, board, plain, spoken = '', '', '', ''
    for term in split_terms(text):
        mark, total = '-' if term[0] == '-' else '+', read_term(term)
        turned += mark + '×'.join(show(Product().times(one, sign), not index) for index, (sign, one) in enumerate(read_product(term.lstrip('+-'))))
        sign, top, bottom = total.parts()
        if '.' in term and not re.search('[a-z]', bottom) and Fraction(f'{float(total.number):g}') == total.number:
            number, bottom = f'{float(abs(total.number)):g}', '1'  # 0.1×a는 책처럼 0.1a로 쓴다
            top = number + Product(1, total.powers).parts()[1]
        board += (sign or '+') + (top if bottom == '1' else show(Product(abs(total.number), total.powers), True))
        plain += (sign or '+') + (top if bottom == '1' else f'{top}/({bottom})' if len(bottom) > 1 and not bottom.isdigit() else f'{top}/{bottom}')
        spoken += (sign or '+') + (top if bottom == '1' else f'{bottom}분의 {top}')
    steps = ['나눗셈을 역수의 곱셈으로 바꿉니다.'] if '÷' in text else []
    steps += ['수는 맨 앞에, 문자는 알파벳 순서로 쓰고, 같은 문자의 곱은 거듭제곱으로 나타냅니다.', f'곱셈 기호를 생략하면 답은 {spoken.removeprefix("+")}입니다.']
    lines = [turned.removeprefix('+')] * ('÷' in text) + [f'={board.removeprefix("+")}' if '÷' in text else board.removeprefix('+')]
    return plain.removeprefix('+'), steps, lines
