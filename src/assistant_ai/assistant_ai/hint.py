"""채점한 문제에 필요한 개념과, 학생에게 들려줄 두 문장짜리 힌트를 만든다. LLM을 쓰지 않고 정해 둔 문장에서 고른다.

처음 푸는 문제는 핵심 개념부터, 풀다 만 문제와 틀린 문제는 맞게 푼 곳 다음에 필요한 개념을 말한다.
개념은 그 문제의 대표 개념을 맨 앞에 둔다. HMI가 첫 번째 개념을 가장 크게 세기 때문이다.
답은 말하지 않는다. 모르는 꼴의 문제나 글을 믿을 수 없는 문제는 지어내지 않고 힌트를 비운다. ROS와 OCR 모델을 부르지 않는다.
"""
import re
from collections import namedtuple
from fractions import Fraction

from assistant_ai.equation import INVERSE, MORE, NUMBERS, OMIT, ORDER, OTHER, SIMPLIFY, VALUES, find_constants, read_more
from assistant_ai.explain import explain
from assistant_ai.expression import explain_at, explain_box, explain_expression, explain_omit, say_brackets
from assistant_ai.factor import BARE, explain_factor
from assistant_ai.reading import add_particle
from assistant_ai.steps import find_plan, find_rest, read_lines, split_terms
from assistant_ai.vote import UNREAD

# text는 힌트, concepts는 문제에 쓰이는 개념 ID(맨 앞이 대표 개념), causes는 틀린 원인으로 보이는 개념 ID, lines는 믿을 수 있는 풀이 줄, partly는 맞게 풀다 말았는지
Hint = namedtuple('Hint', 'text concepts causes lines partly', defaults=['', (), (), (), False])
# 개념 ID는 docs/ros2_interfaces.md의 목록에서만 고른다. rule은 개념 설명, act와 last는 문장 중간과 끝에 쓰는 할 일, done은 마친 일의 이름이다.
# rule만으로 할 일까지 알 수 있으면 act가 없어도 되는 것으로 보고 enough를 True로 둔다
Step = namedtuple('Step', 'concepts rule act last done enough', defaults=[False])
STEPS = {
    'substitute': Step(('equation_meaning', 'substitute'), '해는 방정식을 참이 되게 하는 값이니, x 자리에 {value} 넣어요.',
                       'x 자리에 {value} 넣고', 'x 자리에 {value} 넣어 보세요', '해를 넣은 것', True),
    'ratio': Step(('ratio',), '비례식에서는 바깥쪽 두 항의 곱과 안쪽 두 항의 곱이 같아요.',
                  '두 곱을 등호로 이어 방정식을 만들고', '두 곱을 등호로 이어 방정식을 만들어 보세요', '비례식을 방정식으로 바꾼 것'),
    'pair': Step(('equation_meaning',), '두 방정식의 해가 같으니, x만 있는 방정식을 먼저 풀어 x의 값을 구해요.', '', '', '', True),
    'put': Step(('substitute',), '구한 해는 다른 방정식도 참이 되게 해요.',
                '구한 x의 값을 다른 방정식에 넣고', '구한 x의 값을 다른 방정식에 넣어 보세요', 'x의 값을 다른 방정식에 넣은 것'),
    'fraction': Step(('solve_complex', 'lcm'), '양변에 분모의 최소공배수인 {value} 곱하면 분수가 없어져요.',
                     '양변에 {value} 곱해 분수를 없애고', '양변에 {value} 곱해 분수를 없애 보세요', '분수를 없앤 것', True),
    'decimal': Step(('solve_complex',), '양변에 {value} 곱하면 소수가 정수로 바뀌어요.',
                    '양변에 {value} 곱해 소수를 정수로 바꾸고', '양변에 {value} 곱해 소수를 정수로 바꿔 보세요', '소수를 정수로 바꾼 것', True),
    'mixed': Step(('solve_complex', 'lcm'), '소수를 분수로 바꾸고, 양변에 분모의 최소공배수인 {value} 곱하면 정수만 남아요.',
                  '양변에 {value} 곱해 정수로 바꾸고', '양변에 {value} 곱해 정수로 바꿔 보세요', '소수와 분수를 정수로 바꾼 것', True),
    'expand': Step(('distributive', 'solve_complex'), '분배법칙에 따라 괄호 앞의 수를 괄호 안의 모든 항에 곱해요.',
                   '분배법칙으로 괄호를 풀고', '분배법칙으로 괄호를 풀어 보세요', '괄호를 푼 것', True),
    'transpose': Step(('transpose',), '이항, 곧 등호 반대쪽으로 항을 옮기면 부호가 바뀌어요.',
                      '이항해서 {letter} 왼쪽, 숫자는 오른쪽으로 모으고', '이항해서 {letter} 왼쪽, 숫자는 오른쪽으로 모아 보세요', '항을 옮긴 것'),
    'collect': Step(('like_terms',), '동류항, 곧 문자가 같은 항끼리는 더하거나 뺄 수 있어요.',
                    '동류항끼리 모아 계산하고', '동류항끼리 모아 계산해 보세요', '동류항을 계산한 것'),
    'divide': Step(('solve_equation',), '등식은 양변을 0이 아닌 같은 수로 나누어도 성립해요.',
                   '양변을 {front} 앞의 수로 나누고', '양변을 {front} 앞의 수로 나눠 보세요', '{front}의 값을 구한 것')}
# 방정식의 대표 개념. 앞에서부터 찾고 하나도 없으면(이항만 하는 문제) 먼저 쓰는 개념이다. 교재에서 그 문제를 실은 묶음의 제목과 맞췄다:
# 해가 주어질 때 상수 구하기, 괄호·분수·소수가 있거나 비례식인 방정식, 기본 방정식
MAIN = ('equation_meaning', 'solve_complex', 'solve_equation')
# 안내문이 묻는 것(notice.KINDS, equation.INVERSE)마다의 개념과 힌트
MARKS = {
    'linear': (('equation_meaning', 'transpose'), '모든 항을 왼쪽으로 옮겨 정리했을 때 x에 대한 일차식만 남으면 일차방정식이에요. '
                                                  'x의 제곱은 없어지고 x는 남는지 살펴보세요.'),
    'identity': (('equation_meaning', 'like_terms'), '항등식은 x에 어떤 수를 넣어도 늘 참인 등식이에요. 양변을 정리해서 서로 똑같아지는지 살펴보세요.'),
    'solution': (('equation_meaning', 'substitute'), '해는 방정식을 참이 되게 하는 값이에요. 괄호 안의 수를 x 자리에 넣어 양변이 같아지는지 살펴보세요.'),
    'true': (('equality_property',), '등식은 양변에 같은 수를 더하거나 빼거나 곱해도 성립해요. 나눌 때는 0이 아닌 수로 나누는지 살펴보세요.'),
    INVERSE: (('divide',), '두 수의 곱이 1이 될 때, 한 수를 다른 수의 역수라고 해요. 분수로 나타낸 다음, 부호는 그대로 두고 분자와 분모를 바꿔 보세요.')}
# 'ax-9=3x-b'처럼 항등식이 되게 하는 상수 두 개를 구하는 문제의 개념과 힌트
CONSTANTS = ('equation_meaning', 'like_terms'), ('항등식은 x에 어떤 수를 넣어도 참이므로, 양변의 모양이 서로 똑같아야 해요. '
                                                'x 앞의 수는 x 앞의 수끼리, 숫자는 숫자끼리 같다고 놓아 보세요.')

# 문자가 있는 식과 자연수 문제마다의 개념과 힌트. 간단히 하는 문제는 괄호가 있는지에 따라 고른다
EXPRESSIONS = {
    'open': (('expression_add', 'distributive'), '괄호 앞의 수나 부호를 괄호 안의 모든 항에 곱해 괄호를 풀어요. 그다음 문자가 같은 항끼리, 숫자는 숫자끼리 계산해 보세요.'),
    'share': (('expression_add', 'lcm'), '분모가 다르면 분모의 최소공배수로 통분해요. 분자를 괄호로 묶어 계산하고, 동류항끼리 더하거나 빼 보세요.'),
    'collect': (('like_terms',), '문자와 차수가 같은 항이 동류항이에요. 동류항끼리 모아서 문자 앞의 수만 더하거나 빼 보세요.'),
    'multiply': (('expression_multiply',), '수와 식을 곱할 때는 수끼리 곱하고 문자는 그대로 둬요. 나눗셈은 역수의 곱셈으로 바꿔 보세요.'),
    'box': (('expression_add',), '네모만 남도록 나머지 식을 등호 반대쪽으로 옮겨요. 옮길 식을 괄호로 묶고 부호를 바꿔서 계산해 보세요.'),
    'value': (('substitute',), '문자 자리에 주어진 수를 넣어요. 음수와 분수는 괄호로 묶어서 넣고, 거듭제곱부터 차례로 계산해 보세요.'),
    'power': (('power',), '같은 수를 여러 번 곱한 것은 거듭제곱으로 나타내요. 같은 수가 몇 번 곱해졌는지 세어 오른쪽 위에 작게 써 보세요.'),
    'factor': (('prime_factorization',), '소인수분해는 자연수를 소수만의 곱으로 나타내는 거예요. 가장 작은 소수부터 더 나눌 수 없을 때까지 나눠 보세요.'),
    'count': (('divisor_count',), '먼저 소인수분해를 하고 지수를 살펴봐요. 소인수마다 지수에 1을 더한 다음 모두 곱해 보세요.'),
    'gcd': (('gcd', 'prime_factorization'), '각 수를 소인수분해해서 공통인 소인수를 찾아요. 지수가 다르면 작은 것을 골라 곱해 보세요.'),
    'lcm': (('lcm', 'prime_factorization'), '각 수를 소인수분해해서 나오는 소인수를 모두 모아요. 공통인 소인수는 지수가 큰 것을 골라 곱해 보세요.'),
    'omit': (('omit_sign',), '곱셈 기호는 생략하고, 나눗셈은 역수의 곱셈으로 바꿔 분수로 나타내요. 수는 문자 앞에, 문자는 알파벳 순서로 써 보세요.')}


def say(need, part):
    """할 일 하나의 문장 조각을 문자와 수를 넣어 반환한다. part는 Step의 rule, act, last, done 가운데 하나다."""
    return getattr(STEPS[need.name], part).format(
        value=add_particle(need.value, '을', '를') if re.fullmatch(r'-?[\d./]+', need.value) else '주어진 해를',
        letter=add_particle(need.letter, '은', '는'), front=need.letter)


def join_acts(needs):
    """앞에서부터 두 가지 할 일을 이어 권하는 말로 만든다."""
    return ', '.join([*(say(need, 'act') for need in needs[:2][:-1]), say(needs[:2][-1], 'last')]) + '.'


def explain_start(needs):
    """처음부터 푸는 학생에게 할 말을 만든다. 첫 문장은 핵심 개념, 둘째 문장은 할 일이다."""
    names = [need.name for need in needs]
    if names[0] == 'pair':
        needs = [needs[0], *needs[names.index('put'):]][:2]  # 두 식을 푸는 순서만 말한다
    rest = needs[1:] if STEPS[names[0]].enough else needs
    return say(needs[0], 'rule') + (f' {"그다음 " if rest is not needs else ""}{join_acts(rest)}' if rest else '')


def hint_calculation(text):
    """수만 있는 계산식의 (개념 ID, 힌트)를 반환한다. 다룰 수 없으면 힌트가 빈 글이다."""
    marks = {'÷': 'divide', '^': 'signed_power' if re.search(r'\(-[^()]*\)\^', text) else 'power', '×': 'multiply'}
    concepts = [concept for mark, concept in marks.items() if mark in text]
    if added := [concept for mark, concept in (('-', 'subtract'), ('+', 'add')) if re.search(rf'[\d)]\{mark}', text)]:
        concepts = ['mixed_calculation', *concepts] if concepts else added
    solved = explain(text)
    return tuple(concepts) if solved else (), solved[1] if solved else ''


def hint_expression(text, kind):
    """문자가 있는 식과 자연수 문제의 (개념 ID, 힌트)를 반환한다. 풀 수 없는 식이면 둘 다 비어 있다."""
    try:
        if kind in NUMBERS:
            explain_factor(text, kind)
            return EXPRESSIONS[kind]
        if VALUES.fullmatch(kind):
            explain_at(text, {part[0]: Fraction(part[2:]) for part in kind.split(',')})
            return EXPRESSIONS['value']
        if kind == OMIT:
            explain_omit(text)
            return EXPRESSIONS['omit']
        if '□' in text:
            explain_box(text)
            return EXPRESSIONS['box']
        if kind != SIMPLIFY and not say_brackets(text):
            return (), ''
        explain_expression(text)
        if re.search(r'[a-z][^()]*\)/', text):
            return EXPRESSIONS['share']
        if say_brackets(text):  # 3(2x-1)처럼 항이 하나면 더할 것이 없어 곱셈이 대표 개념이다
            concepts, words = EXPRESSIONS['open']
            return concepts if len(split_terms(text)) > 1 else ('expression_multiply', 'distributive'), words
        return EXPRESSIONS['multiply' if re.search('[×÷]', text) else 'collect']
    except (ValueError, ZeroDivisionError):
        return (), ''


def make_hint(reading, state, kind=''):
    """vote.Reading과 채점 결과(GradeResult.grade_state)로 Hint를 만든다. kind는 안내문이 묻는 것이다.

    맞은 문제에는 개념만 있고 힌트가 없다.
    """
    text = re.sub(r'\s', '', reading.text).rstrip('.')
    if reading.reason not in ('', UNREAD) or not text or kind in (ORDER, OTHER) or not kind and BARE.fullmatch(text):
        return Hint()
    if kind in MARKS:
        concepts, words = MARKS[kind]
        return Hint('' if state == 'CORRECT' else words, concepts)
    if '□' in text or kind in (OMIT, *NUMBERS) or '=' not in text and re.search('[a-z]', text):
        concepts, words = hint_expression(text, kind)
        return Hint('' if state == 'CORRECT' else words, concepts)
    if read_more(text):
        return Hint('' if state == 'CORRECT' else '어떤 수보다 큰 수는 더해서, 작은 수는 빼서 구해요. 식으로 쓴 다음 부호에 주의해서 계산해 보세요.',
                    ('add' if MORE.fullmatch(text)[3] == '큰' else 'subtract',))
    if '=' not in text:
        concepts, words = hint_calculation(text)
        return Hint('' if state == 'CORRECT' else words, concepts)
    if find_constants(text):
        return Hint('' if state == 'CORRECT' else CONSTANTS[1], CONSTANTS[0])
    try:
        plan = find_plan(text)
    except (ValueError, ZeroDivisionError):
        return Hint()
    needs, lines = [need for _, _, all_needs in plan for need in all_needs], read_lines(reading.works)
    concepts = tuple(dict.fromkeys(concept for need in needs for concept in STEPS[need.name].concepts))
    main = next((concept for concept in MAIN if concept in concepts), None)
    concepts = tuple(sorted(concepts, key=lambda concept: concept != main))  # 나머지는 푸는 순서대로 둔다
    if state == 'CORRECT' or not needs:
        return Hint('', concepts, (), tuple(lines))
    if not (found := find_rest(text, plan, lines)):
        return Hint(explain_start(needs), concepts, (), tuple(lines))
    finished, rest = found
    done = 'x의 값을 구한 것' if rest[0].name == 'put' else say(finished, 'done')
    # 남은 일이 하나뿐일 때만 그 개념을 틀린 원인으로 본다
    causes = STEPS[rest[0].name].concepts[:1] if state == 'INCORRECT' and len(rest) == 1 else ()
    return Hint(f'{done}까지 맞았어요. {"거기서부터 다시" if state == "INCORRECT" else "이제"} {join_acts(rest)}',
                concepts, causes, tuple(lines), True)
