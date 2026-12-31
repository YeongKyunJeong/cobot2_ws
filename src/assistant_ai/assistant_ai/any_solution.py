"""규칙으로 풀 수 없는 처음 보는 문제의 풀이를 GPT-4o로 만든다. ROS와 OCR 모델을 부르지 않는다.

책에 인쇄된 글만 보낸다. 정답은 agree가 여러 방법으로 따로 구해 하나로 정하고, 여기서는 그 답이 나오는 해설과 판서할 식을 만든다.
해설을 쓴 답이 정한 정답과 다르면 정답을 알려 주고 다시 쓰게 한다. 판서할 식은 우리 계산기로 다시 해 보고 맞는 것만 쓴다.
"""
import re

from assistant_ai import multiple
from assistant_ai.agree import BROKEN, REST, STEPS, clarify, find_answer, fit_question, is_asked, is_sound, say_right
from assistant_ai.board import is_steady, make_lines
from assistant_ai.compare import FLIP, canon, is_agreed
from assistant_ai.equation import evaluate, gap, root
from assistant_ai.long_solution import finish
from assistant_ai.reading import SPOKEN, add_particle, fit_particles
from assistant_ai.solution import Solution
from assistant_ai.story import FIELDS, READ, TEXT, VALUES, plain
from assistant_ai.tone import soften

EXPLAIN = f"""너는 중학교 1학년 학생 옆에 앉아 수학 문제를 다정하게 설명해 주는 선생님이다.
- work: 먼저 문제를 차근차근 풀고, 구한 답을 문제에 넣어 검산한다. 선택지가 있으면 다섯 개를 모두 확인한다. 이 칸은 학생에게 보이지 않는다.
- step1~step4: 학생에게 말로 들려줄 해설이다. 한 칸에 한 문장씩, 왜 그렇게 하는지 쉬운 말로 이야기하듯 쓴다. 남는 칸은 비운다.
  '~해요.', '~예요.', '~해 볼게요.', '~하면 돼요.'처럼 부드럽게 말한다. '~합니다', '~이다', '따라서', '이므로' 같은 딱딱한 글투는 쓰지 않는다.
  네 문장 안에 답이 어떻게 나왔는지까지 모두 설명한다. 하나하나 나열하지 말고 핵심만 쓴다. 이유 없이 결과만 말하지 않는다.
  소리로 읽으므로 한 문장에 식은 하나만 넣고 60자를 넘기지 않는다. 부등호와 절댓값 기호 대신 '크다', '절댓값'이라고 쓴다. 선택지는 '3번'이라고 부른다.
  중학교 1학년이 배우지 않은 방법은 쓰지 않는다. '그래서 답은 …예요.'는 쓰지 않는다. 프로그램이 붙인다.
- board: 칠판에 쓸 식을 풀이 차례대로 1~3줄 쓴다. 한 줄은 24자 이하이고 한글, 단위, 화살표, 원문자를 쓰지 않는다. 마지막 줄은 답이 보이는 식이다.
  쓸 식이 없는 문제(말로 답하는 문제)면 비워 둔다.
- {REST}"""
REVIEW = f"""너는 중학교 1학년 수학 해설에서 틀린 곳을 찾아내는 검사자다. 문제와 정답, 번호가 붙은 해설 문장을 받는다. 정답은 맞다. 해설에는 틀린 곳이 있을 수도 있고 없을 수도 있다.
먼저 mine에 문제를 스스로 풀어 도중에 나오는 값을 모두 적는다.
그다음 해설에 나오는 수, 식, 주장을 하나도 빠짐없이 차례로 뽑아 checks에 넣는다. said는 해설이 말한 그대로, real은 그 자리에 와야 할 것을 문제에서 직접 계산한 것이다. 둘의 뜻이 같으면 same을 true, 다르면 false로 한다.
문제의 조건을 옮긴 수도 문제와 견준다. 적는 방법만 다르거나(4x+6=5x-3과 5x-3=4x+6), 줄여 말했거나, 중간 계산을 건너뛴 것은 같은 것이다.
{READ}"""
CONFIRM = f"""너는 중학교 1학년 수학 문제의 해설을 학생에게 들려주기 전에 검사하는 사람이다. 문제와 정답, 번호가 붙은 해설 문장을 받는다.
문장마다 check에 그 문장에 나온 계산이나 주장을 직접 다시 해 본 것을 짧게 적고, 맞으면 right를 true, 틀리면 false로 한다.
틀린 것은 계산이 틀렸을 때, 문제의 조건을 다르게 옮겼을 때, 수학적으로 참이 아닌 말을 했을 때, 앞 문장과 맞지 않을 때다.
간단히 줄여 말했거나 중간 계산을 건너뛴 것, 말투는 틀린 것이 아니다.
{READ}"""
SHORT = '이 문제는 말로 짧게 설명하기가 어려워서, 여러 방법으로 풀어 확인한 답만 알려 드릴게요.'  # 두 번 써도 해설에 틀린 곳이 있을 때
TRIES = 2  # 해설을 다시 쓰게 할 횟수. 해설 309개 가운데 38개는 한 번, 12개는 두 번 고쳐 썼고 그래도 틀린 것은 1개였다
MOST_WORK = 600  # 해설을 다시 쓸 때 함께 보내는 풀이의 최대 글자 수
LIST = {'type': 'array', 'items': TEXT}
FIELDS[EXPLAIN] = {'work': TEXT, 'can': {'type': 'boolean'}, **dict.fromkeys(STEPS, TEXT), 'board': LIST, 'answers': VALUES, 'choice': {'type': 'integer'}}
FIELDS[REVIEW] = {'mine': TEXT, 'checks': {'type': 'array', 'items': {'type': 'object', 'additionalProperties': False, 'required': ['said', 'real', 'same'],
                                                                    'properties': {'said': TEXT, 'real': TEXT, 'same': {'type': 'boolean'}}}}}
FIELDS[CONFIRM] = {'checks': {'type': 'array', 'items': {'type': 'object', 'additionalProperties': False, 'required': ['sentence', 'check', 'right'],
                                                         'properties': {'sentence': {'type': 'integer'}, 'check': TEXT, 'right': {'type': 'boolean'}}}}}
FORMULA = re.compile(r'[-+(]*[\da-z][\da-z+\-×÷/^().=<>≤≥ ]*')  # 문장 속의 수와 식
BRACKETS = str.maketrans({'[': '(', ']': ')', '{': '(', '}': ')', '−': '-', '*': '×'})
PLAIN = re.compile(r'[은는이가을를와과의도고]|으?로|에서?|이?라[고서]?|이?(?:에요|예요|다|고|며)|입니다|[돼해]요|[된한]다|[됩합]니다|나[와온옵](?:요|다|니다)')  # 조사와, 뜻이 같은 끝말
LAST = re.compile(r'^(?:그래서|그러니까|그러면)?\s*(?:정?답은|\d번이? )|선택지[^.]*(?:확인해|찾아|골라|비교해)\s*(?:볼게요|봐요|요)[.]?$')  # 답을 말하거나 선택지를 찾아보자고만 하는 마지막 문장


def say_answer(told, text='', steps=()):
    """마지막 문장에 넣을 답을 만든다. 예: '답은 3번', 'a는 양수, b는 음수', '답은 1, 2, 4'

    고른 선택지가 '3개'나 '-7/15' 같은 값인데 해설(steps)에 나오지 않았으면 번호 뒤에 붙인다. text는 문제다. 예: '답은 3번, 3개'
    """
    if told['choice']:
        problem = multiple.split_multiple(text)
        value = re.sub(r'\s', '', problem.choices[told['choice'] - 1]) if problem else ''
        missing = multiple.AMOUNT.fullmatch(value) and value not in re.sub(r'\s', '', ''.join(steps))
        return f'답은 {told["choice"]}번' + (f', {clean_words(value)}' if missing else '')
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
    text = re.sub(rf'(?<![\w)])([a-z])\s*([<≤>≥])\s*({value})(?![\da-z/])', lambda found: f'{found[1]}는 {found[3]} {signs[found[2]]}', text)
    text = re.sub(rf'(?<![\w)/])({value})\s*([<≤>≥])\s*([a-z])(?![\da-z])', lambda found: f'{found[3]}는 {found[1]} {signs[FLIP[found[2]]]}', text)
    text = re.sub('(이상|이하|초과|미만)(?:이에|예)요', lambda found: add_particle(found[1], '이에요', '예요'), text)
    for unit, word in (('cm^2', '제곱센티미터'), ('cm', '센티미터'), ('km', '킬로미터')):
        text = text.replace(unit, word)
    text = re.sub(f'([{multiple.MARKS}])번?', lambda found: f'{multiple.MARKS.index(found[1]) + 1}번', text.strip())
    return re.sub(r'(?<=\))/(?=\d)|/(?=\()', '÷', fit_particles(re.sub(r'\|([^|]+)\|', rf'\1의 절댓값{SPOKEN}', text)))


def join_sentences(step):
    """한 칸에 여러 문장을 쓴 해설을 한 문장으로 잇는다. 풀이는 다섯 문장까지이기 때문이다. 예: 'a는 1이에요. b는 2예요.' → 'a는 1이고, b는 2예요.'"""
    ends = (('아니에요', '아니고'), ('이에요', '이고'), ('예요', '고'), ('해요', '하고'), ('돼요', '되고'), ('있어요', '있고'), ('없어요', '없고'), ('같아요', '같고'))
    for end, link in ends:
        step = re.sub(rf'{end}\.\s+(?=\S)', f'{link}, ', step)
    return re.sub(r'요\.\s+(?=\S)', '요, ', step)


def find_formulas(text):
    """문장에 나오는 수와 식을 차례대로 반환한다. 예: '5에서 -2를 빼면 7이에요.' → ['5', '-2', '7']"""
    return [one for found in FORMULA.findall(text.translate(BRACKETS)) if (one := plain(found).strip('.='))]


def read_values(text):
    """문장에 나오는 수와 식을 차례대로 견줄 수 있는 값으로 바꾼다. 등호로 이은 계산은 마지막 값만, 방정식은 등식 하나로 본다.

    예: '7-(-9)=16이 돼요' → [16의 값], '4x+6=5x-3' → [등식의 값]
    """
    return [canon(one if one.count('=') == 1 and re.search('[a-z]', one) and gap(one) else one.split('=')[-1]) for one in find_formulas(text)]


def pick_words(text):
    """문장에서 수와 식, 조사, '이에요' 같은 끝말을 뺀 낱말을 차례대로 반환한다. 예: '26과 36의 최대공약수는 2예요.' → ['최대공약수는']"""
    return [word for word in re.findall('[가-힣]+', FORMULA.sub(' ', text.translate(BRACKETS))) if not PLAIN.fullmatch(word)]


def is_fine(said, real, answers=()):
    """검사자가 틀렸다고 한 해설의 말(said)이 사실은 맞는지 확인한다. real은 검사자가 맞다고 한 말, answers는 정해 둔 정답이다.

    낱말이 같고 나온 수도 차례대로 모두 같거나, 말없이 계산만 있는데 우리 계산기로 맞으면 True다. GPT는 '-2^4은 -16'처럼 맞는 말을 틀렸다고 하기도 한다.
    다른 것은 같은데 끝에 말한 정답만 바꾸라는 지적도 따르지 않는다. 정답은 여러 방법으로 확인한 것이다.
    수를 하나라도 다르게 말했으면 False다. '26과 36의 최대공약수는 12예요'처럼 끝의 값만 맞는 말을 놓치지 않는다.
    """
    words, last = pick_words(said), find_formulas(said)[-1:]
    try:
        mine, other = read_values(said), read_values(real)
    except BROKEN:
        return False
    if words == pick_words(real) and (mine == other or mine[:-1] == other[:-1] and last and last[0] in answers):
        return True
    numbers = [value for kind, value in mine if kind == '값' and all(not key for key, _ in value)]
    return not words and len(numbers) == len(mine) > 1 and len(set(numbers)) == 1


def number_steps(told, text):
    """검사자에게 보낼 글을 만든다. 문제와 정답 뒤에 해설 문장마다 번호를 붙인다.

    따로 푼 풀이를 함께 보내면 검사자가 해설 대신 그 풀이를 검사한다. 일부러 틀리게 한 해설 50개 가운데 17개만 찾았다(2026-12-31). 그래서 보내지 않는다.
    """
    steps = [told[name].strip() for name in STEPS if told[name].strip()]
    return f'{text}\n\n(정답: {say_right(told)})\n\n' + '\n'.join(f'{index}. {step}' for index, step in enumerate(steps, 1))


def is_confirmed(told, text, tell):
    """다른 지시문의 검사자도 해설의 모든 문장이 맞다고 하는지 확인한다."""
    checked, = tell.tell((CONFIRM, number_steps(told, text)))
    return bool(checked) and all(one['right'] for one in checked['checks'])


def find_slips(told, text, tell):
    """해설에서 틀린 곳을 [(해설의 말, 맞는 말)]로 찾는다. 답은 맞아도 '그 수는 9예요'처럼 도중의 말이 틀리기도 한다(2026-12-31). 검사하지 못했으면 빈 목록이다."""
    steps = [told[name].strip() for name in STEPS if told[name].strip()]
    roots, claims = set(), set()
    for found in FORMULA.findall('\n'.join([*steps, *told['board']])):  # 해설과 판서에 나온 방정식의 해가 말한 x의 값과 맞는지 먼저 본다
        try:
            line = plain(found).strip('.')
            if line.count('=') == 1 and set(re.findall('[a-z]', line)) == {'x'}:
                (claims if re.fullmatch(r'x=[^x]+', line) else roots).add(root(gap(line), 'x'))
        except BROKEN:
            continue
    claims |= {evaluate(plain(value)) for value in re.findall(r'x[는가] (-?\d+(?:/\d+)?)(?:이에요|예요|[이가] (?:돼요|나와요|되고))', '\n'.join(steps))}
    if len(roots) == 1 and claims and not roots & claims:
        return [(f'x={value}', f'x={next(iter(roots))}') for value in sorted(claims)]
    checked, = tell.tell((REVIEW, number_steps(told, text)))
    answers = [plain(one['value']) for one in told['answers']]
    return [(one['said'], one['real']) for one in checked['checks'] if not one['same'] and not is_fine(one['said'], one['real'], answers)] if checked else []


def explain_agreed(agreed, text, tell):
    """정한 정답이 나오는 해설을 반환한다. 정답을 낸 표에 해설이 있으면 그것을 쓰고, 없거나 틀린 곳이 있으면 정답과 검토한 풀이를 알려 주고 다시 쓰게 한다.

    TRIES번 다시 써도 틀린 곳이 있으면 다른 검사자에게 한 번 더 확인하고, 그래도 틀렸으면 해설을 지어내지 않고 답만 알려 준다.
    끝까지 칠판 식끼리만 맞지 않으면 칠판 없이 말로만 설명한다.
    """
    asked, slips = clarify(text), []
    told = next((vote.told for vote in agreed.votes if vote.prompt == EXPLAIN and vote.weight), None)
    work = next((vote.told['work'] for vote in agreed.votes if vote.prompt != EXPLAIN and vote.weight == 1), '')  # 해설과 따로 푼 풀이다. 다시 쓸 때 알려 준다
    for turn in range(TRIES + 1):
        if turn:  # 틀린 곳을 쌓아서 알려 준다. 같은 글로 다시 물으면 같은 답이 온다
            wrong = f'\n(앞서 쓴 해설에서 틀린 곳: {"; ".join(f"{said} → {real}" for said, real in slips[-3:])})' if slips else ''
            told, = tell.tell((EXPLAIN, f'{asked}\n\n(검토를 마친 정답: {say_right(agreed.told)})\n(검토를 마친 풀이: {(work or agreed.told["work"])[:MOST_WORK]}){wrong}'))
            told = told and told['can'] and fit_question(told, text)
        if told and turn == TRIES and not is_steady(told['board']):
            told = {**told, 'board': []}
        if not told:
            continue
        if not is_sound(told, text) or not is_agreed(told, agreed.told):
            slips.append(('해설의 계산', '검토를 마친 풀이에 맞게 고친다'))
        elif not is_steady(told['board']):
            slips.append(('칠판에 쓴 식', '줄마다 계산이 이어지게 고친다'))
        elif not (found := find_slips(told, asked, tell)) or turn == TRIES and is_confirmed(told, asked, tell):
            return told
        else:
            slips += found
    return {**agreed.told, **dict.fromkeys(STEPS, ''), 'step1': SHORT, 'board': []}


def make_any_solution(text, tell):
    """처음 보는 문제의 Solution을 반환한다. 정답을 정할 수 없으면 None이다. text는 인쇄된 문제 전체, tell은 story.Teller다."""
    if not tell or not is_asked(text):
        return None
    try:
        if not (agreed := find_answer(text, tell, (EXPLAIN,))):
            return None
        told = explain_agreed(agreed, text, tell)
        steps = [clean_words(join_sentences(soften(told[name].strip()))) for name in STEPS if told[name].strip()]
        if len(steps) > 1 and LAST.search(steps[-1]):
            steps.pop()  # 끝에 답을 붙이므로 두 번 말하지 않게 한다
        answer = multiple.MARKS[told['choice'] - 1] if told['choice'] else ', '.join(plain(one['value']).replace('<=', '≤').replace('>=', '≥') for one in told['answers'])
        return Solution(answer, finish(steps, say_answer(told, text, steps)), make_lines(told['board'], '' if told['choice'] else answer)) if steps else None
    except BROKEN:
        return None
