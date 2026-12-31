"""인쇄된 문제만 보고 난이도(LOW, MID, HIGH)를 정한다. 학생의 답은 보지 않는다. ROS와 OCR 모델을 부르지 않는다.

풀이 단계, 필요한 개념, 식의 형태를 0~2점으로 매겨 더한다. 학생 이해도를 계산하는 HMI 담당자가 제안한 기준이다(2026-12-31).
"""
import re

from assistant_ai.equation import INVERSE, OMIT, OTHER, VALUES, find_constants, read_more
from assistant_ai.explain import NUMBER
from assistant_ai.expression import explain_box, explain_expression
from assistant_ai.steps import find_plan

LEVELS = ('LOW', 'MID', 'HIGH')
MID_SCORE, HIGH_SCORE = 2, 4  # 세 점수의 합이 이 값부터 MID, HIGH다
# 안내문이 묻는 것(equation.ASKS)마다 정해 둔 단계 수. ○×문제는 정리하거나 넣기 → 판단하기, 자연수 문제는 소인수분해하기 → 고르기 → 곱하기다
KNOWN_STEPS = {'true': 1, 'solution': 2, 'linear': 2, 'identity': 2, INVERSE: 1, OMIT: 2, 'power': 1, 'factor': 2, 'count': 3, 'gcd': 3, 'lcm': 3}
SIGNED = re.compile(rf'\([-+]?(?:{NUMBER})\)')  # 계산을 묶지 않고 수 하나만 든 괄호


def count_marks(text):
    """수만 있는 식에서 계산할 기호를 센다. 거듭제곱도 하나로 세고, 부호와 분수의 가로줄은 세지 않는다. 예: '-7+(1/2)×(-3)^2' → 3"""
    text = SIGNED.sub('0', re.sub(r'(?<=\))/1(?!\d)', '', text))  # 괄호 뒤의 '/1'은 잘못 읽은 것이다(explain.explain_groups와 같다)
    return len(re.findall(r'[×÷^]|(?<=\))/|/(?=\()|(?<=[\d)])[-+]', text))


def count_steps(text, kind):
    """답을 구할 때까지의 단계 수를 센다. text는 띄어쓰기를 뺀 문제, kind는 안내문이 묻는 것이다. 모르는 꼴이면 ValueError다.

    방정식은 할 일(steps.find_plan)의 수, 계산은 계산할 기호의 수, 문자가 있는 식을 간단히 하는 문제는 해설의 문장 수다.
    """
    if kind in KNOWN_STEPS:
        opened = kind in ('linear', 'identity') and '(' in SIGNED.sub('0', text)  # 괄호를 푸는 일이 는다
        given = kind in ('count', 'gcd', 'lcm') and bool(re.search('[×^]', text))  # 이미 소인수의 곱으로 주었다
        return KNOWN_STEPS[kind] + opened - given
    if VALUES.fullmatch(kind):  # 수를 넣는 일과 넣은 식의 계산이다. 2x처럼 붙여 쓴 것도 곱셈으로 센다
        return 1 + count_marks(re.sub('[a-z]', '0', re.sub(r'(?<=[\w)])(?=[a-z(])', '×', text)))
    if written := read_more(text):  # 식을 세우는 일과 그 계산이다
        return 1 + count_marks(written)
    if '□' in text:
        return len(explain_box(text)[1])
    if '=' in text:  # 항등식의 상수 구하기는 x 앞의 수 비교와 숫자 비교다
        return 2 if find_constants(text) else sum(len(needs) for _, _, needs in find_plan(text))
    return len(explain_expression(text)[1]) if re.search('[a-z]', text) else count_marks(text)


def rate_form(text, kind):
    """식의 형태를 매긴다. 바로 계산하면 0점, 괄호·분수·소수·음수가 있으면 1점, 문장을 식으로 세우면 2점이다.

    뺄셈과, '(+7)'처럼 음수가 아닌 수 하나를 묶은 괄호는 세지 않는다.
    """
    if read_more(text):
        return 2
    given = f'{text},{kind}' if VALUES.fullmatch(kind) else text
    plain = re.sub(rf'\(\+?({NUMBER})\)', r'\1', given)
    return int(bool(re.search(r'[(/]|\d\.\d|(?<![\da-z)\]])-', plain)))


def rate_problem(problem, kind, concepts):
    """문제 글과 필요한 개념 ID(hint.Hint.concepts)로 난이도를 정한다. 개념이나 묻는 것을 모르거나 단계를 셀 수 없으면 빈 글이다."""
    text = re.sub(r'\s', '', problem).rstrip('.')
    try:
        steps = count_steps(text, kind) if concepts and kind not in (OTHER, 'unknown') else 0
    except (ValueError, ZeroDivisionError):
        steps = 0
    if not steps:
        return ''
    score = (steps > 2) + (steps > 4) + min(len(concepts), 3) - 1 + rate_form(text, kind)
    return LEVELS[(score >= MID_SCORE) + (score >= HIGH_SCORE)]
