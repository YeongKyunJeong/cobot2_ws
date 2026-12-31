"""숫자와 수식이 든 문장을 소리 내어 읽을 한글로 바꾼다. 음성 합성 직전에 쓴다."""
import re

DIGITS = '영일이삼사오육칠팔구'
SIGNS = {'×': '곱하기', '÷': '나누기', '+': '더하기', '-': '빼기'}
ONES = ('', '한', '두', '세', '네', '다섯', '여섯', '일곱', '여덟', '아홉')
TENS = ('', '열', '스물', '서른', '마흔', '쉰', '예순', '일흔', '여든', '아흔')
# 수를 '한, 두, 세'로 세는 말. '3개월'과 '3배수'는 다른 말이고, '3번'은 거의 보기 번호이므로 넣지 않는다. 스물까지만 이렇게 읽는다('스물네 시간'보다 '이십사 시간'이 자연스럽다)
COUNTED = r'(?:개(?!월)|배(?!수)|명|자루|시간|마리|가지|권|살|그루|송이|켤레|문제|번째)'
# '이x'로 두면 합성한 소리에서 숫자가 x에 묻혀 '2x'가 'x'로 들린다. 문자를 한글 이름으로 바꾸고 앞의 수와 띄우면 바르게 들린다
LETTERS = dict(zip('abcdefghijklmnopqrstuvwxyz', (
    '에이 비 씨 디 이 에프 지 에이치 아이 제이 케이 엘 엠 엔 오 피 큐 알 에스 티 유 브이 더블유 엑스 와이 제트').split()))
CONSONANTS = dict(zip('ㄱㄴㄷㄹㅁㅂㅅㅇ', '기역 니은 디귿 리을 미음 비읍 시옷 이응'.split()))
# 그대로 두면 '케이 엠'처럼 읽히거나 빠지는 단위. 긴 것부터 바꾼다
UNITS = (('km^2', '제곱킬로미터'), ('cm^2', '제곱센티미터'), ('cm^3', '세제곱센티미터'), ('km', '킬로미터'), ('cm', '센티미터'), ('kg', '킬로그램'), ('mL', '밀리리터'),
         ('°C', '도'), ('℃', '도'), ('°', '도'), ('%', '퍼센트'))
LENGTHS = re.compile('길이|거리|높이|깊이|너비|폭|가로|세로|둘레|넓이|[초분시]속|떨어')  # m을 미터로 읽어도 되는 글
UNIT_WORD = r'(?:(?:세?제곱)?(?:킬로|센티|밀리)?(?:미터|그램|리터)|퍼센트|도|원)'
# 앞말의 받침에 따라 달라지는 조사(받침이 있을 때, 없을 때). 쓴 글자와 읽는 소리가 다를 때만('1/2는' → '이분의 일은') 고치면 되므로 바꾼 말 바로 뒤에 SPOKEN을 붙여 두고 그 뒤의 조사만 본다
PARTICLES = (('이에요', '예요'), ('으로', '로'), ('은', '는'), ('이', '가'), ('을', '를'), ('과', '와'))
SPOKEN = '\x01'
CLOSED = '\x02'  # '괄호'라고 읽은 식이 끝나고 다른 식이 이어지는 곳. 잠깐 쉬어 어디까지가 괄호인지 알린다
NUMBER = r'\d+/\d+|\d+\.\d+|\d+'
TOKEN = re.compile(rf'(?P<count>\d+)\s?(?={COUNTED})|\((?P<inside>-(?:{NUMBER})|{NUMBER})\)|(?P<bare>{NUMBER})|\^(?P<power>\d+)|(?P<sign>[×÷+\-=])')


def read_integer(text):
    """1억보다 작은 정수를 한자어 수로 읽는다. 예: '120' -> '백이십'."""
    value, words = int(text), ''
    if value >= 10000:
        words, value = ('' if value // 10000 == 1 else read_integer(value // 10000)) + '만', value % 10000
    for unit, name in ((1000, '천'), (100, '백'), (10, '십'), (1, '')):
        digit, value = divmod(value, unit)
        if digit:
            words += ('' if digit == 1 and name else DIGITS[digit]) + name
    return words or '영'


def count_native(count):
    """1~99를 개수를 세는 말로 바꾼다. 예: 9 -> '아홉', 20 -> '스무'."""
    ten, one = divmod(count, 10)
    return '스무' if count == 20 else TENS[ten] + ONES[one]


def read_number(text):
    """정수, 소수, 분수를 읽는다. 예: '-9/20' -> '마이너스 이십분의 구'."""
    if text.startswith('-'):
        return '마이너스 ' + read_number(text[1:])
    if '/' in text:
        top, bottom = text.split('/')
        return f'{read_integer(bottom)}분의 {read_integer(top)}'
    if '.' in text:
        whole, part = text.split('.')
        return f'{read_integer(whole)} 점 {"".join(DIGITS[int(digit)] for digit in part)}'
    return read_integer(text)


def add_particle(word, closed, opened):
    """소리 내어 읽었을 때 받침이 있으면 closed, 없으면 opened를 붙인다. 예: '15' → '15를', '10' → '10을'

    '으로'와 '로'는 받침이 ㄹ이어도 '로'다. 예: '7' → '7로'
    """
    last = word[-1] if '가' <= word[-1] <= '힣' else (LETTERS.get(word) or read_number(word))[-1]
    end = (ord(last) - 0xAC00) % 28
    return word + (closed if end and not (closed == '으로' and end == 8) else opened)


def fit_particles(text):
    """한글로 바꾼 말(SPOKEN 앞)과 단위 뒤의 조사를 소리에 맞추고 SPOKEN을 지운다. 예: '이분의 일\\x01는' -> '이분의 일은'"""
    tails = {tail: pair for pair in PARTICLES for tail in pair}
    text = re.sub(rf'([가-힣])(?:{SPOKEN}|(?<=미터|그램|리터|센트))({"|".join(tails)})(?![가-힣])', lambda found: add_particle(found[1], *tails[found[2]]), text)
    return text.replace(SPOKEN, '')


def name_units(text):
    """단위를 우리말로 바꾼다. 예: '시속 12km' -> '시속 12킬로미터'

    한 글자 단위는 문자와 모양이 같으므로 수 뒤에 있을 때만 바꾼다. m은 문자로 더 자주 쓰여, 길이나 빠르기를 말하는 글에서 m이 모두 수 뒤에 있을 때만 바꾼다.
    """
    for unit, word in UNITS:
        text = text.replace(unit, word)
    text = re.sub(r'(?:(?<=\d)\s?|(?<=[a-z])(\s))([gL])(?![A-Za-z])', lambda found: (found[1] or '') + {'g': '그램', 'L': '리터'}[found[2]], text)
    if LENGTHS.search(text) and not re.search(r'(?<![\dA-Za-z])m(?![A-Za-z])', text):
        text = re.sub(r'(?<=\d)\s?m(\^2)?(?![A-Za-z])', lambda found: '제곱미터' if found[1] else '미터', text)
    return text


def name_fractions(text):
    """문자가 든 분수를 읽는 순서로 바꾼다. 예: 'x/4' -> '4분의 x', '12/x' -> 'x분의 12'. 수만 있는 분수는 read_number가 읽는다."""
    part = r'(?:\d*[a-z]{1,2}|\d+)(?:\^\d+)?'
    text = re.sub(rf'(?<![\w/.^)])({part})/({part})(?![\da-zA-Z/^(]|\.\d)', lambda found: f'{found[2]}분의 {found[1]}' if re.search('[a-z]', found[0]) else found[0], text)
    return re.sub(r'(\([^()]*[a-z][^()]*\))/(\d*[a-z]|\d+)(?![\da-z])', r'\2분의 \1', text)


def name_brackets(text):
    """괄호를 말로 바꾼다. 예: '3(x+4)=24' -> '3 괄호 x+4=24', '(-4, 3)' -> '-4 콤마 3', '(가)' -> '괄호 가'

    괄호 그대로 합성하면 '3(x+4)'가 '3x+4'로 들린다. 곱하거나 빼는 괄호는 '괄호'라고 읽고, '(x+1)+(x+2)'처럼 더하기만 하는 괄호는 없어도 값이 같아 그냥 읽는다.
    수 하나만 든 괄호는 to_speech가 읽는다.
    """
    place = 0
    while (first := text.find('(', place)) >= 0:
        depth = 0
        last = next((index for index in range(first, len(text)) if not (depth := depth + {'(': 1, ')': -1}.get(text[index], 0))), None)
        if last is None:
            break
        before, inside, after = text[:first], text[first + 1:last], text[last + 1:]
        place = last + 1
        if re.fullmatch(f'-?(?:{NUMBER})', inside):
            continue
        name = closed = ''
        if ',' in inside and not re.search('[가-힣]', inside):
            name, inside = ' ', re.sub(r'\s*,\s*', ' 콤마 ', inside)
        elif len(inside) == 1 and inside >= '가':
            name = ' 괄호 '
        elif re.search(rf'(?:[\da-z)×÷{CLOSED}-]|곱하기|빼기|나누기|분의)\s*$', before) or re.match(r'\s*[×÷(]|[\da-z]', after):
            name, closed = ' 괄호 ', CLOSED if re.match(r'\s*[+\-×÷(]|[\da-z]', after) else ''
        text, place = before + name + inside + closed + after, len(before + name)
    return text


def to_speech(text):
    """문장 속 수식과 문자를 한글로 바꾼다. 뺄셈의 '-'는 '빼기', 음수의 '-'는 '마이너스'로 구분한다."""
    text = name_fractions(name_units(re.sub('[ㄱ-ㅇ]', lambda found: CONSONANTS.get(found[0], found[0]), text)))
    text = re.sub(r'\^([a-z])', r'의 \1제곱', re.sub(r'\^\(([^()]*)\)', r'의 (\1) 제곱', text))
    text = name_brackets(re.sub(r'(?<=\d)\s*:\s*(?=\d)', ' 대 ', text))
    words, place, after_value = [], 0, False
    for found in TOKEN.finditer(text):
        between = text[place:found.start()]
        words.append(between)
        after_value = bool(re.search(rf'[a-z){CLOSED}]\s*$', between)) or after_value and not re.sub(rf'^\s*{UNIT_WORD}', '', between).strip()
        place = found.end()
        if found['count']:
            count, minus = int(found['count']), text[:found.start()].endswith('-')
            word = '첫' if count == 1 and text.startswith('번째', place) else count_native(count) if 0 < count <= 20 and not minus else read_integer(count)
            word, after_value = word + ' ', False
        elif found['inside'] or found['bare']:
            word, after_value = read_number(found['inside'] or found['bare']) + SPOKEN, True
        elif found['power']:
            power = found['power']
            word = ('의 제곱' if power == '2' else '의 세제곱' if power == '3' else f'의 {read_integer(power)}제곱') + SPOKEN
        elif found['sign'] == '=':
            words = [''.join(words).rstrip(f' {SPOKEN}')]
            last = words[0].rstrip(f' ){SPOKEN}')[-1:]
            last = LETTERS.get(last.lower(), last)[-1:]
            word, after_value = '은 ' if '가' <= last <= '힣' and (ord(last) - 0xAC00) % 28 else '는 ', False
        elif after_value:
            word, after_value = f' {SIGNS[found["sign"]]} ', False
        else:
            word = {'-': '마이너스 ', '+': '플러스 '}.get(found['sign'], SIGNS[found['sign']])
            if text[place:place + 1].isalpha():
                word = word.strip()
        words.append(word)
    spoken = ''.join(words) + text[place:]
    for letters, space in (('[a-z]{1,2}', ' '), ('[A-Z]{1,4}', '')):  # '삼각형 ABC'는 붙여 읽고 'ax'는 한 글자씩 띄워 읽는다
        spoken = re.sub(f'(?<![A-Za-z]){letters}(?![A-Za-z])', lambda found: ' ' + space.join(LETTERS[letter.lower()] for letter in found[0]) + SPOKEN, spoken)
    spoken = re.sub(f'(?<=[십백천만]이){SPOKEN}(?:이에|예)요', '가 돼요', spoken)  # '12예요'는 '10이에요'와 소리가 같다
    spoken = re.sub(r' +', ' ', fit_particles(spoken).replace(CLOSED, ', ')).strip()
    return spoken.replace('디귿이', '디그시')  # 표준 발음이다. 그대로 두면 '디그지'로 읽어 ㄷ으로 들리지 않는다
