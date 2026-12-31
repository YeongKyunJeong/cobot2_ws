"""숫자와 수식이 든 문장을 소리 내어 읽을 한글로 바꾼다. 음성 합성 직전에 쓴다."""
import re

DIGITS = '영일이삼사오육칠팔구'
SIGNS = {'×': '곱하기', '÷': '나누기', '+': '더하기', '-': '빼기'}
COUNTS = {'1': '한', '2': '두', '3': '세', '4': '네', '5': '다섯', '6': '여섯'}
# '이x'로 두면 합성한 소리에서 숫자가 x에 묻혀 '2x'가 'x'로 들린다. 문자를 한글 이름으로 바꾸고 앞의 수와 띄우면 바르게 들린다
LETTERS = dict(zip('abcdefghijklmnopqrstuvwxyz', (
    '에이 비 씨 디 이 에프 지 에이치 아이 제이 케이 엘 엠 엔 오 피 큐 알 에스 티 유 브이 더블유 엑스 와이 제트').split()))
NUMBER = r'\d+/\d+|\d+\.\d+|\d+'
TOKEN = re.compile(rf'(?P<count>\d)개|\((?P<inside>-(?:{NUMBER})|{NUMBER})\)|(?P<bare>{NUMBER})|\^(?P<power>\d+)|(?P<sign>[×÷+\-=])')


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


def to_speech(text):
    """문장 속 수식과 문자를 한글로 바꾼다. 뺄셈의 '-'는 '빼기', 음수의 '-'는 '마이너스'로 구분한다."""
    text = re.sub(r'(?<![\w/.])(\d*[a-z]|\d+)/(\d+|[a-z])(?![\w/.])', lambda found: found[0] if found[0].replace('/', '').isdigit() else f'{found[2]}분의 {found[1]}', text)  # x/4는 '사분의 엑스'
    text = re.sub(r'(\([^()]*[a-z][^()]*\))/(\d+)', r'\2분의 \1', text)
    text = re.sub(r'\^([a-z])', r'의 \1제곱', text)
    words, place, after_value = [], 0, False
    for found in TOKEN.finditer(text):
        between = text[place:found.start()]
        words.append(between)
        after_value = bool(re.search(r'[a-z)]\s*$', between)) or after_value and not between.strip()
        place = found.end()
        if found['count']:
            word, after_value = COUNTS.get(found['count'], read_integer(found['count'])) + ' 개', False
        elif found['inside'] or found['bare']:
            word, after_value = read_number(found['inside'] or found['bare']), True
        elif found['power']:
            power = found['power']
            word = '의 제곱' if power == '2' else '의 세제곱' if power == '3' else f'의 {read_integer(power)}제곱'
        elif found['sign'] == '=':
            last = ''.join(words).rstrip()[-1:]
            words = [''.join(words).rstrip()]
            last = LETTERS.get(last, last)[-1:]
            word, after_value = '은 ' if '가' <= last <= '힣' and (ord(last) - 0xAC00) % 28 else '는 ', False
        elif after_value:
            word, after_value = f' {SIGNS[found["sign"]]} ', False
        else:
            word = {'-': '마이너스 ', '+': '플러스 '}.get(found['sign'], SIGNS[found['sign']])
            if text[place:place + 1].isalpha():
                word = word.strip()
        words.append(word)
    spoken = re.sub(r'(?<![A-Za-z])[a-z]{1,2}(?![A-Za-z])', lambda found: f' {" ".join(LETTERS[letter] for letter in found[0])}', ''.join(words) + text[place:])
    return re.sub(r' +', ' ', spoken).strip()
