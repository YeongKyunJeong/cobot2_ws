"""GPT가 답을 확인하려고 쓴 짧은 파이썬 코드를 안전하게 실행한다. ROS와 OCR 모델을 부르지 않는다.

'8로 나누면 5가 남는 가장 작은 수'처럼 수를 하나씩 넣어 봐야 하는 문제는 GPT가 말로 풀면 자주 틀리지만, 넣어 보는 코드는 바르게 쓴다.
코드를 그대로 믿고 실행하지 않는다. 허락한 문법과 함수만 썼는지 먼저 보고, 따로 띄운 프로세스에서 시간과 메모리를 묶어 실행한다.
파일을 열거나 통신하거나 다른 모듈을 불러올 수 없다. GPT는 문자가 있는 식을 sympy로 계산하려고 하므로, 같은 이름의 함수를 우리 계산기로 만들어 준다.
"""
import ast
import builtins
import itertools
import json
import math
import re
import resource
import subprocess
import sys
from fractions import Fraction
from pathlib import Path

from assistant_ai.equation import add, multiply, put

SECONDS, MEMORY = 2, 512 * 1024 * 1024  # 끝나지 않는 반복이나 아주 큰 수를 만드는 코드를 멈춘다. 바른 코드는 0.1초 안에 끝난다
MOST_LETTERS = 60  # 답 하나의 최대 글자 수
NODES = (ast.Module, ast.Assign, ast.AugAssign, ast.For, ast.While, ast.If, ast.Break, ast.Continue, ast.Pass, ast.Expr, ast.FunctionDef, ast.Return,
         ast.arguments, ast.arg, ast.Lambda, ast.keyword, ast.Name, ast.expr_context, ast.Constant, ast.Tuple, ast.List, ast.Set, ast.Dict,
         ast.BinOp, ast.UnaryOp, ast.BoolOp, ast.Compare, ast.IfExp, ast.Subscript, ast.Slice, ast.Call, ast.Attribute, ast.Starred, ast.JoinedStr, ast.FormattedValue,
         ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp, ast.comprehension, ast.operator, ast.unaryop, ast.boolop, ast.cmpop)
METHODS = {'append', 'add', 'extend', 'count', 'index', 'items', 'keys', 'values', 'get', 'sort', 'union', 'intersection', 'issubset', 'join', 'numerator', 'denominator', 'subs', 'coeff', 'degree', 'as_poly', 'simplify', 'expand'}
ONE = {'': Fraction(1)}
USUAL = ('abs', 'min', 'max', 'sum', 'len', 'sorted', 'range', 'set', 'list', 'tuple', 'dict', 'int', 'str', 'float', 'round', 'all', 'any', 'zip', 'enumerate', 'map', 'filter', 'reversed',
         'divmod', 'pow', 'bool', 'next', 'isinstance')


class Form:
    """문자가 있는 식이나 분수식. parts는 분자, under는 분모이고 equation.parse의 결과와 같은 {문자 묶음: 계수}다."""

    def __init__(self, parts, under=None):
        """분모가 수뿐이면 분자를 나누어 없앤다."""
        under = under or ONE
        if set(under) == {''}:
            parts, under = {key: Fraction(value) / under[''] for key, value in parts.items()}, ONE
        self.parts, self.under = {key: value for key, value in parts.items() if value}, under

    def __add__(self, other):
        other = lift(other)
        return Form(add(multiply(self.parts, other.under), multiply(other.parts, self.under)), multiply(self.under, other.under))

    def __mul__(self, other):
        other = lift(other)
        return Form(multiply(self.parts, other.parts), multiply(self.under, other.under))

    def __truediv__(self, other):
        other = lift(other)
        if not other.parts:
            raise ZeroDivisionError
        return self * Form(other.under, other.parts)

    def __neg__(self):
        return self * -1

    def __sub__(self, other):
        return self + -lift(other)

    def __rsub__(self, other):
        return lift(other) - self

    def __rtruediv__(self, other):
        return lift(other) / self

    def __pow__(self, power):
        return math.prod([self] * power, start=lift(1))

    def __eq__(self, other):
        return isinstance(other, (Form, int, Fraction, float)) and not (self - other).parts

    def __hash__(self):
        return hash(tuple(sorted(self.parts.items())))

    __radd__, __rmul__ = __add__, __mul__

    def subs(self, letter, value):
        """문자 자리에 수를 넣는다."""
        return lift(Form(put(self.parts, str(letter), exact(value)))) / Form(put(self.under, str(letter), exact(value)))

    def coeff(self, letter, power=1):
        """문자의 계수를 반환한다."""
        return self.parts.get(str(letter) * power, Fraction(0))

    def degree(self, *_):
        """식의 차수를 반환한다. 분모에 문자가 있으면 다항식이 아니므로 -1이다."""
        return max(map(len, self.parts), default=0) if self.under == ONE else -1

    def simplify(self, *_):
        """이미 정리되어 있으므로 그대로 반환한다."""
        return self

    expand = as_poly = simplify

    def __str__(self):
        """'3x+5'나 '12/x'처럼 적는다. 문자가 많은 항부터 쓴다."""
        if self.under != ONE:
            return '/'.join(f'({text})' if len(parts) > 1 else text for parts in (self.parts, self.under) for text in [str(Form(parts))])
        text = ''
        for key, value in sorted(self.parts.items(), key=lambda part: (-len(part[0]), part[0])):
            size = abs(value)
            text += ('-' if value < 0 else '+') + (key if key and size == 1 else f'({size}){key}' if key and size.denominator > 1 else f'{size}{key}')
        return re.sub(r'([a-z])\1', r'\1^2', text.removeprefix('+')) or '0'


class Eq(Form):
    """등식. 왼쪽에서 오른쪽을 뺀 식으로 다루고, 적을 때는 '왼쪽=오른쪽'이다."""

    def __init__(self, left, right=0):
        """분모에 문자가 있으면 양변에 분모를 곱한 것으로 본다."""
        self.sides = lift(left), lift(right)
        super().__init__((self.sides[0] - self.sides[1]).parts)

    def __str__(self):
        return '='.join(map(str, self.sides))


def exact(value):
    """수를 분수로 바꾼다. 소수는 적힌 그대로의 값이 되게 한다. 예: 1.2 → 6/5, 0.1+0.2 → 3/10"""
    return Fraction(value).limit_denominator(10 ** 6) if isinstance(value, float) else Fraction(value)


def lift(value):
    """수를 식으로 바꾼다. 식은 그대로다."""
    return value if isinstance(value, Form) else Form({'': exact(value)})


def symbols(names, **_):
    """문자를 만든다. 'x y'처럼 여러 개면 차례대로 반환한다."""
    made = [Form({name: Fraction(1)}) for name in re.findall('[a-zA-Z]', names)]
    return made[0] if len(made) == 1 else made


def solve(equations, letters=None, **_):
    """일차방정식이나 연립일차방정식을 푼다. 식 하나면 [해], 여러 개면 {문자: 해}다. 해가 하나로 정해지지 않으면 ValueError다. 식은 0과 같다고 본다."""
    if callable(equations):
        equations = equations(Form({'x': Fraction(1)}))
    many = isinstance(equations, (list, tuple))
    rows, found = [lift(one).parts for one in (equations if many else [equations])], {}
    if any(len(key) > 1 for row in rows for key in row):
        raise ValueError('일차식이 아님')
    for _ in range(len(rows)):
        row = next((one for one in rows if set(one) - {''}), None)
        if row is None:
            break
        letter = max(set(row) - {''})
        known = {key: -value / row[letter] for key, value in row.items() if key != letter}  # letter = known
        rows = [add({key: value for key, value in one.items() if key != letter}, {key: value * one.get(letter, 0) for key, value in known.items()}) for one in rows if one is not row]
        found = {name: add({key: value for key, value in one.items() if key != letter}, {key: value * one.get(letter, 0) for key, value in known.items()}) for name, one in found.items()} | {letter: known}
    if not found or any(set(value) - {''} for value in found.values()) or any(rows):
        raise ValueError('해가 하나가 아님')
    return {symbols(name): value.get('', Fraction(0)) for name, value in sorted(found.items())} if many else [next(iter(found.values())).get('', Fraction(0))]


def divisors(number):
    """자연수의 약수를 작은 것부터 반환한다."""
    return [one for one in range(1, number + 1) if number % one == 0]


def factors(number):
    """자연수를 소인수분해해 {소인수: 지수}로 반환한다. 예: 12 → {2: 2, 3: 1}"""
    found, prime = {}, 2
    while number > 1:
        while number % prime == 0:
            found[prime], number = found.get(prime, 0) + 1, number // prime
        prime += 1
    return found


def same(value, *_, **__):
    """simplify와 expand 자리에 쓴다. 우리 식은 늘 정리되어 있다."""
    return value


# 코드에서 쓸 수 있는 함수. 여기 없는 이름을 부르면 오류가 나서 답을 쓰지 않는다
TOOLS = {'Fraction': Fraction, 'Rational': Fraction, 'gcd': math.gcd, 'lcm': math.lcm, 'prod': math.prod, 'isqrt': math.isqrt, 'divisors': divisors, 'factors': factors, 'factorint': factors,
         'is_prime': lambda number: len(divisors(number)) == 2, 'isprime': lambda number: len(divisors(number)) == 2,
         'combinations': itertools.combinations, 'permutations': itertools.permutations, 'product': itertools.product,
         'symbols': symbols, 'solve': solve, 'Eq': Eq, 'simplify': same, 'expand': same, 'print': lambda *_: None,
         **{name: getattr(builtins, name) for name in USUAL}}


def check(code):
    """코드를 문법 나무로 바꿔 반환한다. 허락하지 않은 문법이나 밑줄로 시작하는 이름이 있으면 ValueError다."""
    code = code if '\n' in code else code.replace('\\n', '\n')  # 줄바꿈을 글자로 적어 보내기도 한다
    code = re.sub(r'^\s*(?:from|import)\s+(?:math|fractions|itertools|sympy)\b.*$', '', code, flags=re.M)  # 이미 있는 함수를 불러오려는 줄은 필요 없다
    tree = ast.parse(re.sub(r'\b(?:math|fractions|itertools|sympy)\.(?=[a-zA-Z])', '', code))
    for node in ast.walk(tree):
        name = str(getattr(node, 'id', None) or getattr(node, 'arg', None) or getattr(node, 'name', None) or '')
        if not isinstance(node, NODES) or name.startswith('_') or isinstance(node, ast.Attribute) and node.attr not in METHODS:
            raise ValueError(f'허락하지 않은 코드: {type(node).__name__} {name or getattr(node, "attr", "")}')
    return tree


def show(value):
    """코드가 구한 값을 글의 목록으로 바꾼다. 여러 개면 차례대로, 집합이면 작은 것부터다. 예: Fraction(1, 2) → ['1/2'], [3, 5] → ['3', '5']"""
    if isinstance(value, dict):
        value = list(value.values())
    if isinstance(value, (list, tuple, set, frozenset, range)):
        return [one for part in (sorted(value) if isinstance(value, (set, frozenset)) else value) for one in show(part)]
    value = exact(value) if isinstance(value, float) else value
    if not isinstance(value, (int, Fraction, float, str, Form)) or len(str(value)) > MOST_LETTERS:
        raise ValueError('답이 될 수 없는 값')
    return ['O' if value else 'X'] if isinstance(value, bool) else [str(value)]


def run(code):
    """코드를 실행해 (answer의 글 목록, choice의 번호)를 반환한다. 허락하지 않은 코드거나 오류가 나거나 시간을 넘기면 None이다."""
    try:
        check(code)
        start = f'import sys; sys.path.insert(0, {str(Path(__file__).resolve().parents[1])!r}); from assistant_ai.program import main; main()'
        done = subprocess.run([sys.executable, '-I', '-X', 'utf8', '-c', start], input=code, capture_output=True, encoding='utf-8', timeout=SECONDS + 1, env={})
        answers, choice = json.loads(done.stdout)
        return (answers, choice) if answers and '' not in answers and 0 <= choice <= 5 else None
    except (ValueError, SyntaxError, RecursionError, OSError, subprocess.SubprocessError):
        return None


def main():
    """따로 띄운 프로세스에서 코드를 실행하고 answer와 choice를 적어 보낸다."""
    resource.setrlimit(resource.RLIMIT_CPU, (SECONDS, SECONDS))
    resource.setrlimit(resource.RLIMIT_AS, (MEMORY, MEMORY))
    names = {**TOOLS, '__builtins__': {}}
    exec(compile(check(sys.stdin.read()), '확인용 코드', 'exec'), names)  # check를 지나야만 여기에 온다
    print(json.dumps([show(names['answer']), int(names.get('choice') or 0)], ensure_ascii=False))
