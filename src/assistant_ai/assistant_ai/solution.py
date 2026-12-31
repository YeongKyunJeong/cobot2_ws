"""읽은 문제의 풀이를 만든다: 음성으로 읽을 해설(최대 5문장)과 화이트보드에 쓸 수식(최대 3줄).

LLM을 쓰지 않고 분수로 정확히 계산한다. 보드에 쓸 줄마다 다시 풀어 정답과 같을 때만 풀이를 내보낸다.
모르는 꼴의 문제는 지어내지 않고 None을 반환한다. ROS와 외부 API를 사용하지 않는다.
"""
import re
from collections import namedtuple
from fractions import Fraction
from itertools import product
from math import lcm

from assistant_ai.equation import EQUATION, INVERSE, MORE, NUMBERS, OMIT, OTHER, SIMPLIFY, VALUES, find_constants, find_phases, gap, parse, put, read_more, root, solve_problem
from assistant_ai.explain import NUMBER, explain, to_board
from assistant_ai.expression import explain_at, explain_box, explain_expression, explain_omit, make_lines
from assistant_ai.factor import BARE, explain_factor
from assistant_ai.reading import add_particle
from assistant_ai.steps import find_needs, split_terms

# answer는 정답, steps는 해설 문장, lines는 보드에 쓸 LaTeX 수식
Solution = namedtuple('Solution', 'answer steps lines')
MOST_STEPS, MOST_LINES = 5, 3
CLEAR = ('fraction', 'decimal', 'mixed')  # steps.find_needs의 할 일 가운데 양변에 수를 곱하는 것


def show_side(value, order=()):
    """식 {문자: 계수}를 글자로 바꾼다. 예: {'x': -1, '': 3} → '-x+3'. order의 순서로, 나머지는 문자부터 적는다."""
    keys = sorted(value, key=lambda key: (order.index(key) if key in order else len(order), -len(key), key))
    text = ''
    for key in keys:
        size = abs(value[key])
        number = '' if key and size == 1 else f'({size})' if key and size.denominator > 1 else str(size)
        text += ('-' if value[key] < 0 else '+') + number + re.sub(r'(\w)\1', r'\1^2', key)
    return text.removeprefix('+') or '0'


def tidy(equation, times=1):
    """등식의 양쪽을 따로 정리하고 times를 곱한 글을 반환한다. 괄호가 없던 쪽은 적힌 순서를 지킨다."""
    sides = []
    for side in equation.split('='):
        parts = [parse(term) for term in split_terms(side)]
        order = [key for part in parts for key in part] if all(len(part) <= 1 for part in parts) else ()
        sides.append(show_side({key: number * times for key, number in parse(side).items()}, order))
    return '='.join(sides)


def reduce(equation, letter):
    """등식을 푸는 차례대로 {이름: 등식}을 반환한다. 같은 등식이 되는 단계는 넣지 않는다.

    clear는 분수·소수·괄호를 없앤 것, move는 이항만 한 것, collect는 계산한 것, answer는 답이다. 두 번째 값은 양변에 곱한 수다.
    """
    needs = {need.name: need.value for need in find_needs(equation, letter)}
    times = next((int(needs[name]) for name in CLEAR if name in needs), 1)
    times *= lcm(*(number.denominator for side in equation.split('=') for number in parse(tidy(side, times)).values()))
    stages = {'clear': tidy(equation, times)}
    left, right = (parse(side) for side in stages['clear'].split('='))
    if letter not in left and right[letter] > 0:
        left, right = right, left  # 5=2x+1은 2x+1=5로 바꾸어 푼다
    signed = [show_side({letter: left.get(letter, 0)}) if letter in left else '', show_side({letter: -right[letter]}) if letter in right else '',
              show_side({'': right['']}) if '' in right else '', show_side({'': -left['']}) if '' in left else '']
    first, second = (one + (other if not one or other.startswith('-') or not other else '+' + other) for one, other in (signed[:2], signed[2:]))
    stages['move'] = f'{first}={second or 0}'
    total, value = gap('='.join((show_side(left), show_side(right))))[letter], root(gap(equation), letter)
    stages['collect'] = f'{show_side({letter: total})}={total * value}'
    stages['answer'] = f'{letter}={value}'
    seen, kept = {re.sub(r'\s', '', equation)}, {}
    for name, text in stages.items():
        if text not in seen:
            kept[name] = text
            seen.add(text)
    return kept, times, total


def opens_bracket(equation, letter, times):
    """양변에 times를 곱한 뒤에도 괄호 앞에 1이 아닌 수가 남아 분배법칙을 써야 하는지 판단한다."""
    for term in [term for side in equation.split('=') for term in split_terms(side)]:
        inside = next((found for found in re.findall(r'\(([^()]*)\)', term) if letter in found and len(split_terms(found)) > 1), '')
        if inside and parse(term).get(letter, 0) * times != parse(inside).get(letter, 0):
            return True
    return False


def say_clear(equation, letter, times, text):
    """분수, 소수, 괄호를 없애는 문장을 만든다."""
    names = {need.name for need in find_needs(equation, letter)} - ({'expand'} if not opens_bracket(equation, letter, times) else set())
    word = add_particle(str(times), '을', '를')
    acts = [act for name, act in (
        ('fraction', f'양변에 분모의 최소공배수인 {word} 곱하'), ('decimal', f'양변에 {word} 곱해 소수를 없애'),
        ('mixed', f'소수를 분수로 바꾼 뒤 양변에 {word} 곱하'), ('expand', '분배법칙으로 괄호를 풀')) if name in names]
    if not acts and times > 1:
        acts = [f'양변에 {word} 곱하']
    return f'{"고, ".join(acts)}면 {text}입니다.' if acts else f'양변을 각각 정리하면 {text}입니다.'


def say_divide(total, answer):
    """문자 앞의 수로 나누는 문장을 만든다."""
    act = '양변에 -1을 곱하면' if total == -1 else f'양변을 {add_particle(str(total), "으로", "로")} 나누면'
    return f'{act} 답은 {answer}입니다.'


def explain_equation(equation, letter, room=MOST_STEPS):
    """등식 하나를 푸는 (해설 문장, 보드 줄)을 만든다. 문장은 room개를 넘지 않는다."""
    stages, times, total = reduce(equation, letter)
    if not stages:
        return [f'답은 {equation}입니다.'], [equation]  # 넣고 정리한 식이 이미 답이다
    steps, gather = [], f'{add_particle(letter, "이", "가")} 있는 항은 왼쪽, 숫자는 오른쪽으로'
    if 'clear' in stages:
        steps.append(say_clear(equation, letter, times, stages['clear']))
    if 'move' in stages:
        if 'clear' in stages or room < MOST_STEPS:
            steps.append(f'이항해서 {gather} 모으면 {stages["move"]}입니다.')
        else:
            steps += [f'{gather} 옮깁니다.', f'등호를 넘어가면 부호가 바뀌므로 {stages["move"]}입니다.']
    if 'collect' in stages:
        steps.append(f'양변을 계산하면 {stages["collect"]}입니다.')
    if 'answer' in stages:
        steps.append(say_divide(total, stages['answer']))
    else:
        steps[-1] = re.sub(r'면 (\S+)입니다\.$', r'면 답은 \1입니다.', steps[-1])
    lines = list(stages.values())
    if len(lines) > MOST_LINES:
        del stages['move']  # 정리한 식에서 이항한 식은 말로만 설명한다
        lines = list(stages.values())
    return steps, lines


def shorten(equation, letter):
    """등식을 푸는 과정을 한 문장으로 줄인다. 두 방정식을 푸는 문제에서 쓴다."""
    stages, times, total = reduce(equation, letter)
    names = {need.name for need in find_needs(equation, letter)}
    acts = [*([f'양변에 {add_particle(str(times), "을", "를")} 곱하고'] if times > 1 else []), *(['괄호를 풀고'] if 'expand' in names and opens_bracket(equation, letter, times) else []),
            '이항해서 정리하면' if 'move' in stages else '정리하면']
    answer = next(reversed(stages.values()), equation)
    if 'answer' not in stages or list(stages) == ['answer']:
        return f'{" ".join(acts) if len(stages) > 1 or times > 1 else "이항하면" if "move" in stages else "양변을 나누면" if stages else "이 식에서"} {answer}입니다.', answer
    before = [text for name, text in stages.items() if name != 'answer'][-1]
    act = '양변에 -1을 곱하면' if total == -1 else f'양변을 {add_particle(str(total), "으로", "로")} 나누면'
    return f'{" ".join(acts)} {before}이고, {act} {answer}입니다.', answer


def explain_value(text):
    """값을 구하는 방정식 문제의 (해설 문장, 보드 줄)을 만든다."""
    phases = find_phases(text)
    lead, letter, equation = phases[-1]
    if lead == 'pair' or lead == 'put':
        first, value = shorten(phases[0][2], 'x')
        filled = tidy(equation)
        steps = ['두 방정식의 해가 같으므로 x만 있는 방정식을 먼저 풉니다.', first, f'이 값을 다른 방정식의 x 자리에 넣어 정리하면 {filled}입니다.']
        if not reduce(filled, letter)[0]:
            return [*steps[:-1], f'이 값을 다른 방정식의 x 자리에 넣어 정리하면 답은 {filled}입니다.'], [value, filled]
        last, answer = shorten(filled, letter)
        cut = last.replace('이고, ', '입니다. ').split('. ')
        steps += [part.rstrip('.') + '.' for part in cut]
        steps[-1] = steps[-1].replace(f'면 {answer}입니다.', f'면 답은 {answer}입니다.')
        return steps, [value, filled, answer]
    if lead == 'substitute':
        value = re.search(r'해가x=(.+?)일때', text)[1]
        filled = tidy(equation)
        start = f'해가 x={value}이므로 x 자리에 {add_particle(value, "을", "를")} 넣어 정리하면'
        if not reduce(filled, letter)[0]:
            return [f'{start} 답은 {filled}입니다.'], [filled]
        steps, lines = explain_equation(filled, letter, MOST_STEPS - 1)
        lines = [filled, *lines]
        return [f'{start} {filled}입니다.', *steps], lines if len(lines) <= MOST_LINES else [filled, *lines[-2:]]
    if lead == 'ratio':
        steps, lines = explain_equation(equation, letter, MOST_STEPS - 1)
        steps[0] = steps[0].replace('분배법칙으로 괄호를 풀면', '두 곱을 등호로 잇고 괄호를 풀면')
        return ['비례식에서는 바깥쪽 두 항의 곱과 안쪽 두 항의 곱이 같습니다.', *steps], lines
    return explain_equation(equation, letter)


def explain_constants(text):
    """x에 대한 항등식에서 상수 두 개를 구하는 문제의 (답, 해설 문장, 보드 줄)을 만든다. 예: 'ax-9=3x-b'"""
    sides = [parse(side) for side in text.split('=')]
    steps, lines, found = ['항등식은 x에 어떤 수를 넣어도 참이므로, 양변의 x 앞의 수끼리, 숫자끼리 서로 같습니다.'], [], {}
    for title, chosen in (('x 앞의 수를', lambda key: 'x' in key), ('숫자끼리', lambda key: 'x' not in key)):
        parts = [{key.replace('x', ''): number for key, number in side.items() if chosen(key)} for side in sides]
        equation = '='.join(show_side(part) for part in parts)
        letter = ''.join(set(''.join(key for part in parts for key in part)))
        answer = f'{letter}={root(gap(equation), letter)}'  # 문자가 하나가 아니면 여기서 ValueError가 난다
        direct = equation in (answer, '='.join(reversed(answer.split('='))))
        steps.append(f'{title} 비교하면 {answer if direct else f"{equation}이므로 {answer}"}입니다.')
        lines += [answer] if direct else [equation, answer]
        found[letter] = answer
    answer = ', '.join(found[letter] for letter in sorted(found))
    if answer != ', '.join(f'{letter}={value}' for letter, value in find_constants(text).items()):
        raise ValueError('검산한 값과 다름')
    return answer, [*steps, f'답은 {answer}입니다.'], lines if len(lines) <= MOST_LINES else list(found.values())


def explain_inverse(text):
    """역수를 구하는 문제의 (답, 해설 문장, 보드 줄)을 만든다."""
    value, steps = Fraction(text), ['두 수의 곱이 1이 될 때, 한 수를 다른 수의 역수라고 합니다.']
    if '/' not in text:
        steps.append(f'{add_particle(text, "을", "를")} 분수로 나타내면 {value.numerator}/{value.denominator}입니다.')
    steps.append(f'{"부호는 그대로 두고 " if value < 0 else ""}분자와 분모를 서로 바꾸면 답은 {1 / value}입니다.')
    return str(1 / value), steps, [f'{value}×{f"({1 / value})" if value < 0 else 1 / value}=1', str(1 / value)]


def find_example(first, second):
    """first는 참이고 second는 거짓이 되는 {문자: 수}를 찾는다. 없으면 None이다."""
    letters = sorted(set(''.join([*first, *second])))
    most = 12 if len(letters) < 3 else 6  # 'a/3=b/7'은 b=7이 있어야 찾는다. 문자가 셋이면 경우가 많아 좁게 본다
    for numbers in sorted(product(range(-most, most + 1), repeat=len(letters)), key=lambda numbers: (sum(map(abs, numbers)), [-number for number in numbers])):
        values = []
        for one in (first, second):
            for letter, number in zip(letters, numbers):
                one = put(one, letter, Fraction(number))
            values.append(one)
        if not values[0] and values[1]:
            return dict(zip(letters, numbers))
    return None


def fill_side(side, values):
    """식의 문자에 수를 넣어 (넣은 식, 값)을 반환한다. 예: '3x+5', {'x': -1} → ('3×(-1)+5', '2')"""
    text = side
    for letter, number in values.items():
        shown = f'({number})' if number < 0 or '/' in str(number) else str(number)
        text = re.sub(rf'(?<=[\w)]){letter}', f'×{shown}', text)
        text = re.sub(rf'(?<![×\w)]){letter}', shown, text)
    text = re.sub(r'(?<=[\d)])\(', '×(', text)
    text = f'{text[1:-1]}' if re.fullmatch(r'\(-?[\d/]+\)', text) else re.sub(r'^\((-\d+)\)(?=[-+])', r'\1', text)
    return text, str(parse(text).get('', Fraction(0)))


def explain_mark(text, kind):
    """○×문제의 (해설 문장, 보드 줄)을 만든다. 마지막 답 문장은 넣지 않는다. kind는 notice.KINDS가 묻는 것이다."""
    good = solve_problem(text, kind) == 'O'
    if kind == 'true':
        one, two = re.fullmatch(rf'{EQUATION}이면{EQUATION}이다', text).groups()
        if not good:
            values = find_example(gap(one), gap(two))
            if values is None:
                raise ValueError('보기로 들 수를 찾지 못함')
            sides = [fill_side(side, values) for side in two.split('=')]
            listed = ', '.join(f'{letter}={number}' for letter, number in values.items())
            return ([f'첫 식이 참이 되는 수를 하나 골라 둘째 식에 넣어 봅니다.', f'{listed}이면 첫 식은 참입니다.',
                     f'그런데 둘째 식은 왼쪽이 {sides[0][1]}, 오른쪽이 {sides[1][1]}{add_particle(sides[1][1], "으로", "로")[len(sides[1][1]):]} 서로 다릅니다.'],
                    [f'{side}={value}' if side != value else f'{letters}={value}' for (side, value), letters in zip(sides, two.split('='))])
        first, second = gap(one), gap(two)
        sides = [[parse(side) for side in equation.split('=')] for equation in (one, two)]
        rate = next((second[key] / first[key] for key in first if key in second), Fraction(0))
        moved = sides[1][0].get('', Fraction(0)) - sides[0][0].get('', Fraction(0)) * rate
        if rate == 1 and moved:
            act = f'양변에 {add_particle(str(moved), "을", "를")} 더한' if moved > 0 else f'양변에서 {add_particle(str(-moved), "을", "를")} 뺀'
        elif rate and rate != 1 and not moved:
            act = f'양변에 {add_particle(str(rate), "을", "를")} 곱한' if rate.denominator == 1 else f'양변을 {add_particle(str(1 / rate), "으로", "로")} 나눈'
        else:
            act = '양변을 똑같이 계산한'
        return [f'둘째 식은 첫 식의 {act} 것입니다.', '등식은 양변을 똑같이 계산해도 성립합니다.'], [one, two]
    if kind == 'solution':
        equation, number = re.fullmatch(rf'{EQUATION}\[(.+)\]', text).groups()
        value = parse(number).get('', Fraction(0))
        sides = [fill_side(side, {'x': value}) for side in equation.split('=')]
        steps = [f'해는 방정식을 참이 되게 하는 값이므로 x 자리에 {add_particle(str(value), "을", "를")} 넣어 봅니다.',
                 f'왼쪽은 {sides[0][1]}, 오른쪽은 {sides[1][1]}입니다.', f'양변이 {"같으므로 해가 맞습니다" if good else "다르므로 해가 아닙니다"}.']
        return steps, [f'{side}={answer}' for side, answer in sides if side != answer]
    if '=' not in text:
        return [f'등호가 없으므로 {"일차방정식" if kind == "linear" else "항등식"}이 아닙니다.'], []
    if kind == 'identity':
        both = tidy(text)
        return [f'양변을 각각 정리하면 {both}입니다.' if both != text else f'주어진 식은 {both}입니다.',
                '양변이 똑같으므로 항등식이 맞습니다.' if good else '양변이 서로 다르므로 항등식이 아닙니다.'], [both]
    moved = f'{show_side(gap(text))}=0'
    why = ('x에 대한 일차식만 남으므로 일차방정식이 맞습니다.' if good else 'x가 없어지므로 일차방정식이 아닙니다.' if not set(gap(text)) - {''}
           else 'x의 제곱이 남으므로 일차방정식이 아닙니다.')
    return [f'모든 항을 왼쪽으로 옮겨 정리하면 {moved}입니다.', why], [moved]


def check_lines(text, lines):
    """보드 줄마다 풀어 보고, 문제의 답이나 도중에 구한 값과 다른 줄이 있으면 False를 반환한다."""
    roots = {letter: root(gap(equation), letter) for _, letter, equation in find_phases(text)}
    return all(root(gap(line), letter) == roots[letter] for line in lines for letter in [re.search('[a-z]', line)[0]])


def make_solution(problem, kind=''):
    """문제를 풀어 Solution을 반환한다. kind는 안내문이 묻는 것(equation.ASKS의 이름)이고, 풀 수 없으면 None이다."""
    text = re.sub(r'\s', '', problem).rstrip('.')
    try:
        if kind == OTHER or not kind and BARE.fullmatch(text):
            return None  # '3^4×5'만으로는 계산인지, 약수의 개수를 묻는 문제인지 알 수 없다
        if kind == INVERSE:
            answer, steps, lines = explain_inverse(text)
        elif VALUES.fullmatch(kind):
            answer, steps, lines = explain_at(text, {part[0]: Fraction(part[2:]) for part in kind.split(',')})
        elif kind in NUMBERS:
            answer, steps, lines = explain_factor(text, kind)
        elif kind == OMIT:
            answer, steps, lines = explain_omit(text)
        elif more := read_more(text):
            found, (_, second, way) = explain(more), MORE.fullmatch(text).groups()
            start = f'{way} 수는 {add_particle(second.lstrip("+"), "을", "를")} {"더해서" if way == "큰" else "빼서"} 구하므로 식은 {more}입니다.'
            return Solution(found[0], [start, *found[2]], found[3]) if found and len(found[2]) < MOST_STEPS else None
        elif '□' in text:
            answer, steps, lines, work = explain_box(text)
            lines = make_lines(work, lines, MOST_LINES)
        elif kind and kind != SIMPLIFY:
            answer = solve_problem(text, kind)
            if answer is None:
                return None
            steps, lines = explain_mark(text, kind)
            steps.append(f'답은 {"동그라미" if answer == "O" else "엑스"}표입니다.')
        elif find_constants(text):
            answer, steps, lines = explain_constants(text)
        elif '=' in text:
            value, (steps, lines) = solve_problem(text), explain_value(text)
            answer = lines[-1]
            if value is None or not check_lines(text, lines) or answer.split('=')[1] != str(value):
                return None
        elif re.search('[a-z]', re.sub(r'\\[a-z]+', '', text)):  # LaTeX 이름은 문자가 아니다
            # '3x+5-2x'만으로는 간단히 하라는 문제인지, 동류항이나 차수를 묻는 문제인지 알 수 없다
            if kind != SIMPLIFY and not re.search(r'[×÷]|\([^()]*[-+]', text):
                return None
            answer, steps, lines = explain_expression(text)
            lines = make_lines(text, lines, MOST_LINES)
        else:
            found = explain(text)
            return Solution(found[0], found[2], found[3]) if found else None
    except (ValueError, ZeroDivisionError, KeyError):
        return None
    if '=' in answer:  # '답은 x는 6입니다'처럼 조사가 겹치지 않게 한다
        steps[-1] = steps[-1].replace('면 답은 ', '면 ').replace('답은 ', '따라서 ')
    if lines is None or len(steps) > MOST_STEPS or len(lines) > MOST_LINES:
        return None
    return Solution(answer, steps, [to_board(line) for line in lines])
