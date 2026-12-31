"""처음 보는 문제의 정답을 여러 방법으로 따로 구해 하나로 정한다. ROS와 OCR 모델을 부르지 않는다.

GPT-4o에게 지시문을 달리해 서로 모르게 묻는다. 말로 푸는 것과, 답을 찾는 코드를 쓰게 해 우리가 실행하는 것(program)이 있다. 책에 인쇄된 글만 보낸다.
모두 같으면 그 답을 쓰고, 하나라도 다르면 더 묻고 심판에게 나온 답을 하나씩 넣어 보게 한 뒤 표를 견준다. 그래도 가릴 수 없으면 None이다.
"""
import re
from collections import namedtuple

from assistant_ai import program
from assistant_ai.board import is_steady
from assistant_ai.compare import is_agreed, read_equation
from assistant_ai.equation import evaluate
from assistant_ai.expression import add_up, show_items
from assistant_ai.story import FIELDS, READ, TEXT, VALUES

NOTATION = """수식은 분수 1/2, 거듭제곱 2^3, 곱셈 ×, 나눗셈 ÷, 부호와 괄호로만 쓴다. LaTeX와 *는 쓰지 않는다. 2x처럼 문자 앞의 곱셈 기호는 생략한다."""
CANNOT = """문제 글만으로 풀 수 없으면 can을 false로 한다. 그림, 그래프, 표, 수직선이나 보기, 선택지를 봐야 하는데 글에 없을 때, 글이 깨져 뜻을 알 수 없을 때다.
짐작해서 풀지 않는다."""
ANSWERS = """answers에는 구하라고 한 것을 물은 차례대로 넣는다. name은 물은 것의 이름(없으면 빈 글), value는 단위를 뺀 값이다. 예: 8, -3, 1/2, 3x+5, (2, -1), 제4사분면. 소인수분해한 결과는 2^3×3처럼 식 하나로 넣는다.
물음이 (1), (2)로 나뉘어 있으면 마지막 물음의 답만 넣는다. 답이 여러 개면(약수, 모두 고르기) 하나씩 나누어 작은 것부터 넣는다. 보기에서 고르는 문제면 value에 ㄱ처럼 기호만 넣는다. 선택지 ①~⑤가 있으면 choice에 맞는 번호 하나를 넣고, answers에는 선택지에 적힌 글을 넣는다. 선택지가 없으면 choice는 0이다."""
REST = '\n'.join((ANSWERS, NOTATION, CANNOT, READ))
CHECK = f"""너는 중학교 1학년 수학 시험의 정답을 만드는 검토자다. work에 문제를 처음부터 풀고 다른 방법으로 한 번 더 확인한다. 선택지나 보기가 있으면 하나씩 모두 계산해 맞는지 적는다.
{REST}"""
COUNT = f"""너는 남이 낸 답을 믿지 않고 직접 확인하는 사람이다. work에 문제의 조건을 번호를 매겨 하나씩 적는다.
수를 찾는 문제면 될 수 있는 수를 조건에 차례로 넣어 본다. 가장 작은 것을 물으면 작은 수부터, 가장 큰 것을 물으면 큰 수부터 넣어 처음으로 모든 조건에 맞는 것을 고른다.
다른 문제는 식을 세워 한 줄씩 풀고, 나온 답을 조건마다 넣어 맞는지 적는다. 선택지나 보기는 하나씩 참인지 거짓인지 적는다.
{REST}"""
AGAIN = f"""너는 수학 문제를 신중하게 푸는 사람이다. work에 문제의 조건을 하나씩 옮겨 적고, 묻는 것이 무엇인지 확인한 다음 푼다.
부호와 거듭제곱(-2^4은 -16이다), '잘못하여 더했다'처럼 뒤바뀐 말을 조심한다. 구한 답을 조건에 하나씩 넣어 확인하고, 맞지 않으면 다시 푼다.
{REST}"""
SIMPLE = f"""중학교 1학년 수학 문제를 푼다. work에 풀이를 한 줄씩 쓴다.
{REST}"""
JUDGE = f"""중학교 1학년 수학 문제와, 여러 사람이 낸 답이 있다. 어느 답이 맞는지 가린다. 많은 사람이 냈다고 맞는 답은 아니다.
work에 문제의 조건을 하나씩 적고, 답마다 그 조건에 실제로 넣어 계산해 맞는지 틀린지 적는다. '가장 작은 수'처럼 하나를 고르는 문제면 조건에 맞는 답끼리 견준다.
모든 조건에 맞는 답이 하나면 그것을 고르고, 없으면 처음부터 다시 풀어 구한 답을 적는다.
{REST}"""
CODE = f"""  방정식은 x = symbols('x')로 문자를 만들고 answer = solve(Eq(왼쪽, 오른쪽), x)[0]처럼 푼다. 식으로 답하는 문제도 문자를 만들어 계산한 식을 answer에 넣는다.
  답이 여러 개면 물은 차례대로 목록으로 넣고 단위는 붙이지 않는다. 사분면은 '제4사분면'처럼, 좌표는 f'({{x}},{{y}})'처럼 글로 넣는다. 보기에서 고르는 문제면 answer에 'ㄱ'처럼 기호를 넣는다.
  음수는 괄호로 묶는다. 'a보다 -3만큼 작은 수'는 a-(-3)이고, '-3을 뺐더니'는 -(-3)이다. -2^4은 -(2**4)이고 (-2)^4은 (-2)**4이다.
  import 없이 바로 쓸 수 있는 함수: Fraction, gcd, lcm, prod, divisors(n)은 약수 목록, factors(n)은 {{소인수: 지수}}, is_prime(n), combinations, permutations, product, symbols, Eq, solve, 파이썬 기본 함수.
  분수는 Fraction(1, 3), 소수는 Fraction('0.3')으로 쓴다. print, 클래스, try는 쓰지 않는다.
{READ}"""
PROGRAM = f"""너는 중학교 1학년 수학 문제의 답을 파이썬 코드로 확인하는 사람이다.
- plan: 문제의 조건과 묻는 것을 빠짐없이 하나씩 옮겨 적는다. 무엇이 정해지지 않은 값인지 적는다.
- can: 코드로 답을 구할 수 있으면 true다. 그림, 그래프, 표가 있어야 하는데 글에 없거나, 부등호나 문장으로 답하는 문제면 false로 하고 code를 비운다.
- code: 답을 구하는 짧은 파이썬 코드다. 마지막에 변수 answer에 답을 넣는다.
  수를 찾거나 세는 문제는 공식으로 바로 구하지 말고, 조건을 있는 그대로 적어 될 수 있는 값을 range로 모두 넣어 보고 맞는 것을 고른다. 사이에 있는 수는 부등호로 비교한다.
  선택지 ①~⑤가 있으면 다섯 개를 모두 확인해 맞는 번호를 변수 choice에 1~5로 넣고, answer에는 그 선택지의 값을 넣는다.
{CODE}"""
SEARCH = f"""너는 다른 사람이 낸 수학 답을 믿지 않고, 답이 될 수 있는 것을 전부 넣어 보는 프로그램을 짜는 사람이다. 문제는 중학교 1학년 수학이다.
- plan: 문제에 나온 조건을 빠짐없이 번호를 매겨 적는다. 그 답이 문제의 상황(사람 수, 의자 수, 나머지, 두 자리 수 등)과 맞는지 볼 방법도 적는다.
- can: 코드로 답을 구할 수 있으면 true다. 그림이나 표가 있어야 하는데 글에 없으면 false로 하고 code를 비운다.
- code: 짧은 파이썬 코드다. 먼저 조건을 하나도 빠짐없이 확인하는 함수 ok(...)를 쓴다. 조건은 문제에 적힌 말 그대로 쓴다. 공식(최소공배수, 약수의 개수 등)으로 바꾸어 쓰지 않는다.
  그다음 넉넉한 범위(예: range(1, 3000), 음수가 될 수 있으면 range(-300, 301))를 모두 넣어 ok인 것을 모으고, 묻는 것(가장 작은 수, 개수, 합 등)을 구해 변수 answer에 넣는다.
  선택지 ①~⑤가 있으면 선택지마다 맞는지를 참과 거짓의 목록 checks로 만들고 choice = checks.index(True) + 1로 번호를 구한다. 옳지 않은 것을 물으면 checks.index(False) + 1이다. answer에도 그 번호를 넣는다.
{CODE}"""
for prompt in (CHECK, COUNT, AGAIN, SIMPLE, JUDGE):
    FIELDS[prompt] = {'work': TEXT, 'can': {'type': 'boolean'}, 'answers': VALUES, 'choice': {'type': 'integer'}}
FIELDS[PROGRAM] = FIELDS[SEARCH] = {'plan': TEXT, 'can': {'type': 'boolean'}, 'code': TEXT}
FIRST, SECOND = (CHECK, COUNT, PROGRAM), (AGAIN, SIMPLE, SEARCH, JUDGE)
WEIGHTS = {PROGRAM: 2, SEARCH: 2}  # 실제로 실행해 구한 답은 두 표로 친다. 나머지는 한 표다
LEAST, MARGIN = 3, 2  # 답을 정하는 데 필요한 표와, 다음으로 많은 답과의 차이
BROKEN = (ValueError, ZeroDivisionError, KeyError, IndexError, TypeError, AttributeError)
STEPS = ('step1', 'step2', 'step3', 'step4')
MORE = re.compile(r'((?<![\d./])[-+]?\d+(?:[./]\d+)?|(?<![a-z])[a-z])보다\s*([-+]?\d+(?:[./]\d+)?)만큼\s*(큰|작은)\s*수')
FIGURE = re.compile(r'(?:다음|오른쪽|왼쪽|위의?|아래의?|주어진)\s*(?:그림|그래프|수직선|표|좌표평면)(?:[은는이가의을를과와에]|\s|$)')  # 사진 속 그림을 봐야 할 수 있는 말
BULLET = re.compile(r'^\s*(?:[-•*]|\(?\d{1,2}[.)])\s+', re.M)  # 풀이의 목록 표시. '- 4=2^2'의 줄표를 빼기로 읽지 않게 한다
FALSE = re.compile(r'거짓|않|아니|틀[리렸]|≠|안 맞|맞지')  # 선택지를 하나씩 넣어 보며 '5=6이 되어 거짓이다'라고 적은 줄은 틀린 계산이 아니다
FORCED = re.compile(r'선택지에[^.\n]{0,20}없|없으[니므][^.\n]{0,20}(?:선택|고[르른])')  # 구한 값이 선택지에 없는데도 하나를 고른 풀이다. 답 번호가 우연히 맞아도 믿지 않는다
ASKED = re.compile(r'[시지]\s*[오요]|[세하]\s*[요라]|\?|구하|[어아여]라|고르|은$|는$|인가|무엇|까$|(?:[하내넣]기|값|×)\)$')  # 무엇을 묻는지 알 수 있는 말. 뒤의 것은 equation.ASKS가 붙인 말이다
UNKNOWN = re.compile(r'안내문을 알 수 없음|로 답하기\)')  # 채점할 때 안내문을 읽지 못한 문제
LETTER = re.compile(r'(?<![a-zA-Z])[abknxyz](?![a-zA-Z가-힣]|\s*=)')  # 식에 쓰는 문자. 단위(cm, g)와 'y축', 'x=3'의 문자는 세지 않는다
# GPT가 거꾸로 읽는 말과 덧붙일 뜻. 작은 종이를 이어 붙이는 문제를 큰 종이를 자르는 문제로, 남고 모자라는 문제를 사람 수가 다른 문제로,
# 가로 방향으로 낸 길의 넓이를 세로의 길이로 구했다(2026-12-31, 처음 보는 문제에서 답이 갈린 것들)
NOTES = ((re.compile(r'(?:두|세|다른|모든|작은|큰|인|의)\s*소수(?!점|\s*(?:부분|첫|둘|셋))'), '소수는 1과 자기 자신만을 약수로 가지는 자연수 2, 3, 5, 7, 11, …이다. 0.5 같은 수가 아니다.'),
         (re.compile(r'(?:이어\s*붙여|쌓아)[^.]*(?:정사각형|정육면체)'), '이어 붙이거나 쌓아 만든 큰 도형의 한 변의 길이는 처음 도형의 길이들의 공배수이다.'),
         (re.compile(r'남고[^.]*(?:부족|모자라)|(?:부족|모자라)[^.]*남는'), '나누어 받는 쪽의 수와 나누어 주는 것의 전체 수는 두 경우에 똑같다.'),
         (re.compile(r'분수[^.]*(?:어느\s*것|각각|모두)[^.]*곱[하해][^.]*자연수'), '구하는 분수의 분자는 주어진 분모들의 공배수이고, 분모는 주어진 분자들의 공약수이다. 가장 작은 것은 (분모들의 최소공배수)/(분자들의 최대공약수)이다.'),
         (re.compile(r'(?:가로|세로)\s*방향[^.]*길|길[^.]*(?:가로|세로)\s*방향'), '가로 방향으로 낸 길의 넓이는 (가로의 길이)×(길의 폭)이고, 세로 방향으로 낸 길의 넓이는 (세로의 길이)×(길의 폭)이다.'))

# told는 GPT의 답, prompt는 그때의 지시문, weight는 표의 무게(풀이나 칠판 식에 틀린 계산이 있으면 0)다
Vote = namedtuple('Vote', 'told prompt weight')
# told는 정한 답 {choice, answers, work}, votes는 그 답을 낸 표들, others는 다르게 나온 답들이다
Agreed = namedtuple('Agreed', 'told votes others')


def is_asked(text):
    """무엇을 묻는지 글에 있는지 확인한다. 식만 있고 안내문을 읽지 못했으면 '등식으로 나타내기'인지 '해 구하기'인지 알 수 없어 False다."""
    return bool(ASKED.search(text.strip())) and not UNKNOWN.search(text)


def clarify(text):
    """GPT가 거꾸로 읽는 말에 계산할 식이나 뜻을 덧붙인다. 예: '10보다 -3만큼 작은 수' → '10보다 -3만큼 작은 수(10-(-3))'"""
    text = MORE.sub(lambda found: f'{found[0]}({found[1]}{"+" if found[3] == "큰" else "-"}({found[2]}))', text)
    notes = [note for words, note in NOTES if words.search(text)]
    return f'{text}\n(참고: {" ".join(notes)})' if notes else text


def is_sound(told, problem=''):
    """풀이에 적힌 수의 계산이 모두 맞는지 본다. '-2^4=16'처럼 틀린 등식이 하나라도 있거나, 구한 값이 선택지에 없는데 억지로 골랐으면 False다.

    나머지가 있는 나눗셈과, 문제에 이미 적혀 있던 등식('36=2^3×3^2는 틀렸다')은 보지 않는다.
    """
    printed = re.sub(r'\s', '', problem)
    text = '\n'.join(told.get(name, '') for name in ('work', *STEPS)).replace('\\n', '\n')
    if FORCED.search(text):
        return False
    text = '\n'.join(line for line in text.split('\n') if not FALSE.search(line))
    text = re.sub(r'(?<=\d),(?=\d{3}(?!\d))', '', BULLET.sub('', text)).replace('*', '×').replace('·', '×').replace('−', '-')
    for found in re.finditer(r'[\da-z.+\-×÷/^() ]+(?:=[\da-z.+\-×÷/^() ]+)+', text):
        if re.search(r'\d +[\d(]', found[0]) or re.match(r'\s*(?:나머지|\.\.|…|[%°R])', text[found.end():]) or '..' in found[0] or re.sub(r'\s', '', found[0]).rstrip('.') in printed:
            continue
        values = []
        for side in found[0].split('='):
            try:
                values.append(evaluate(re.sub(r'\s', '', side).rstrip('.')))
            except BROKEN:
                continue
        if any(abs(value - values[0]) > 0.01 for value in values):  # -7/3=-2.33처럼 어림한 것은 틀린 계산이 아니다
            return False
    return True


def lift_y(value):
    """x와 y의 관계식을 'y=…' 꼴로 적는다. 바꿀 수 없으면 그대로다. 예: '5x' → 'y=5x', '3x=2y' → 'y=(3/2)x', 'xy=36' → 'y=36/x'"""
    value = re.sub(r'\s', '', value)
    if '=' not in value:
        return f'y={value}'
    try:
        terms = {key: number for key, number in read_equation(value)}
    except BROKEN:
        return value
    if value.startswith('y=') or not set(terms) <= {'x', 'y', 'xy', ''} or ('y' in terms) == ('xy' in terms):
        return value
    if 'xy' in terms:
        rate = -terms.get('', 0) / terms['xy']
        return f'y={rate.numerator}/{f"({rate.denominator}x)" if rate.denominator > 1 else "x"}' if set(terms) == {'xy', ''} else value
    return f'y={show_items(add_up((key, -number / terms["y"]) for key, number in terms.items() if key != "y"))}'


def fit_question(told, text):
    """물음에 맞지 않게 적은 답의 꼴을 맞춘다. 관계식을 물었는데 '5x'만 적었으면 'y=5x'로, '7시 몇 분'을 물었는데 '7시 36분'이면 '36'으로 바꾼다."""
    if len(told['answers']) != 1 or told['choice']:
        return told
    name, value = told['answers'][0]['name'], told['answers'][0]['value']
    if '사이의 관계식' in text and 'x' in value:
        value = lift_y(value)
    if hour := re.search(r'(\d+)시\s*몇\s*분', text):
        value = re.sub(rf'^(?:오전|오후)?\s*{hour[1]}(?:시|:)\s*', '', value)
    return {**told, 'answers': [{'name': name, 'value': value}]}


def read_vote(told, prompt, text):
    """GPT의 답 하나를 Vote로 바꾼다. 코드면 실행한다. 풀 수 없다고 했거나 답이 없으면 None이다. 문제에 없는 문자가 든 답('2y+17')은 덜 푼 것이므로 세지 않는다."""
    if not told or not told['can']:
        return None
    if 'code' in told:
        made = program.run(told['code'])
        if not made or bool(made[1]) != ('①' in text):  # 번호를 정하지 못한 코드는 쓰지 않는다
            return None
        told = {'can': True, 'choice': made[1], 'answers': [{'name': '', 'value': value} for value in made[0]], 'work': told['plan']}
    if not told['answers'] and not told['choice'] or bool(told['choice']) != ('①' in text) or set(LETTER.findall(' '.join(one['value'] for one in told['answers']))) - set(re.findall('[a-z]', text)):
        return None
    sound = prompt in WEIGHTS or is_sound(told, text) and is_steady(told.get('board', ()))
    return Vote(fit_question(told, text), prompt, WEIGHTS.get(prompt, 1) if sound else 0)


def group(votes):
    """같은 답을 낸 표끼리 묶어 무거운 묶음부터 반환한다."""
    groups = []
    for vote in votes:
        same = next((one for one in groups if is_agreed(one[0].told, vote.told)), None)
        same.append(vote) if same else groups.append([vote])
    return sorted(groups, key=weigh, reverse=True)


def weigh(votes):
    """표의 무게를 더한다."""
    return sum(vote.weight for vote in votes)


def say_right(told):
    """정한 답을 GPT에게 알려 줄 글로 적는다. 예: '3번', '소 8, 닭 5'"""
    return f'{told["choice"]}번' if told['choice'] else ', '.join(f'{one["name"]} {one["value"]}'.strip() for one in told['answers'])


def find_answer(text, tell, first=()):
    """문제의 답을 정해 Agreed로 반환한다. 정할 수 없으면 None이다. text는 인쇄된 문제 전체, tell은 story.Teller다.

    first는 처음에 함께 물을 지시문이다. 풀이까지 만들 때 any_solution이 넣는다.
    그림이 나오는 문제는 그림 없이도 풀 수 있을 때만 답한다. 하나라도 못 푼다고 하거나 답이 갈리면 그림을 짐작한 것으로 본다.
    """
    asked, prompts = clarify(text), (*first, *FIRST)
    said = tell.tell(*((prompt, asked) for prompt in prompts))
    votes = [vote for prompt, told in zip(prompts, said) if (vote := read_vote(told, prompt, asked))]
    refused = sum(bool(told) and not told['can'] for prompt, told in zip(prompts, said) if prompt != PROGRAM)  # 코드로는 못 푸는 문제도 있다
    groups = group(votes)
    if not groups or refused > 1 or FIGURE.search(text) and (refused or len(groups) > 1):
        return None
    if len(groups) > 1 or weigh(groups[0]) < LEAST:
        judged = f'{asked}\n\n(나온 답: {" / ".join(sorted(say_right(one[0].told) for one in groups))})'
        more = tell.tell(*((prompt, judged if prompt == JUDGE else asked) for prompt in SECOND))
        groups = group([*votes, *(vote for prompt, told in zip(SECOND, more) if (vote := read_vote(told, prompt, asked)))])
    if weigh(groups[0]) < LEAST or len(groups) > 1 and weigh(groups[0]) - weigh(groups[1]) < MARGIN:
        return None
    best = next((vote for vote in groups[0] if vote.weight and vote.prompt not in WEIGHTS), groups[0][0])
    return Agreed(best.told, groups[0], [one[0].told for one in groups[1:]])
