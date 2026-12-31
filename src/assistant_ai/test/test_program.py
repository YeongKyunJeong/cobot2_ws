"""GPT가 쓴 코드를 안전하게 실행하는지 확인한다. 인터넷을 쓰지 않는다."""
from fractions import Fraction

import pytest

from assistant_ai.program import check, run, show


@pytest.mark.parametrize('code,expected', [
    ('answer = next(n for n in range(1, 500) if n % 9 == 4 and n % 7 == 2)', (['58'], 0)),
    ('from math import gcd\nanswer = gcd(42, 70)', (['14'], 0)), ('import sympy\nx = sympy.symbols("x")\nanswer = sympy.solve(sympy.Eq(3*x - 4, 11), x)', (['5'], 0)),
    ('x, y = symbols("x y")\nanswer = solve([x + y - 9, x - y - 1])', (['5', '4'], 0)), ('answer = {8, 2, 4}', (['2', '4', '8'], 0)),
    ('values = [3, -5, 1]\nchoice = values.index(min(values)) + 1\nanswer = min(values)', (['-5'], 2)), ('x = symbols("x")\nanswer = 2*(x + 3) - x', (['x+6'], 0)),
    ('a = 1\\nanswer = a + 1', (['2'], 0)), ('answer = Fraction(3, 4) - 0.5', (['1/4'], 0))])
def test_run(code, expected):
    """수를 넣어 보는 코드와 방정식을 푸는 코드를 실행해 답과 번호를 주는지 확인한다."""
    assert run(code) == expected


@pytest.mark.parametrize('code', [
    'import os\nanswer = os.getcwd()', 'answer = open("/etc/passwd").read()', 'answer = ().__class__', 'answer = __import__("os")', 'answer = eval("1")',
    'with open("a") as f:\n    answer = 1', 'answer = "a".format(1)', 'class A:\n    pass\nanswer = 1', 'answer = getattr(1, "real")', 'answer = 1 +', 'value = 1',
    'answer = []', 'answer = 1 / 0', 'answer = "9" * 100', 'choice = 9\nanswer = 1', 'x = symbols("x")\nanswer = solve(x*x - 4)'])
def test_refuse(code):
    """파일, 통신, 숨은 이름을 쓰는 코드와 오류가 나거나 답이 없는 코드는 답을 주지 않는지 확인한다."""
    assert run(code) is None


@pytest.mark.parametrize('code', ['while True:\n    pass\nanswer = 1', 'answer = len(list(range(10 ** 12)))'])
def test_stop(code):
    """끝나지 않거나 메모리를 많이 쓰는 코드를 멈추는지 확인한다."""
    assert run(code) is None


def test_check():
    """허락하지 않은 문법은 실행하기 전에 막는지 확인한다."""
    for code in ('import os', 'x.y = 1', 'del x', 'lambda: __name__', 'global x', 'async def f(): pass'):
        with pytest.raises(ValueError):
            check(code)


def test_show():
    """값을 책에 쓰는 글로 바꾸고, 답이 될 수 없는 값은 막는지 확인한다."""
    assert show([Fraction(1, 2), 3, 0.25, True]) == ['1/2', '3', '1/4', 'O']
    with pytest.raises(ValueError):
        show(None)
