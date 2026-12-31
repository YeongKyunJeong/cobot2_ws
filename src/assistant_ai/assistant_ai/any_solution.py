"""규칙으로 풀 수 없는 처음 보는 문제의 풀이를 GPT-4o로 만든다. ROS와 OCR 모델을 부르지 않는다.

책에 인쇄된 글만 보낸다. 지시문이 다른 셋에게 서로 모르게 따로 묻고, 답이 모두 같을 때만 쓴다. 하나라도 다르면 쓰지 않는다.
풀이에 적힌 계산은 우리 계산기로 다시 해 보고, 틀린 계산이 있는 답은 빼고 둘에게 더 묻는다. 판서할 식도 맞는 것만 쓴다.
그림이 있어야 풀 수 있거나 글이 깨진 문제는 풀지 않는다. 사진을 보내지 않기 때문이다.
"""
import re

from assistant_ai import multiple
from assistant_ai.equation import evaluate, gap, parse, root
from assistant_ai.long_solution import AGAIN, ANSWERS, CANNOT, NOTATION, finish, write_line
from assistant_ai.mistake import is_mistake
from assistant_ai.reading import add_particle
from assistant_ai.solution import MOST_LINES, Solution
from assistant_ai.story import FIELDS, READ, TEXT, VALUES, plain
from assistant_ai.written import split_story

EXPLAIN = f"""너는 중학교 1학년 학생에게 수학 문제의 풀이를 말로 들려주는 선생님이다.
- work: 먼저 문제를 차근차근 풀고, 구한 답을 문제에 넣어 검산한다. 선택지가 있으면 다섯 개를 모두 확인한다. 이 칸은 학생에게 보이지 않는다.
- step1~step4: 학생에게 들려줄 해설이다. 한 칸에 한 문장씩, 왜 그렇게 하는지 쉬운 말로 쓰고 '~합니다.'나 '~입니다.'로 끝낸다. 남는 칸은 비운다.
  네 문장 안에 답이 어떻게 나왔는지까지 모두 설명한다. 하나하나 나열하지 말고 핵심만 쓴다. 이유 없이 결과만 말하지 않는다.
  소리로 읽으므로 한 문장에 식은 하나만 넣고 60자를 넘기지 않는다. 부등호와 절댓값 기호 대신 '크다', '절댓값'이라고 쓴다. 선택지는 '3번'이라고 부른다.
  중학교 1학년이 배우지 않은 방법은 쓰지 않는다. '따라서 답은 …입니다.'는 쓰지 않는다. 프로그램이 붙인다.
- board: 칠판에 쓸 식을 풀이 차례대로 1~3줄 쓴다. 한 줄은 24자 이하이고 한글, 단위, 화살표, 원문자를 쓰지 않는다. 마지막 줄은 답이 보이는 식이다.
  쓸 식이 없는 문제(말로 답하는 문제)면 비워 둔다.
- {ANSWERS}
{NOTATION}
{CANNOT}
{READ}"""
CHECK = f"""너는 중학교 1학년 수학 시험의 정답을 만드는 검토자다. work에 문제를 처음부터 풀고 다른 방법으로 한 번 더 확인한다. 선택지나 보기가 있으면 하나씩 모두 계산해 맞는지 적는다.
{ANSWERS}
{NOTATION}
{CANNOT}
{READ}"""
COUNT = f"""너는 남이 낸 답을 믿지 않고 직접 확인하는 사람이다. work에 문제의 조건을 번호를 매겨 하나씩 적는다.
수를 찾는 문제면 될 수 있는 수를 조건에 차례로 넣어 본다. 가장 작은 것을 물으면 작은 수부터, 가장 큰 것을 물으면 큰 수부터 넣어 처음으로 모든 조건에 맞는 것을 고른다.
다른 문제는 식을 세워 한 줄씩 풀고, 나온 답을 조건마다 넣어 맞는지 적는다. 선택지나 보기는 하나씩 참인지 거짓인지 적는다.
{ANSWERS}
{NOTATION}
{CANNOT}
{READ}"""
SIMPLE = f"""중학교 1학년 수학 문제를 푼다. work에 풀이를 한 줄씩 쓴다.
{ANSWERS}
{NOTATION}
{CANNOT}
{READ}"""
LIST = {'type': 'array', 'items': TEXT}
STEPS = ('step1', 'step2', 'step3', 'step4')
FIELDS[EXPLAIN] = {'work': TEXT, 'can': {'type': 'boolean'}, **dict.fromkeys(STEPS, TEXT), 'board': LIST, 'answers': VALUES, 'choice': {'type': 'integer'}}
FIELDS[CHECK] = FIELDS[COUNT] = FIELDS[SIMPLE] = FIELDS[AGAIN]
FIGURE = re.compile(r'(?:다음|오른쪽|왼쪽|위의?|아래의?|주어진)\s*(?:그림|그래프|수직선|표|좌표평면)(?:[은는이가의을를과와에]|\s|$)')
ASKED = re.compile(r'[시지]\s*[오요]|\?|구하|여라')  # 무엇을 묻는지 알 수 있는 말
UNKNOWN = re.compile(r'안내문을 알 수 없음|로 답하기\)')  # 채점할 때 안내문을 읽지 못한 문제
WRITABLE = re.compile(r'[0-9a-z+\-×÷=()/.,^<>≤≥≠π%{}\\ ]+')
MOST_WIDE = 30  # 보드 한 줄에 쓸 글자 수. 넘으면 글씨가 너무 작아진다
LEAST_SAME = 3  # 같은 답이 이만큼 있어야 쓴다. 둘일 때는 처음 보는 문제 110개에서 2~3개가 똑같이 틀렸다
BROKEN = (ValueError, ZeroDivisionError, KeyError, IndexError, TypeError, AttributeError)


def read_value(text):
    """답 하나를 견줄 수 있는 값으로 바꾼다. 수나 식이면 (문자, 계수)를 정렬한 것, 그 밖에는 띄어쓰기를 뺀 글이다."""
    text = re.sub(r'(?<![\d/])(\d+/\d+)(?=[a-z(])', r'(\1)', plain(re.sub(r'^[a-z가-힣\s]*[=:]', '', text)).rstrip('.'))
    try:
        return tuple(sorted(parse(text).items()))
    except BROKEN:
        return text.replace('<=', '≤').replace('>=', '≥')


def is_agreed(told, checked):
    """따로 구한 두 답이 같은지 판단한다. 객관식은 번호를, 나머지는 값을 차례와 관계없이 견준다."""
    if told['choice'] != checked['choice']:
        return False
    if told['choice']:
        return True
    first, second = ([str(read_value(one['value'])) for one in made['answers']] for made in (told, checked))
    return bool(first) and sorted(first) == sorted(second)


def is_true(line):
    """판서할 줄의 계산이 맞는지 본다. 수만 있는 등식이면 양쪽이 같아야 한다. 문자가 있거나 읽을 수 없는 꼴이면 True다."""
    sides = line.split('=')
    try:
        return len({evaluate(side) for side in sides}) == 1
    except BROKEN:
        return True


def is_sound(told, problem=''):
    """풀이에 적힌 수의 계산이 모두 맞는지 본다. '-2^4=16'처럼 틀린 등식이 하나라도 있으면 False다.

    나머지가 있는 나눗셈과, 문제에 이미 적혀 있던 등식('36=2^3×3^2는 틀렸다')은 보지 않는다.
    """
    printed = re.sub(r'\s', '', problem)
    text = '\n'.join(told.get(name, '') for name in ('work', *STEPS)).replace('\\n', '\n')
    text = re.sub(r'(?<=\d),(?=\d{3}(?!\d))', '', text).replace('*', '×').replace('·', '×').replace('−', '-')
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


def make_lines(told):
    """판서할 식을 LaTeX로 바꾼다. 계산이 틀린 줄(-7/3=-2.33)과 보드에 쓸 수 없는 줄은 뺀다. 방정식의 해가 줄마다 다르면 ValueError다."""
    lines = [plain(line).replace('<=', '≤').replace('>=', '≥') for line in told['board']]
    lines = [line for line in lines if line and len(line) <= MOST_WIDE and WRITABLE.fullmatch(line) and is_true(line)]
    roots = set()
    for line in lines:
        if line.count('=') == 1 and set(re.findall('[a-z]', line)) == {'x'}:
            try:
                roots.add(root(gap(line), 'x'))
            except BROKEN:
                continue
    if len(roots) > 1:
        raise ValueError('해가 다른 식')
    return [write_line(re.sub(r'\^(\d{2,})', r'^{\1}', line)) for line in lines[-MOST_LINES:]]


def say_answer(told):
    """마지막 문장에 넣을 답을 만든다. 예: '답은 3번', 'a는 양수, b는 음수', '답은 1, 2, 4'"""
    if told['choice']:
        return f'답은 {told["choice"]}번'
    pairs = [(one['name'].strip(), clean_words(one['value'])) for one in told['answers']]
    names = {name for name, _ in pairs}
    if len(pairs) > 1 and len(names) == len(pairs) and all(re.fullmatch(r'[a-z]|[가-힣\d ]{1,12}', name) for name in names):
        return ', '.join(f'{add_particle(name, "은", "는")} {value}' for name, value in pairs)
    return '답은 ' + ', '.join(value for _, value in pairs)


def clean_words(text):
    """해설 문장에서 소리로 읽기 어려운 표기를 바꾼다. 예: '①은' → '1번은', '|-5|' → '-5의 절댓값', '3cm' → '3센티미터'"""
    signs = {'<': '미만', '≤': '이하', '>': '초과', '≥': '이상'}
    text = text.replace('<=', '≤').replace('>=', '≥').replace('²', '^2').replace('³', '^3')
    value = r'-?\d+(?:/\d+)?'
    text = re.sub(rf'({value})\s*([<≤])\s*([a-z])\s*([<≤])\s*({value})', lambda found: f'{found[3]}는 {found[1]} {"초과" if found[2] == "<" else "이상"} {found[5]} {signs[found[4]]}', text)
    text = re.sub(rf'(?<![\w)])([a-z])\s*([<≤>≥])\s*({value})', lambda found: f'{found[1]}는 {found[3]} {signs[found[2]]}', text)
    for unit, word in (('cm^2', '제곱센티미터'), ('cm', '센티미터'), ('km', '킬로미터')):
        text = text.replace(unit, word)
    text = re.sub(f'[{multiple.MARKS}]', lambda found: f'{multiple.MARKS.index(found[0]) + 1}번', text.strip())
    return re.sub(r'(?<=\))/(?=\d)|/(?=\()', '÷', re.sub(r'\|([^|]+)\|', r'\1의 절댓값', text))


def join_sentences(step):
    """한 칸에 여러 문장을 쓴 해설을 한 문장으로 잇는다. 풀이는 다섯 문장까지이기 때문이다. 예: 'a는 1입니다. b는 2입니다.' → 'a는 1이고, b는 2입니다.'"""
    def link(found):
        """'입니다.'처럼 끝난 말을 '이고,'로 바꾼다. 받침 ㅂ을 뺀 글자에 '고'를 붙이고, '습니다'는 '고'만 남긴다."""
        return '고, ' if found[1] == '습' else f'{chr(ord(found[1]) - (ord(found[1]) - 0xAC00) % 28)}고, '

    return re.sub(r'([가-힣])니다\.\s+(?=\S)', lambda found: link(found) if (ord(found[1]) - 0xAC00) % 28 == 17 else found[0], step)


def ask_votes(text, tell):
    """셋에게 따로 묻고 답이 모두 같으면 풀이를 반환한다. 계산이 틀린 답은 빼고, 모자라면 둘에게 더 묻는다. 다른 답이 하나라도 나오면 None이다.

    답은 정해졌는데 풀이에 틀린 계산이 있으면, 정한 답을 알려 주고 풀이를 다시 쓰게 한다. 하나라도 풀 수 없다고 하거나 통신이 안 되면 쓰지 않는다.
    문장 문제를 식으로 푼 답(Teller.solve)이 있으면 그것과도 같아야 한다.
    """
    sound, first = [], None
    for prompts in ((EXPLAIN, CHECK, COUNT), (AGAIN, SIMPLE)):
        votes = tell.tell(*((prompt, text) for prompt in prompts))
        if any(not vote or not vote['can'] for vote in votes):
            return None
        first = first or votes[0]
        sound += [vote for vote in votes if is_sound(vote, text)]
        if any(not is_agreed(vote, sound[0]) for vote in sound):
            return None
        if len(sound) >= LEAST_SAME:
            break
    else:
        return None
    known = split_story(text) and tell.solve(text)
    numbers = [read_value(one['value']) for one in sound[0]['answers']]
    if known and all(isinstance(number, tuple) for number in numbers) and not is_agreed({'choice': 0, 'answers': [{'value': str(value)} for _, value in known]}, sound[0]):
        return None
    if first is sound[0]:
        return first
    right = f'{sound[0]["choice"]}번' if sound[0]['choice'] else ', '.join(one['value'] for one in sound[0]['answers'])
    told, = tell.tell((EXPLAIN, f'{text}\n\n(검토를 마친 정답: {right})'))
    return told if told and told['can'] and is_sound(told, text) and is_agreed(told, sound[0]) else None


def make_any_solution(text, tell):
    """처음 보는 문제의 Solution을 반환한다. 확실하지 않으면 None이다. text는 인쇄된 문제 전체, tell은 story.Teller다."""
    if not tell or not ASKED.search(text) or UNKNOWN.search(text) or FIGURE.search(text) or is_mistake(text):
        return None  # 묻는 말이 없으면 '등식으로 나타내기'인지 '해 구하기'인지 알 수 없다. '잘못하여 더했더니'는 GPT가 여러 번 물어도 똑같이 틀려서 mistake만 푼다
    try:
        told = ask_votes(text, tell)
        if not told or not 0 <= told['choice'] <= 5 or bool(told['choice']) != ('①' in text):
            return None
        steps = [clean_words(join_sentences(told[name].strip())) for name in STEPS if told[name].strip()]
        if len(steps) > 1 and re.match(r'(?:따라서|그러므로)\s*(?:정?답은|\d번)', steps[-1]):
            steps.pop()  # 끝에 답을 붙이므로 두 번 말하지 않게 한다
        steps = [re.sub('^따라서', '그래서', step) for step in steps]
        answer = multiple.MARKS[told['choice'] - 1] if told['choice'] else ', '.join(plain(one['value']).replace('<=', '≤').replace('>=', '≥') for one in told['answers'])
        return Solution(answer, finish(steps, say_answer(told)), make_lines(told)) if steps else None
    except BROKEN:
        return None
