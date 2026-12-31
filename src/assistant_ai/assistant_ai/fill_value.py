"""인쇄된 풀이의 빈칸(□)마다 들어갈 것을 구한다. 예: '72=2^3×3^2, (□+1)×(□+1)=□' → 3, 2, 12. ROS와 OCR 모델을 부르지 않는다.

책에 인쇄된 글만 GPT-4o에 보내 서로 모르게 두 번 묻고, 구한 값을 빈칸에 넣어 식이 맞는지 우리 계산기로 확인한다.
둘이 다르거나 식이 안 맞으면 두 번 더 묻는다. 그래도 가릴 수 없으면 정하지 않는다. 잘못 정하면 맞은 답을 틀렸다고 하게 된다.
"""
import re
from collections import defaultdict
from fractions import Fraction

from assistant_ai.agree import NOTATION
from assistant_ai.blank import Blank, drop_short
from assistant_ai.compare import BROKEN, canon, is_same, plain, read_form
from assistant_ai.equation import add
from assistant_ai.story import FIELDS, READ, TEXT, VALUES

BOX = '□'
NAMES = '가나다라마바사아자차카타파하'  # GPT에게 빈칸을 [가], [나]처럼 이름을 붙여 묻는다. 이름이 없으면 몇 번째 칸의 값인지 헷갈린다
SPOT = 0xE000  # 식에서 k번째 빈칸의 자리를 나타내는 글자. 책에 나오지 않는 글자다
RULES = f"""- answers: 빈칸마다 하나씩 차례로 넣는다. name은 가, 나처럼 빈칸의 이름이고, value는 그 빈칸 자리에 넣을 것만이다. 수, 식, 말 가운데 하나다.
  빈칸 바로 옆에 인쇄된 것과 등호 건너편의 것은 value에 적지 않는다. 예: '[가]x-4=14'가 3x-4=14이면 가는 3, '-[나]x'가 -2x이면 나는 2, '[다]=2a'가 6=2a이면 다는 6, '제[라]사분면'이면 라는 4다.
  같은 수가 여러 빈칸에 들어갈 수도 있다. 빈칸을 하나도 빠뜨리지 않는다.
- can: 글이 깨져 뜻을 알 수 없거나, 글에 없는 그림이나 표를 봐야 하면 false다. 나머지는 true다.
{NOTATION}
{READ}"""
FILL = f"""너는 중학교 1학년 수학 교재에서 빈칸 채우기 문제의 정답을 만드는 검토자다. 문제 아래에 풀이가 인쇄되어 있고, 풀이 속의 [가], [나] 같은 표시가 빈칸이다.
- work: 빈칸은 보지 말고 먼저 문제를 스스로 끝까지 푼다.
- filled: 인쇄된 풀이를 처음부터 한 줄씩 그대로 옮겨 적으면서 빈칸 자리에만 알맞은 것을 넣는다. 빈칸이 아닌 글자는 바꾸지 않는다. 줄마다 계산이 맞는지 확인한다.
{RULES}"""
FOLLOW = f"""중학교 1학년 학생이 교재의 풀이를 따라가며 빈칸을 채우려고 한다. [가], [나] 같은 표시가 빈칸이다. 빈칸에 들어갈 것을 알려 준다.
- work: 빈칸마다 그 앞뒤에 인쇄된 글과 식을 옮겨 적고, 빈칸에 무엇이 들어가야 앞줄에서 이 줄이 나오는지 이유를 적는다.
- filled: 빈칸을 모두 채운 풀이를 적는다. 등호의 양쪽을 직접 계산해 같은지 확인하고, 다르면 고친다.
{RULES}"""
SETTLE = f"""중학교 1학년 수학 교재의 빈칸 채우기 문제와, 여러 사람이 낸 답이 있다. 어느 답이 맞는지 가린다. [가], [나] 같은 표시가 빈칸이다.
- work: 나온 답을 하나씩 빈칸에 그대로 넣어 식을 다시 적고, 등호의 양쪽을 계산해 맞는지 틀린지 적는다. 모두 틀렸으면 스스로 다시 구한다.
- filled: 맞는 답을 넣은 풀이를 적는다.
{RULES}"""
for prompt in (FILL, FOLLOW, SETTLE):
    FIELDS[prompt] = {'work': TEXT, 'filled': TEXT, 'can': {'type': 'boolean'}, 'answers': VALUES}


def label(text):
    """빈칸(□)을 차례대로 [가], [나]로 바꾼다. 예: '2a=□, a=□' → '2a=[가], a=[나]'"""
    names = iter(NAMES)
    return re.sub(BOX, lambda _: f'[{next(names)}]', text)


def find_chains(text):
    """글에서 등호로 이어진 식을 [한쪽, 다음 쪽, …]으로 뽑는다. 등호로 시작하는 줄은 앞줄에 잇는다. 빈칸은 SPOT부터의 글자로 바뀐다."""
    spots = iter(range(SPOT, SPOT + len(NAMES)))
    text = re.sub(BOX, lambda _: chr(next(spots)), text)
    last = chr(SPOT + len(NAMES))
    for found in re.findall(rf'[0-9a-z.+\-×÷/^()=:|{chr(SPOT)}-{last}]+', re.sub(r'\n\s*(?==)', '', text)):
        if '=' in found:
            yield [re.sub(r'^\)+|[(.]+$', '', side) for side in found.split('=')]  # '(개수)=6(개)'에서 남은 괄호를 뺀다


def read_side(side):
    """등호 한쪽을 식 {문자: 계수}로 바꾼다. 절댓값 기호는 수에만 쓴다. 읽을 수 없으면 None이다."""
    try:
        return read_form(re.sub(r'\|([^|]+)\|', lambda found: f'({abs(read_form(found[1]).get("", Fraction(0)))})', side)) if side else None
    except BROKEN:
        return None


def check_values(text, values):
    """빈칸에 values를 차례대로 넣었을 때 인쇄된 식이 모두 맞는지 계산한다. (어긋난 식이 없는지, 계산으로 확인된 빈칸의 번호들)을 반환한다.

    수나 식이 양쪽에서 같으면 맞는 식이고, 그 양쪽에 있는 빈칸만 확인된 것이다. 문자의 값을 구하는 등식이면 다른 줄의 해와 같아야 한다.
    문자가 있는 식이 한 번이라도 그대로 이어지면('5x-2x+3=3x+3=…') 식을 간단히 하는 풀이이므로 끝까지 같아야 한다. 문자가 둘 이상 남거나 말이 섞인 것은 보지 않는다.
    """
    def put(side):
        """빈칸 자리에 값을 넣는다. 부호나 식이 든 값은 괄호로 묶는다."""
        return re.sub(f'[{chr(SPOT)}-{chr(SPOT + len(NAMES))}]', lambda found: value if re.fullmatch(r'\d+(?:\.\d+)?|[a-z]', value := plain(values[ord(found[0]) - SPOT])) else f'({value})', side)

    sure, given, solved = set(), defaultdict(dict), defaultdict(dict)  # given은 'x=6'처럼 바로 적힌 값, solved는 '2x=12'처럼 풀어야 아는 해다. {문자: {값: 빈칸들}}
    for sides in find_chains(text):
        forms = [(form, {ord(letter) - SPOT for letter in side if ord(letter) >= SPOT}) for side in sides if (form := read_side(put(side))) is not None]
        pairs = [(one, two, add(one, two, -1), first | second) for (one, first), (two, second) in zip(forms, forms[1:])]
        same = any(not rest and any(one) for one, _, rest, _ in pairs)
        for one, two, rest, spots in pairs:
            letters = [key for key in rest if key]
            if not rest:
                sure |= spots
            elif not letters or same:
                return False, set()
            elif len(letters) == 1 and len(letters[0]) == 1:
                direct = {letters[0]: Fraction(1)} in (one, two) and (not one or not two or min(map(len, (one, two))) == 1 and '' in {**one, **two})
                (given if direct else solved)[letters[0]].setdefault(-rest.get('', Fraction(0)) / rest[letters[0]], set()).update(spots)
    for letter, roots in solved.items():
        if len(roots) > 1 or given[letter] and not roots.keys() & given[letter].keys():
            return False, set()
        root, places = next(iter(roots.items()))
        if root in given[letter]:
            sure |= places | given[letter][root]
    return True, sure


def ask_values(told, count):
    """GPT의 답에서 빈칸마다의 값을 차례대로 뽑는다. 풀 수 없다고 했거나 빈칸의 수와 이름이 맞지 않으면 None이다."""
    if not told or not told['can']:
        return None
    pairs = {one['name'].strip('[] '): one['value'].strip() for one in told['answers']}
    values = [pairs.get(name, '') for name in NAMES[:count]]
    return values if len(told['answers']) == count and all(values) else None


def mend_sign(text, values):
    """인쇄된 식과 어긋나는 값에서 한 칸의 부호만 바꾸면 식이 모두 맞는지 본다. 그런 칸이 하나뿐이면 고친 값을, 아니면 빈 목록을 반환한다.

    GPT는 '-x=□'의 -5를 풀이에는 바르게 쓰고도 값은 5라고 적을 때가 있다. 다시 물어도 똑같이 적는다.
    """
    made = [(index, [*values[:index], value[1:] if value[0] in '-−' else f'-{value}', *values[index + 1:]]) for index, value in enumerate(values)]
    good = [fixed for index, fixed in made if index in check_values(text, fixed)[1]]
    return good[0] if len(good) == 1 else []


def match(first, second):
    """빈칸마다의 값 두 벌이 모두 같은지 판단한다."""
    return all(is_same([('', one)], [('', two)]) for one, two in zip(first, second))


def find_values(text, tell):
    """빈칸마다 들어갈 것을 글 목록으로 반환한다. 정하지 못하면 빈 목록이다. text는 빈칸이 □인 문제와 풀이, tell은 story.Teller다."""
    count = text.count(BOX)
    if not tell or not 0 < count <= len(NAMES):
        return []
    asked, found = label(text), []  # found는 [[값들, 표의 수]]다. 식으로 모든 빈칸을 확인한 값에는 한 표를 더 준다

    def add_votes(answers):
        """식이 어긋나지 않는 답만 같은 것끼리 묶어 센다. 부호만 틀린 답은 고쳐서 센다."""
        for values in filter(None, answers):
            values = values if check_values(text, values)[0] else mend_sign(text, values)
            if not values:
                continue
            sure = check_values(text, values)[1]
            if same := next((one for one in found if match(one[0], values)), None):
                same[1] += 1
            else:
                found.append([values, 1 + (len(sure) == count)])

    def pick():
        """두 표가 넘고 가장 많은 값이다. 없거나 같은 표를 받은 것이 또 있으면 빈 목록이다."""
        found.sort(key=lambda one: -one[1])
        return found[0][0] if found and found[0][1] > 1 and (len(found) == 1 or found[0][1] > found[1][1]) else []

    first = [ask_values(told, count) for told in tell.tell((FILL, asked), (FOLLOW, asked))]
    add_votes(first)
    if len(found) == 1 and (values := pick()):
        return values
    shown = ' / '.join(', '.join(f'{name} {value}' for name, value in zip(NAMES, values)) for values in first if values)
    add_votes(ask_values(told, count) for told in tell.tell((SETTLE, f'{asked}\n\n(나온 답: {shown})' if shown else asked), (SETTLE, asked)))
    return pick()


def looks_like(value, right):
    """손으로 쓴 x가 2로 읽힌 것뿐인지 본다. 133쪽 01번의 '3x'는 사진 열한 장에서 모두 32로 읽혔다. 수와 문자가 함께 있는 식만 본다."""
    right = plain(right)
    return bool(re.search(r'\d[a-z]', right)) and bool(re.fullmatch(re.sub('[a-z]', '[a-z2]', re.escape(right)), value))


def is_misread(value, right, entry, before):
    """들어갈 값과 다르게 읽혔어도 잘못 읽은 것일 수 있는지 본다. 맞은 답을 틀렸다고 하지 않기 위해서다. before는 칸 바로 앞에 인쇄된 글자다.

    글씨가 칸의 앞이나 뒤의 글자에 닿았고(Entry.hidden, full) 읽은 것과 들어갈 값 가운데 하나가 다른 것의 일부일 때다. 예: 500이 50으로, '2^□'에 쓴 3이 23으로, 1326이 32로 읽혔다.
    1은 가늘어서 옆 글자에 닿으면 다른 숫자가 된다. '(□)'에 쓴 -1이 ')'와 붙어 -6으로 읽혔다.
    분수를 위아래로 쓰면 칸을 크게 벗어나 5/2의 5나 2만 읽히기도 한다.
    수가 들어갈 칸에서 말이나 문자가 있는 식이 읽혔거나 그 반대일 때, 그리고 '교환'이 '고환'으로 읽힌 것처럼 한 글자라도 같은 말일 때도 그렇다. 5x를 5로 쓴 것은 틀린 것이다.
    """
    value, right = plain(value), plain(right)
    words = [set(re.findall('[가-힣]', text)) for text in (value, right)]
    if any(words):
        return not all(words) or bool(words[0] & words[1])
    if bool(re.search('[a-z]', value)) != bool(re.search('[a-z]', right)) and not right.startswith(value):
        return True
    if entry.hidden or before == '-':  # 부호는 앞에 인쇄된 기호와 섞였을 수 있다
        value, right = value.lstrip('-'), right.lstrip('-')
    digits, true = value.lstrip('-'), right.lstrip('-')
    part = any(entry.hidden and two.endswith(one) or entry.full and two.startswith(one) or entry.hidden and entry.full and one in two for one, two in ((value, right), (right, value)))
    return (value == right or part or '/' in true and digits in true.split('/')
            or entry.hidden and true[:1] == '1' and digits[1:] == true[1:] or entry.full and true[-1:] == '1' and digits[:-1] == true[:-1])


def mark_entries(text, rights, entries):
    """칸마다 쓴 것(fill.Entry)을 들어갈 값과 견주어 blank.Blank 목록을 반환한다. text는 칸이 □인 인쇄된 글, rights는 find_values의 결과다.

    GPT가 구한 값과 달라도, 그 칸에만 바꿔 넣어 인쇄된 식이 계산으로 확인되면 맞은 것이다('3x+2x=□'에는 5x도 60도 들어간다).
    글씨만 남긴 사진(alone)은 테두리와 함께 획이 지워져 3이 1로 읽히기도 한다. 그래서 사진 그대로(seen)가 다른 값으로 읽혔으면 맞음으로 하지 않는다.
    틀렸다고 하려면 두 가지로 읽은 것이 같고, 맞는 값은 한 번도 안 읽혀야 한다.
    """
    def fits(index, value):
        """그 칸에 value를 써도 맞는지 본다."""
        if value in (None, '') or match([value], [rights[index]]) or looks_like(value, rights[index]):
            return bool(value)
        right, sure = check_values(text, [*rights[:index], value, *rights[index + 1:]])
        return right and index in sure

    blanks, befores = [], [part.rstrip()[-1:] for part in text.split(BOX)]
    for index, (right, entry) in enumerate(zip(rights, entries)):
        seen, alone = entry.seen, entry.alone
        if None not in (seen, alone) and seen != alone:
            seen, alone = drop_short(seen, alone, seen), drop_short(alone, seen, alone)
        if seen == alone == '':
            blanks.append(Blank(right, '', ''))
        elif fits(index, seen) or seen is None and fits(index, alone):
            blanks.append(Blank(right, right, 'O'))
        elif None in (seen, alone) or not match([seen], [alone]) or is_misread(alone, right, entry, befores[index]) or any(fits(index, value) for value in entry.others):
            blanks.append(Blank(right, None, None))
        else:
            blanks.append(Blank(right, alone, 'X'))
    return forgive_order(text, blanks, [blank.value or entry.seen or entry.alone for blank, entry in zip(blanks, entries)])


def forgive_order(text, blanks, wrote):
    """차례를 바꿔 써도 되는 칸을 맞음으로 고친 목록을 반환한다. '절댓값이 7인 수는 □, □이다'처럼 쉼표나 '와'로만 이어진 칸이다.

    나란하지 않아도 들어갈 값들을 자리만 바꿔 썼고 식이 모두 맞으면 틀렸다고 하지 않는다. 예: '(2+1)×(3+1)=12'
    다른 값을 썼어도 모든 칸이 계산으로 확인되면('12=□×□'에 2와 6) 마찬가지다. 인쇄된 문제의 수를 잘못 읽었을 때도 이것으로 막는다.
    wrote는 칸마다 읽힌 값이다. 맞는지 정하지 못한 칸의 값도 있다.
    """
    parts, groups = text.split(BOX), [[0]]
    for index, between in enumerate(parts[1:-1], 1):
        if re.fullmatch(r'\s*(?:[,와과]|또는|그리고)\s*', between):
            groups[-1].append(index)
        else:
            groups.append([index])

    def moved(places):
        """그 칸들에 쓴 것이 들어갈 값들의 자리만 바꾼 것인지 본다."""
        rights, values = ([getattr(blanks[place], name) for place in places] for name in ('right', 'value'))
        return all(values) and rights != values and sorted(str(canon(one)) for one in rights) == sorted(str(canon(one)) for one in values)

    for places in groups:
        if len(places) > 1 and moved(places):
            for place in places:
                blanks[place] = blanks[place]._replace(mark='O')
    if any(blank.mark == 'X' for blank in blanks) and all(wrote):
        right, sure = check_values(text, wrote)
        if right and (moved(range(len(blanks))) or len(sure) == len(blanks)):
            blanks = [blank._replace(mark=None) if blank.mark == 'X' else blank for blank in blanks]
    return blanks
