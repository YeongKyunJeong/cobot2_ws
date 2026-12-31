"""'어떤 수에서 -3을 빼야 할 것을 잘못하여 더했더니 5가 되었다. 바르게 계산한 답을 구하시오.' 같은 문제를 직접 계산해 푼다.

GPT-4o는 뒤바뀐 말과 음수가 함께 나오면 여러 번 물어도 똑같이 틀린다(2026-12-31, 처음 보는 문제 110개 가운데 틀린 둘이 모두 이 꼴). 그래서 이 꼴은 GPT에 묻지 않는다.
글을 읽지 못하면 None이다. LLM과 ROS를 사용하지 않는다.
"""
import re
from collections import namedtuple
from fractions import Fraction

from assistant_ai.equation import evaluate, parse
from assistant_ai.expression import add_up, show_items
from assistant_ai.reading import add_particle

# asked는 바르게 계산한 식을 ax+b라 할 때 묻는 것('a+b')이다. 계산한 답을 그대로 물으면 빈 글이다
Mistake = namedtuple('Mistake', 'unknown right_act right_value wrong_act wrong_value result asked')
ACTS = {'더': '+', '뺄': '-', '빼': '-', '뺐': '-', '뺀': '-', '곱': '×', '나': '÷', '나눈': '÷'}
BACK = {'+': '-', '-': '+', '×': '÷', '÷': '×'}
SAY = {'+': ('을', '를', '더한'), '-': ('을', '를', '뺀'), '×': ('을', '를', '곱한'), '÷': ('으로', '로', '나눈')}
MUST = {'+': '더해야', '-': '빼야', '×': '곱해야', '÷': '나누어야'}
VALUE = r'[-+a-z\d./()^]+?'
ACT = r'(?:더[하해했한]|뺄|빼|뺐|뺀|곱[하해했한]|나[누눠눴눈])'
KNOWN = re.compile(r'(?:잘못(?:하여|해서|보고)?|실수로).*(?:더|빼|뺐|곱|나누|나눴|나눠)')
TOLD = re.compile(rf'어떤([가-힣]{{1,4}}?)(?:에서|에|을|를)({VALUE})(?:을|를|으로|로)({ACT})[가-힣]*?(?:할것을|하는데|할것인데|것을),?(?:잘못(?:하여|해서)?|실수로),?'
                  rf'(?:({VALUE})(?:을|를|으로|로))?({ACT})[가-힣]*?(?:더니|결과가?|니),?({VALUE})(?:이|가)?(?:되었|나왔|이었|였|됐)다\.?(?:이때,?)?바르게계산한(?:답|식|값|결과)'
                  r'(?:[을를]?구하[가-힣]+|[은는]|[을를]ax\+b(?:라고?)?(?:할때|하면),?(?:상수a,b에대하여)?([-+ab\d×/()]+)의값[을은](?:구하[가-힣]+)?)[.?]?')


def is_mistake(text):
    """잘못 계산한 결과에서 바른 답을 찾는 문제인지 본다. 읽지 못해도 True일 수 있다."""
    return bool(KNOWN.search(re.sub(r'\s', '', text))) and '바르게' in text


def read_mistake(text):
    """문제 글을 Mistake로 읽는다. 다른 것을 묻거나 모르는 꼴이면 None이다."""
    found = TOLD.fullmatch(re.sub(r'\s', '', text))
    if not found:
        return None
    unknown, right, right_act, wrong, wrong_act, result, asked = found.groups()
    return Mistake(unknown, ACTS[right_act[0]], right, ACTS[wrong_act[0]], wrong or right, result, asked or '')


def wrap(value, first=False):
    """식에 넣을 값에 필요한 괄호를 붙인다. 예: '-3' → '(-3)', '2x+5' → '(2x+5)', '2/3' → '(2/3)'"""
    value = value[1:-1] if re.fullmatch(r'\([^()]*\)', value) else value
    return value if re.fullmatch(r'[\d.]+[a-z]?', value) or first and re.fullmatch(r'-?[\d.]+(?:/\d+)?', value) else f'({value})'


def attach(value, closed, opened):
    """값이나 식 뒤에 조사를 붙인다. 식이면 마지막 수나 문자의 소리를 따른다. 예: '2x+5' → '2x+5를'"""
    last = re.search(r'(?:\d+/)?(?:\d+|[a-z])$', value.rstrip(')'))[0]
    return value + add_particle(last, closed, opened)[len(last):]


def calculate(first, act, second):
    """두 값을 계산한 등식의 (왼쪽, 값)을 반환한다. 예: ('5', '-', '-3') → ('5-(-3)', '8')"""
    whole = f'{wrap(first, act in "+-")}{act}{wrap(second)}'
    return whole, re.sub(r'\((\d+/\d+)\)$', r'\1', show_items(add_up(parse(whole).items())))


def solve_mistake(text):
    """(답, 해설 문장, 보드 줄)을 반환한다. 읽지 못한 문제면 None, 계산할 수 없으면 ValueError다."""
    told = read_mistake(text)
    if not told:
        return None
    kind = f'어떤 {told.unknown}'
    back, before = calculate(told.result, BACK[told.wrong_act], told.wrong_value)
    fixed, answer = calculate(before, told.right_act, told.right_value)
    closed, opened, done = SAY[told.wrong_act]
    link = add_particle(kind, '을', '를') if told.wrong_act == '÷' else f'{kind}에서' if told.wrong_act == '-' else f'{kind}에'
    steps = [f'잘못 계산한 것은 {link} {attach(told.wrong_value, closed, opened)} {done} 것이고, 결과가 {told.result}입니다.',
             f'거꾸로 계산하면 {add_particle(kind, "은", "는")} {back}={before}입니다.',
             f'이제 {attach(told.right_value, *SAY[told.right_act][:2])} 바르게 {MUST[told.right_act]} 합니다.',
             f'계산하면 {fixed}={answer}입니다.']
    lines = [f'{back}={before}', f'{fixed}={answer}']
    if told.asked:  # 문장은 다섯 개까지라 답을 붙일 자리를 남기고 앞의 두 문장을 잇는다
        form = parse(answer)
        known = {'a': form.get('x', Fraction(0)), 'b': form.get('', Fraction(0))}
        value = str(evaluate(told.asked, known))
        steps[2:] = [f'이제 {attach(told.right_value, *SAY[told.right_act][:2])} 바르게 {MUST[told.right_act]} 하므로, 계산하면 {fixed}={answer}입니다.', f'a={known["a"]}, b={known["b"]}이므로 {told.asked}={value}입니다.']
        return value, steps, [*lines, f'{told.asked}={value}']
    return answer, steps, lines
