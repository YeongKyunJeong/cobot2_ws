"""계산식의 답, 힌트, 풀이 문장을 검사한다. 기준 답은 78, 79쪽의 실제 문제에서 골랐다."""
import re

import pytest

from assistant_ai.explain import clean, explain


@pytest.mark.parametrize('latex, answer', [
    (r'\[\left(-\frac{9}{20}\right) \div (-6) \times \left(-\frac{4}{3}\right)\]', '-1/10'),
    (r'\Bigl(+\frac{9}{5}\Bigr)\div\Bigl(+\frac{3}{10}\Bigr)', '6'),
    (r'(+2,1)\div\left(-\frac{7}{5}\right)', '-3/2'),
    (r'3\times(-1)^{2}-5^{2}\div\frac{1}{3}+2', '-70'),
    (r'(-3)^{3}-(-2)^{4}\div(-4)\times5', '-7'),
    (r'-7+\frac{12}{5}\times\left(-\frac{5}{4}\right)', '-10'),
    (r'(-8)\div\left(\frac{2}{5}\right)=(-8)\times\square', '-20'), ('3+5-10', '-2'), ('3 \\times 4', '12'),
    ('(-4)×{5-(-2)}+12÷(-3)', '-32'), (r'2-[3-\{4-(5-6)\}]', '4')])
def test_answer(latex, answer):
    """OCR이 돌려주는 여러 표기에서 정확한 답을 구하고, 문장 수를 지키며, 힌트에 답을 말하지 않는다."""
    result, hint, steps, board = explain(latex)
    assert result == answer
    assert 1 <= len(steps) <= 5 and re.search(rf'답은 {answer}(?:, 소수로는 -?[\d.]+)?입니다\.$', steps[-1])
    assert re.sub(r'\\frac\{(\d+)\}\{(\d+)\}', r'\1/\2', board[-1]).lstrip('=') == answer
    assert len(board) <= 3 and not set('÷/^') & set(''.join(board))
    assert 1 <= hint.count('.') <= 2 and not any(letter.isdigit() for letter in hint)


def test_longest():
    """소수, 거듭제곱, 나눗셈, 덧셈이 모두 있어도 풀이는 5문장이다."""
    answer, _, steps, _ = explain('0.5÷(-2)^2+3×(1/4)')
    assert (answer, len(steps)) == ('7/8', 5)


@pytest.mark.parametrize('text', ['', '4', '-9/20', '3+', '2x+3', '4÷0', '3/0', r'(\text{-}2)^3×3', '((1+2)×3', '4÷(1-1)', '□÷8', '2^10×3', '(1-3)×2^10'])
def test_unknown(text):
    """다룰 수 없는 식이나 0으로 나누는 식은 답을 지어내지 않는다."""
    assert explain(text) is None


def test_clean():
    """등호 뒤는 버리고 쉼표로 읽힌 소수점을 고친다."""
    assert clean(r'\[(+2,1) \div 3 = \square\]') == '(+2.1)÷3'


@pytest.mark.parametrize('text, lines', [
    ('(-9/20)÷(-6)×(-4/3)',
     [r'\left(-\frac{9}{20}\right)×\left(-\frac{1}{6}\right)×\left(-\frac{4}{3}\right)', r'=-\frac{1}{10}']),
    ('(-3)^3-(-2)^4÷(-4)×5', [r'-27-16×\left(-\frac{1}{4}\right)×5', '=-27-(-20)', '=-7']),
    ('(-8)×3', ['(-8)×3', '=-24']), ('-(-2)×(-3)', ['-(-2)×(-3)', '=-6']),
    ('3+5-10', ['3+5-10', '=-2']), ('5×0+2', ['5×0+2', '=0+2', '=2'])])
def test_board(text, lines):
    """판서할 줄은 분수를 세로로, 음수를 괄호로 쓰고, 같은 줄을 두 번 쓰지 않는다."""
    assert explain(text)[3] == lines
