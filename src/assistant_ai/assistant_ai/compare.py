"""답 두 개가 같은지 견준다. 수, 식, 등식, 부등식, 좌표, 사분면, 보기 기호, 말로 된 답을 다룬다. ROS와 OCR 모델을 부르지 않는다.

처음 보는 문제는 답의 꼴을 미리 알 수 없다. '0.5'와 '1/2', 'y=3/2x'와 '3x=2y', '3≤x'와 'x≥3'처럼 다르게 적은 같은 답을 같다고 해야
GPT에게 따로 물은 답을 비교할 수 있고, 학생이 쓴 답을 채점할 수 있다.
"""
import re

from assistant_ai.equation import add, multiply, parse
from assistant_ai.multiple import MARKS

SIGNS = str.maketrans({'*': '×', '·': '×', '−': '-', '–': '-', '{': '(', '}': ')', '[': '(', ']': ')', '（': '(', '）': ')', '，': ',', '＜': '<', '＞': '>'})
FLIP = {'<': '>', '>': '<', '≤': '≥', '≥': '≤'}
UNIT = r'(?:[가-힣]{1,4}|cm|km|mm|kg|mL|[mgL%℃°])(?:\^?[23])?'
NUMBER = r'[-+]?\d+(?:\.\d+)?(?:/\d+)?'
CIRCLES = dict(zip('○◯〇⭕OoХхXx✕×', 'OOOOOOXXXXXX'))
BROKEN = (ValueError, ZeroDivisionError, IndexError)


def plain(text):
    """띄어쓰기를 없애고 기호를 우리 계산기의 표기로 맞춘다. 세 자리마다 찍은 쉼표도 없앤다. 예: '1,200 × 2' → '1200×2'"""
    text = re.sub(r'\s', '', text).translate(SIGNS).replace('<=', '≤').replace('>=', '≥').replace('≦', '≤').replace('≧', '≥').replace('²', '^2').replace('³', '^3').replace('°C', '℃')
    return re.sub(r'(?<![\d,(])(\d{1,3}),(?=\d{3}(?![\d,]))', r'\1', text).strip('.∴')


def read_form(text):
    """식을 {문자 묶음: 계수}로 바꾼다. '3/2x'는 (3/2)x로 읽는다. 읽을 수 없으면 ValueError다."""
    return parse(re.sub(r'(?<![\d/.])(\d+/\d+)(?=[a-z(])', r'(\1)', text))


def split_ratio(side):
    """'12/x'처럼 문자로 나눈 쪽을 (분자, 분모)로 나눈다. 문자로 나누지 않았으면 분모가 1이다."""
    found = re.fullmatch(r'(.+)/([a-z]|\([^()]*[a-z][^()]*\))', side)
    return (read_form(found[1]), read_form(found[2])) if found else (read_form(side), read_form('1'))


def read_equation(text):
    """등식을 한쪽으로 모아 첫 항의 계수가 1이 되게 맞춘다. 뜻이 같은 등식은 같은 값이 된다. 예: 'y=12/x'와 'xy=12'"""
    (one, under), (two, below) = (split_ratio(side) for side in text.split('='))
    whole = sorted(add(multiply(one, below), multiply(two, under), -1).items())
    return tuple((key, value / whole[0][1]) for key, value in whole)


def read_bounds(text):
    """부등식을 문자가 왼쪽에 오는 (문자, 부등호, 값)으로 나누어 차례를 맞춘다. 예: '-2≤x<3'과 '3>x≥-2' → ((x, <, 3), (x, ≥, -2))"""
    parts = re.split('([<>≤≥])', text)
    found = set()
    for left, sign, right in zip(parts[::2], parts[1::2], parts[2::2]):
        one, two = read_form(left), read_form(right)
        if not set(one) - {''}:
            one, two, sign = two, one, FLIP[sign]  # '3≤x'는 'x≥3'으로 돌려 적는다
        found.add((tuple(sorted(one.items())), sign, tuple(sorted(two.items()))))
    return tuple(sorted(found))


def canon(text):
    """답 하나를 (종류, 값)으로 바꾼다. 같은 답이면 같은 값이 나온다. 모르는 꼴이면 띄어쓰기를 뺀 글을 그대로 쓴다."""
    text = plain(text)
    if text in CIRCLES:
        return '표시', CIRCLES[text]
    if found := re.fullmatch(r'제?([1-4])사분면(?:위의점)?', text):
        return '사분면', found[1]
    if found := re.fullmatch(r'[A-Z]?\(([^(),]+|\([^(),]+\)),([^(),]+|\([^(),]+\))\)', text):
        return '좌표', (canon(found[1]), canon(found[2]))
    text = re.sub(rf'^({NUMBER}){UNIT}$', r'\1', text)
    try:
        if re.search('[<>≤≥]', text):
            return '부등식', read_bounds(text)
        if text.count('=') == 1:
            left, right = text.split('=')
            named = re.fullmatch('[a-zA-Z]|[가-힣]+', left) and not re.search('[a-z]', right)
            return canon(right) if named else ('등식', read_equation(text))
        return '값', tuple(sorted(read_form(text).items()))
    except BROKEN:
        return '말', re.sub(r'[.,]|(?:이다|입니다|이에요|예요)$', '', text)


def split_values(name, value):
    """'2, 3'이나 '3 또는 -3'처럼 한 칸에 여러 개를 적은 답을 [(이름, 값)]으로 나눈다. 좌표 안의 쉼표는 나누지 않는다."""
    parts = [part.strip() for part in re.split(r',(?![^()]*\))|또는|그리고|(?<=[ㄱ-ㅎ])[와과]?\s*(?=[ㄱ-ㅎ])', re.sub(r'(?<![\d,(])(\d{1,3}),(?=\d{3}(?![\d,]))', r'\1', value)) if part.strip()]
    pairs = []
    for part in parts:
        found = re.fullmatch(r'\s*([a-z]|[가-힣][가-힣 ]*)\s*[=:]\s*([^=]+)', part)
        pairs.append((found[1], found[2]) if found and not re.search('[a-z]', found[2]) else (name, part))
    return [(one if len(pairs) == 1 or one != name else '', part) for one, part in pairs]


def read_all(answers):
    """[(이름, 값)]을 견줄 수 있는 [(이름, canon)]으로 바꾼다."""
    return [(re.sub(r'\s', '', name), canon(part)) for one, value in answers for name, part in split_values(one, value)]


def is_same(first, second):
    """답 [(이름, 값)] 두 벌이 같은지 판단한다. 이름이 서로 같으면 이름끼리, 아니면 차례와 관계없이 견준다. 비어 있으면 False다."""
    one, two = read_all(first), read_all(second)
    if not one or len(one) != len(two):
        return False
    if len(names := {name for name, _ in one}) == len(one) and names == {name for name, _ in two} and '' not in names:
        return dict(one) == dict(two)
    return sorted(str(value) for _, value in one) == sorted(str(value) for _, value in two)


def is_agreed(first, second):
    """{'choice': 번호, 'answers': [{name, value}]} 꼴의 답 두 개가 같은지 판단한다. 객관식은 번호를 견준다."""
    if first['choice'] or second['choice']:
        return first['choice'] == second['choice']
    return is_same(*([(answer['name'], answer['value']) for answer in one['answers']] for one in (first, second)))


def show_choice(number):
    """번호 1~5를 ①~⑤로 바꾼다."""
    return MARKS[number - 1]
