"""숫자와 수식이 든 문장을 소리 내어 읽을 한글로 바꾼다. 음성 합성 직전에 쓴다."""
import re

DIGITS = '영일이삼사오육칠팔구'
SIGNS = {'×': '곱하기', '÷': '나누기', '+': '더하기', '-': '빼기'}
COUNTS = {'1': '한', '2': '두', '3': '세', '4': '네', '5': '다섯', '6': '여섯'}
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


def to_speech(text):
    """문장 속 수식을 한글로 바꾼다. 뺄셈의 '-'는 '빼기', 음수의 '-'는 '마이너스'로 구분한다."""
    words, place, after_value = [], 0, False
    for found in TOKEN.finditer(text):
        between = text[place:found.start()]
        words.append(between)
        after_value = between.rstrip()[-1:] in tuple('xy') or after_value and not between.strip()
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
            word, after_value = '은 ' if '가' <= last <= '힣' and (ord(last) - 0xAC00) % 28 else '는 ', False
        elif after_value:
            word, after_value = f' {SIGNS[found["sign"]]} ', False
        else:
            word = {'-': '마이너스 ', '+': '플러스 '}.get(found['sign'], SIGNS[found['sign']])
            if text[place:place + 1].isalpha():
                word = word.strip()
        words.append(word)
    return re.sub(r' +', ' ', ''.join(words) + text[place:]).strip()
