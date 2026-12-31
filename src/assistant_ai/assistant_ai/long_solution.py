"""객관식과 문장으로 된 문제의 풀이를 만든다: 음성으로 읽을 해설(최대 5문장)과 화이트보드에 쓸 수식(최대 3줄).

계산으로 풀리는 객관식은 solution.make_solution에 맡기고 끝에 번호만 붙인다. 문장 문제는 story.Teller가 식을 세우고 우리가 푼다.
맞는 번호나 식을 확신할 수 없으면 지어내지 않고 None을 반환한다. ROS를 사용하지 않는다.
"""
import re

from assistant_ai import multiple
from assistant_ai.equation import evaluate, find_constants, gap, parse, root
from assistant_ai.explain import to_board
from assistant_ai.mistake import is_mistake, solve_mistake
from assistant_ai.process import explain_used
from assistant_ai.reading import add_particle
from assistant_ai.solution import MOST_STEPS, Solution, make_solution, reduce, shorten, tidy
from assistant_ai.story import EQUATE, FIELDS, READ, TEXT, VALUES, WRITE, lift_letter, plain
from assistant_ai.written import match_values, split_story

NOTATION = """수식은 분수 1/2, 거듭제곱 2^3, 곱셈 ×, 나눗셈 ÷, 부호와 괄호로만 쓴다. LaTeX와 *는 쓰지 않는다. 2x처럼 문자 앞의 곱셈 기호는 생략한다."""
CANNOT = """문제 글만으로 풀 수 없으면 can을 false로 한다. 그림, 그래프, 표, 수직선이나 보기, 선택지를 봐야 하는데 글에 없을 때, 글이 깨져 뜻을 알 수 없을 때다.
짐작해서 풀지 않는다."""
ANSWERS = """answers에는 구하라고 한 것을 물은 차례대로 넣는다. name은 물은 것의 이름(없으면 빈 글), value는 단위를 뺀 값이다. 예: 8, -3, 1/2, 3x+5, (2, -1), 제4사분면. 소인수분해한 결과는 2^3×3처럼 식 하나로 넣는다.
물음이 (1), (2)로 나뉘어 있으면 마지막 물음의 답만 넣는다. 답이 여러 개면(약수, 모두 고르기) 하나씩 나누어 작은 것부터 넣는다. 보기에서 고르는 문제면 value에 ㄱ처럼 기호만 넣는다. 선택지 ①~⑤가 있으면 choice에 맞는 번호 하나를 넣고, answers에는 선택지에 적힌 글을 넣는다. 선택지가 없으면 choice는 0이다."""
AGAIN = f"""너는 수학 문제를 신중하게 푸는 사람이다. work에 문제의 조건을 하나씩 옮겨 적고, 묻는 것이 무엇인지 확인한 다음 푼다.
부호와 거듭제곱(-2^4은 -16이다), '잘못하여 더했다'처럼 뒤바뀐 말을 조심한다. 구한 답을 조건에 하나씩 넣어 확인하고, 맞지 않으면 다시 푼다.
{ANSWERS}
{NOTATION}
{CANNOT}
{READ}"""
FIELDS[AGAIN] = {'work': TEXT, 'can': {'type': 'boolean'}, 'answers': VALUES, 'choice': {'type': 'integer'}}
BROKEN = (ValueError, ZeroDivisionError, KeyError, IndexError, TypeError)
UNIT = r'(?:cm|km|mm|[mgL%살세원개명권점자루송이마리년시간분초일]*)'


def write_line(equation):
    """식 하나를 보드에 쓸 LaTeX로 바꾼다. x/12처럼 문자가 있는 분수도 세로로 쓴다."""
    return re.sub(r'(?<![\w}])(\d*[a-z])/(\d+)|(?<![\w}])(\d+)/([a-z])(?![a-z])', lambda found: rf'\frac{{{found[1] or found[3]}}}{{{found[2] or found[4]}}}', to_board(equation))


def finish(steps, words):
    """해설의 마지막에 답을 붙인다. 문장 수가 꽉 찼으면 마지막 문장에 이어 붙인다."""
    if len(steps) < MOST_STEPS:
        return [*steps, f'따라서 {words}입니다.']
    return [*steps[:-1], f'{steps[-1].removesuffix("입니다.")}이고, {words}입니다.']


def name_letter(told):
    """GPT가 정한 x의 뜻을 'x로 놓습니다' 문장으로 바꾼다. 읽기 어색한 말이면 물은 것의 이름을 쓴다."""
    text = told['x_means'].strip().rstrip('.')
    found = (re.fullmatch(rf'(.*?[가-힣])(?:[을를])? ?x ?{UNIT}(?:이?라고? ?(?:할 때|한다|하자|놓는다)|로 (?:놓는다|한다|둔다))?', text)
             or re.fullmatch(r'x는 (.*?)(?:이다|인지|입니다)?', text) or re.fullmatch(r'(.*[가-힣]) (?:cm|km|m)', text))
    name = found[1] if found else next((one['name'] for one in told['answers'] if plain(one['value']) == 'x'), '')
    name = name if re.fullmatch(r'[가-힣\d, ]{2,40}', name) else '구하려는 수'
    return f'{add_particle(name, "을", "를")} x로 놓습니다.'


def explain_story(text, tell):
    """문장 문제의 (답 목록 [(이름, 값)], 해설 문장, 보드 줄)을 만든다. 세 번 따로 물은 답이 다르거나 계산이 안 되면 None이다."""
    if not (tell and (rights := tell.solve(text))):
        return None
    told, again = tell.tell((EQUATE, text), (AGAIN, text))
    if not again or not again['can'] or not match_values([(re.sub(r'\s', '', one['name']), evaluate(plain(one['value']))) for one in again['answers']], rights):
        return None  # 채점에서 묻는 두 방법이 똑같이 틀리기도 해서 한 번 더 확인한다
    equation = re.sub(r'\((\d*x/\d+)\)', r'\1', plain(told['equation']))  # (x/12)+(x/4)의 괄호는 필요 없다
    if re.search('[,;]', equation) or re.fullmatch('x=[^x]*|[^x]*=x', equation):  # 개수를 세는 문제에 'x=8'만 세운 것은 풀이가 아니다
        return None
    solved = lift_letter(equation)
    value = f'x={root(gap(solved), "x")}'
    last, answer = shorten(solved, 'x')
    if answer != value:
        return None
    stages = list(reduce(solved, 'x')[0].values())
    lines = list(dict.fromkeys([equation, *stages[-2:]]))
    return rights, [name_letter(told), f'식을 세우면 {equation}입니다.', last], lines


def say_rights(rights, found):
    """구한 것들을 '소는 8, 닭은 5'처럼 잇는다. 하나뿐이고 x의 값(found)과 같으면 '답은 8'이다."""
    if len(rights) == 1 and str(rights[0][1]) == found:
        return f'답은 {found}'
    names = [name if re.fullmatch(r'[가-힣\d ]{1,20}', name) else '' for name, _ in rights]
    return ', '.join(f'{add_particle(name, "은", "는")} {value}' for name, (_, value) in zip(names, rights)) if all(names) else (
        '답은 ' + ', '.join(str(value) for _, value in rights))


def explain_amount(body, tell):
    """값을 묻는 객관식의 (값, 해설 문장, 보드 줄)을 만든다. 모르는 물음이면 None이다."""
    text = multiple.squeeze(body)
    if found := re.fullmatch(rf'등식{multiple.EQUATION}[이가]?x에대한항등식일때,?상수[a-z],[a-z]에대하여([-+a-z\d/()]+)의값은\?', text):
        solution, known = make_solution(found[1]), find_constants(found[1])
        value, letters = evaluate(found[2], known), [f'{letter}={number}' for letter, number in sorted(known.items())]
        return value, [*solution.steps[:-1], f'그러면 {found[2]}={value}입니다.'], [*letters, f'{found[2]}={value}']
    if found := re.fullmatch(rf'(?:일차)?방정식{multiple.EQUATION}의해가x=([a-z])이고,?(?:일차)?방정식{multiple.EQUATION}의해가x=([a-z])일때,?([-+a-z\d/()]+)의값은\?', text):
        (first, one), (second, two) = shorten(found[1], 'x'), shorten(found[3], 'x')
        value = multiple.find_value(body)
        letters = [f'{found[2]}={one[2:]}', f'{found[4]}={two[2:]}']
        return value, [f'첫 번째 방정식은 {first}', f'두 번째 방정식은 {second}', f'{", ".join(letters)}이므로 {found[5]}={value}입니다.'], [*letters, f'{found[5]}={value}']
    if (value := multiple.find_value(body)) is not None:
        solution = make_solution(multiple.restate(body))
        return (value, solution.steps, solution.lines) if solution and evaluate(solution.answer.split('=')[-1]) == value else None
    told = explain_story(body, tell)
    if not told or len(told[0]) != 1:
        return None
    [(_, value)], steps, lines = told
    return value, [*steps, f'구하는 값은 {value}입니다.'] if lines[-1] != f'x={value}' else steps, lines


def explain_choice(problem, mark, kind, tell):
    """맞는 선택지 하나를 골라 (해설 문장, 보드 줄)을 만든다. kind는 multiple.ASKS의 이름이다."""
    choice, number = multiple.squeeze(problem.choices[multiple.MARKS.index(mark)]), multiple.MARKS.index(mark) + 1
    if kind == 'move':
        before, after = choice.split('→')
        moved = reduce(before, 'x')[0].get('move')
        if gap(before) == gap(after):
            return ['이항하면 옮긴 항의 부호가 바뀝니다.', f'{number}번은 {before}에서 {add_particle(after, "으로", "로")} 부호를 바꾸어 바르게 옮겼습니다.'], [before, after]
        if not moved:
            return None
        return ['이항하면 옮긴 항의 부호가 바뀌어야 합니다.', f'{number}번을 바르게 이항하면 {moved}입니다.', '선택지의 식은 부호가 바뀌지 않은 항이 있어 틀렸습니다.'], [before, moved]
    if kind == 'write':
        pairs = [[part.strip() for part in one.split('→')] for one in problem.choices if one]
        spot = [one for one in problem.choices if one].index(problem.choices[number - 1])
        told, = tell.tell((WRITE, '\n'.join(f'{index}. {pair[0]}' for index, pair in enumerate(pairs, 1))))
        mine, shown = plain(told['equations'][spot]['equation']), multiple.squeeze(pairs[spot][1])
        same = multiple.is_same(shown, mine)
        return ([f'{number}번 문장을 식으로 나타내면 {shown}입니다.', '선택지의 식과 뜻이 같습니다.'], [shown]) if same else (
            [f'{number}번 문장을 식으로 바르게 나타내면 {mine}입니다.', '선택지의 식은 이 식과 뜻이 다릅니다.'], [mine])
    solution = make_solution(choice, kind)
    if not solution:
        return None
    steps = [f'{number}번을 살펴봅니다.', *solution.steps[:-1]]  # 마지막 문장은 '답은 동그라미표입니다'다
    return steps, solution.lines


def explain_extreme(problem, mark):
    """'가장 큰 수'처럼 선택지끼리 견주는 물음의 (해설 문장, 보드 줄)을 만든다."""
    values = [evaluate(multiple.squeeze(choice)) for choice in problem.choices]
    number = multiple.MARKS.index(mark)
    listed = ', '.join(f'{index}번은 {value}' for index, value in enumerate(values, 1))
    return ['선택지를 하나씩 계산해서 비교합니다.', f'{listed}입니다.'], [f'{multiple.squeeze(problem.choices[number])}={values[number]}'.replace(f'{values[number]}={values[number]}', str(values[number]))]


def solve_choices(text, tell):
    """객관식의 Solution을 만든다. 답은 번호(①~⑤)다."""
    problem = multiple.split_multiple(text)
    asked = multiple.squeeze(problem.body)
    kind = next((name for words, name in multiple.ASKS if re.search(words, asked)), '')
    mark = multiple.find_right(text, tell)
    if is_mistake(problem.body):
        answer, steps, lines = solve_mistake(problem.body) or ('', None, None)
        fits = [bool(steps and choice) and parse(multiple.squeeze(choice)) == parse(answer) for choice in problem.choices]
        mark = multiple.MARKS[fits.index(True)] if fits.count(True) == 1 else None
    elif used := explain_used(problem.body):
        fits = multiple.pick_used(problem.body, problem.choices)
        mark, (steps, lines) = (multiple.MARKS[fits.index(True)], used) if fits else (None, (None, None))
    elif kind or multiple.pick_extreme(problem.body, problem.choices):
        made = mark and (explain_choice(problem, mark, kind, tell) if kind else explain_extreme(problem, mark))
        steps, lines = made or (None, None)
    else:
        value, steps, lines = explain_amount(problem.body, tell) or (None, None, None)
        amounts = [multiple.read_amount(choice) for choice in problem.choices]
        lost = [one for one, choice in zip(multiple.MARKS, problem.choices) if not choice]
        if steps and mark is None and len(lost) == 1 and value not in amounts and None not in [amount for amount, choice in zip(amounts, problem.choices) if choice]:
            mark = lost[0]  # 읽은 넷이 모두 답이 아니면 체크에 가려 안 읽힌 하나가 답이다(141쪽 13번의 ②)
    if not steps or not mark:
        return None
    return Solution(mark, finish(steps, f'답은 {multiple.MARKS.index(mark) + 1}번'), [write_line(line) for line in lines])


def make_long_solution(text, tell=None):
    """객관식이나 문장 문제의 Solution을 반환한다. 그런 문제가 아니거나 확실하지 않으면 None이다. tell은 story.Teller이고, 없으면 계산으로 풀리는 것만 푼다."""
    try:
        if multiple.split_multiple(text):
            return solve_choices(text, tell)
        if is_mistake(text):
            answer, steps, lines = solve_mistake(text)
            return Solution(answer, finish(steps, f'답은 {answer}'), [write_line(line) for line in lines])
        if not split_story(text) or not (made := explain_story(text, tell)):
            return None
        rights, steps, lines = made
        return Solution(', '.join(f'{name} {value}' for name, value in rights), finish(steps, say_rights(rights, lines[-1].split('=')[1])), [write_line(line) for line in lines])
    except BROKEN:
        return None
