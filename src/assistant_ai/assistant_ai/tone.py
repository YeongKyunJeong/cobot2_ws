"""'~합니다'로 쓴 문장을 옆에서 말해 주듯 '~해요'로 바꾼다. 계산한 내용은 바꾸지 않는다. ROS와 LLM을 사용하지 않는다.

풀이 문장은 여러 모듈이 '~입니다'로 만들고, 화면과 음성으로 나가기 직전에 여기서 한 번만 바꾼다. 문장마다 고치면 섞여 들리기 때문이다.
"""
import re

from assistant_ai.reading import add_particle

# '습니다', 'ㅂ니다' 앞의 글자와 '요' 앞에 올 말. 아래 규칙대로 바뀌지 않는 것만 적는다
ODD = {'합': '해', '됩': '돼', '듭': '들어', '압': '알아', '풉': '풀어', '깁': '길어', '멉': '멀어', '씁': '써', '돕': '돌아'}
STEADY = '잡좁뽑입집씹접업꼽'  # ㅂ이 '워'로 바뀌지 않는 말(좁습니다 → 좁아요)
PEER = '따치들'  # '따릅니다'는 '딸라요'가 아니라 '따라요'다
GUESSED = ('모르', '알', '좋', '되', '있', '없', '같', '쉽', '맞')  # 뒤에 '겠습니다'가 붙으면 하겠다는 말이 아니라 짐작이나 대답인 것
WORDS = (('따라서', '그래서'), ('그러므로', '그래서'), ('으므로', '으니까'), ('므로', '니까'), ('하여 ', '해서 '), ('입니까?', '인가요?'), ('습니까?', '나요?'), ('하십시오', '하세요'),
         ('풀어 보겠습니다', '풀어볼게요'), ('풀어 볼게요', '풀어볼게요'))  # 풀이를 시작하는 말은 '풀어볼게요' 하나로 쓴다
COUNTED = '원번명권장살점분일월년층줄칸쪽'  # 수 뒤에 붙는 말 가운데 받침이 있는 것. '700원이예요'는 틀리고 '높이예요'는 맞으므로 이 말 뒤에서만 고친다
JONG = ' ㄱㄲㄳㄴㄵㄶㄷㄹㄺㄻㄼㄽㄾㄿㅀㅁㅂㅄㅅㅆㅇㅈㅊㅋㅌㅍㅎ'
JUNG = 'ㅏㅐㅑㅒㅓㅔㅕㅖㅗㅘㅙㅚㅛㅜㅝㅞㅟㅠㅡㅢㅣ'
MERGED = {'ㅗ': 'ㅘ', 'ㅜ': 'ㅝ', 'ㅣ': 'ㅕ'}  # '봅니다' → '봐요', '나눕니다' → '나눠요', '옮깁니다' → '옮겨요'
LAST = re.compile(r'(?:\^\d+|\d+(?:\.\d+)?|[a-zA-Zㄱ-ㅎ가-힣%])$')  # 문장 끝 낱말에서 소리를 정하는 부분


def split(letter):
    """한글 한 글자를 (첫소리 번호, 가운뎃소리, 받침)으로 나눈다. 받침이 없으면 빈칸이다."""
    code = ord(letter) - 0xAC00
    return code // 588, JUNG[code % 588 // 28], JONG[code % 28]


def join(first, middle, last=' '):
    """(첫소리 번호, 가운뎃소리, 받침)을 한글 한 글자로 합친다."""
    return chr(0xAC00 + first * 588 + JUNG.index(middle) * 28 + JONG.index(last))


def is_bright(letter):
    """'아요'가 붙는 글자(ㅏ, ㅗ)인지 본다. 다른 글자에는 '어요'가 붙는다."""
    return '가' <= letter <= '힣' and split(letter)[1] in 'ㅏㅑㅗ'


def promise(stem):
    """'겠습니다' 앞의 말에 '게요'를 붙인다. 예: '보' → '볼게요', '읽' → '읽을게요'. 스스로 하려는 일이 아닌 말('모르겠습니다')은 '모르겠어요'가 된다."""
    if stem.endswith(GUESSED):
        return f'{stem}겠어요'
    first, middle, last = split(stem[-1])
    return f'{stem[:-1]}{join(first, middle, "ㄹ")}게요' if last in ' ㄹ' else f'{stem}을게요'


def bend_closed(stem):
    """'습니다' 앞의 말에 '아요'나 '어요'를 붙인다. 예: '같' → '같아요', '없' → '없어요', '쉽' → '쉬워요'"""
    first, middle, last = split(stem[-1])
    if last == 'ㅂ' and stem[-1] not in STEADY:
        return f'{stem[:-1]}{join(first, middle)}워요'
    return stem + ('아요' if last != 'ㅆ' and is_bright(stem[-1]) else '어요')


def bend_open(before, letter):
    """'ㅂ니다'로 끝난 말의 마지막 글자를 '~요'로 바꾼다. before는 그 앞의 말이다. 예: ('나', '눕') → '나눠요', ('고', '릅') → '골라요'"""
    if letter in ODD and not (letter == '깁' and before):
        return f'{before}{ODD[letter]}요'
    first, middle, _ = split(letter)
    if middle == 'ㅡ':
        if letter == '릅' and before and before[-1] not in PEER:
            return f'{before[:-1]}{join(*split(before[-1])[:2], "ㄹ")}{"라" if is_bright(before[-1]) else "러"}요'
        return f'{before}{join(first, "ㅏ" if before and is_bright(before[-1]) else "ㅓ")}요'
    if middle in 'ㅟㅢ':
        return f'{before}{join(first, middle)}어요'
    return f'{before}{join(first, MERGED.get(middle, middle))}요'


def end_noun(word):
    """'입니다' 앞의 말에 '이에요'나 '예요'를 붙인다. 식이면 마지막 수나 문자의 소리를 따른다. 예: 'x=8' → 'x=8이에요', '3/2' → '3/2이에요'"""
    sound = LAST.search(re.sub(r'(\w+)/\w+$', r'\1', word.rstrip(')]')))  # 분수는 '이분의 삼'처럼 분자를 나중에 읽는다
    if not sound:
        return f'{word}예요'
    if sound[0][0] == '^' or 'ㄱ' <= sound[0] <= 'ㅎ':  # '제곱'과 '기역'은 받침이 있다
        return f'{word}이에요'
    last = '퍼센트' if sound[0] == '%' else sound[0].lower()
    return word + add_particle(last, '이에요', '예요')[len(last):]


def soften(text):
    """문장들의 끝을 '~해요'로 바꾼다. 이미 부드러운 문장은 그대로다. 예: '양변을 2로 나눕니다.' → '양변을 2로 나눠요.'"""
    for stiff, soft in WORDS:
        text = text.replace(stiff, soft)
    text = re.sub(r'(보|붙|높|쓰|(?<=[을를] )줄)입니다', r'\1여요', text)  # '보이다', '줄이다'의 '이'는 '첫째 줄입니다'의 '이'와 다르다
    text = re.sub(r'(\S*(?<!m\^)\d[)\]]*)(?:이에|이예|예)요', lambda found: end_noun(found[1]), text)  # LLM은 '4/3이에요'처럼 수의 소리와 다르게 쓰기도 한다. 'cm^2'는 '제곱센티미터'다
    text = re.sub(f'(?<=[0-9a-z][{COUNTED}])이예요', '이에요', text)
    text = text.replace('아닙니다', '아니에요')
    text = re.sub(r'(\S+?)입니다', lambda found: end_noun(found[1]), text)
    text = re.sub(r'([가-힣]+)겠습니다', lambda found: promise(found[1]), text)
    text = re.sub(r'([가-힣]+)습니다', lambda found: bend_closed(found[1]), text)
    return re.sub(r'([가-힣]*)([가-힣])니다', lambda found: bend_open(found[1], found[2]) if split(found[2])[2] == 'ㅂ' else found[0], text)
