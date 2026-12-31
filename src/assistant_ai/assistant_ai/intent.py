"""요청 문장에서 의도·과목·문항 번호·물건을 뽑는다. ROS와 외부 API를 사용하지 않는다."""
import re

INTENTS = ('GRADE', 'HINT', 'SOLVE', 'CLEANUP')  # 정해진 문장으로만 받는 명령
ITEMS = ('math_book', 'pen', 'eraser')  # 학생에게 가져다주고 정리할 수 있는 물건
STUDY_ITEMS = ('math_book', 'pen', 'eraser')  # "공부 준비해 주세요"에 가져다줄 물건과 순서
VERBS = {'FETCH': 'fetch', 'RETURN': 'tidy'}  # 물건 이름이 필요한 의도: 부탁하는 말의 단어 목록
KEYWORDS = (*INTENTS, 'prepare', 'math', *ITEMS, *VERBS.values(), 'filler')  # 설정에서 읽는 단어 목록


# 힌트·풀이 문장 앞에 붙는 쪽. '142쪽', '142 페이지의', '왼쪽 페이지에 있는'
PAGE = re.compile(r'\s*(?:(?:왼쪽|오른쪽)(?:\s*페이지)?|\d+\s*(?:쪽|페이지))(?:\s*(?:에\s*있는|에서|의|에))?[\s,.]*')


def split_page(text):
    """(문장 앞에 말한 쪽, 나머지 문장)을 반환한다. 쪽을 말하지 않았으면 앞이 빈 글이다. 예: '142쪽 5번 풀어 줘' → ('142쪽 ', '5번 풀어 줘')"""
    found = PAGE.match(text)
    return (found[0], text[found.end():]) if found else ('', text)


def find_page_number(text):
    """문장 앞에 말한 교재 쪽 번호를 숫자만 반환한다. 말하지 않았거나 "왼쪽"처럼 말했으면 빈 글이다. 예: '142쪽 5번 풀어 줘' → '142'"""
    return ''.join(re.findall(r'\d', split_page(text)[0]))


def either(words):
    """단어 목록 중 하나와 맞는 정규식을 반환한다. 겹치면 긴 단어를 먼저 맞춘다."""
    return '|'.join(re.escape(word) for word in sorted(words, key=len, reverse=True))


def match_sentence(text, sentences):
    """문장이 목록의 문장과 같으면 (True, 문항 번호)를, 다르면 (False, '')를 반환한다.

    띄어쓰기와 문장 부호는 무시한다. 목록의 N은 문항 번호 숫자 자리다.
    """
    def squeeze(sentence):
        """받아쓸 때마다 달라지는 띄어쓰기와 문장 부호를 뺀다."""
        return re.sub(r'[\s,.!?~]', '', sentence)

    for sentence in sentences:
        if found := re.fullmatch(squeeze(sentence).replace('N', r'(\d+)'), squeeze(text)):
            return True, ''.join(found.groups())
    return False, ''


def ask_number(text, keywords):
    """문항 번호만 빠진 힌트·풀이 문장이면 ('number', 번호 자리가 N인 명령 문장)을, 아니면 None을 반환한다.

    'number'는 번호를 묻는 안내 음성의 이름이다. 앞에 말한 쪽은 명령 문장에도 남긴다.
    """
    page, text = split_page(text)
    for sentence in (*keywords['HINT'], *keywords['SOLVE']):
        if match_sentence(text, [sentence.replace('N번', '')])[0]:
            return 'number', page + sentence
    return None


def find_number(text):
    """번호를 물은 뒤의 대답에서 (문항 번호, 숫자로 적혔는지)를 반환한다. 하나로 정해지지 않으면 ('', False)다.

    "한 번", "십이 번"처럼 글자로 적힌 번호는 잘못 받아쓴 것일 수 있어 구분한다.
    """
    digits = re.findall(r'\d+', text)
    if digits:
        return (digits[0], True) if len(digits) == 1 else ('', False)
    native = ('한', '두', '세', '네', '다섯', '여섯', '일곱', '여덟', '아홉', '열')
    if found := re.match(rf'\s*({"|".join(native)})\s*번', text):
        return str(native.index(found.group(1)) + 1), False
    ones = '영일이삼사오육칠팔구'
    if found := re.match(rf'\s*(?:([{ones[2:]}]?)(십))?([{ones[1:]}]?)\s*번', text):
        tens, ten, one = found.groups()
        value = (ones.index(tens or '일') * 10 if ten else 0) + (ones.index(one) if one else 0)
        return (str(value), False) if value else ('', False)
    return '', False


def ask_page(text, keywords):
    """채점 문장에 어느 쪽 페이지인지 없으면 ('page', 쪽 자리가 PAGE인 명령 문장)을, 아니면 None을 반환한다.

    'page'는 왼쪽인지 오른쪽인지 묻는 안내 음성의 이름이다.
    """
    if match_sentence(text, keywords['GRADE'])[0] and not find_page(text):
        return 'page', f'PAGE 페이지 {text}'
    return None


def find_page(text):
    """문장에서 '왼쪽'이나 '오른쪽'을 반환한다. 둘 다 있거나 "왼쪽 말고"처럼 부정하면 빈 문자열이다."""
    sides = [side for side in ('왼쪽', '오른쪽') if side in text.replace(' ', '')]
    return sides[0] if len(sides) == 1 and not re.search('말고|아니|아냐|아뇨', text) else ''


def ask_tidy(text, keywords):
    """무엇을 정리할지 빠진 "정리해 주세요"면 ('tidy_items', 물건 자리가 ITEMS인 명령 문장)을, 아니면 None을 반환한다.

    'tidy_items'는 어떤 것을 정리할지 묻는 안내 음성의 이름이다. "다 정리해 주세요"는 묻지 않는다.
    """
    if match_sentence(text, keywords['CLEANUP'])[0] and not re.match(r'\s*(다|전부|모두)', text):
        return 'tidy_items', 'ITEMS 정리해 주세요'
    return None


def find_tidy(text, keywords):
    """어떤 것을 정리할지 물은 뒤의 대답에서 명령 문장의 ITEMS 자리에 넣을 말을 반환한다. 알 수 없으면 빈 문자열이다.

    "다요", "둘 다"는 '다'이고, "펜이요"는 '펜'이다. 물건 이름과 조사 외에 다른 말이 섞이면 인정하지 않는다.
    """
    text = re.sub(r'\s*(이요|요|이에요|예요|입니다)?[\s,.!?~]*$', '', text)
    if re.fullmatch(r'\s*((둘|셋|전부|모두)\s*)?다|\s*(전부|모두)', text):
        return '다'
    return text.strip() if find_items(f'{text} {keywords["tidy"][0]}', keywords, 'tidy') else ''


def find_items(text, keywords, verb):
    """물건을 달라거나(verb가 fetch) 정리해 달라는(tidy) 문장이면 말한 순서대로 물건 이름 목록을, 아니면 빈 목록을 반환한다.

    로봇이 움직이는 명령이라 물건 이름, 부탁하는 말, 조사 외에 다른 말이 섞이면 인정하지 않는다.
    "랑 펜 주세요"처럼 조사로 시작하면 앞 물건이 잘린 것이므로 인정하지 않는다.
    """
    if re.match(r'\s*(이랑|랑|하고|과|와)\s', text):
        return []
    names = {word: item for item in ITEMS for word in keywords[item]}
    found = re.findall(either(names), text)
    rest, asked = re.subn(either(keywords[verb]), ' ', re.sub(either(names), ' ', text))
    rest = re.sub(either(keywords['filler']) + r'|[\s,.!?~]', '', rest)
    return list(dict.fromkeys(names[word] for word in found)) if asked and not rest else []


def interpret(text, keywords):
    """해석 액션에서 호출한다. (의도, 과목, 문항 번호, 물건 목록)을 반환한다.

    keywords는 KEYWORDS를 키로 하는 단어 목록이다.
    아는 명령이 아니면 UNKNOWN이다. 과목과 번호가 없으면 빈 문자열이다.
    물건 목록은 FETCH(말한 물건만 가져오기)와 RETURN(말한 물건만 정리)일 때만 채운다.
    "공부 준비해 주세요"는 STUDY_ITEMS를 모두 달라는 FETCH다. 물건 이름 없는 "다 정리해 주세요"는 펜과 지우개를 모두 정리하는 CLEANUP이다.
    "정리해 주세요"도 CLEANUP이지만, 음성에서는 보내기 전에 어떤 것을 정리할지 먼저 묻는다(ask_tidy).
    """
    subject = 'math' if any(word in text for word in keywords['math']) else ''
    for intent in INTENTS:
        # 쪽 번호는 문장에 그대로 남아 작업 관리자가 어느 쪽인지 찾는다(question.find_said_page)
        matched, number = match_sentence(split_page(text)[1] if intent in ('HINT', 'SOLVE') else text, keywords[intent])
        if matched:
            return intent, subject, number, []
    if match_sentence(text, keywords['prepare'])[0]:
        return 'FETCH', subject, '', list(STUDY_ITEMS)
    for intent, verb in VERBS.items():
        if items := find_items(text, keywords, verb):
            return intent, subject, '', items
    return 'UNKNOWN', subject, '', []


def choose(text, choices, yes_words, no_words):
    """질문을 받은 동안 호출한다. 대답과 맞는 선택지 ID를, 하나로 정해지지 않으면 None을 반환한다.

    choices는 (ID, 표시 문구) 목록이다. 문항 번호, 표시 문구, 긍정·부정 단어 순서로 맞춰 본다.
    """
    def polarity(sentence):
        """문장이 긍정이면 'yes', 부정이면 'no', 둘 다이거나 아니면 None을 반환한다."""
        words = set(re.findall(r'\w+', sentence))
        yes, no = bool(words & set(yes_words)), bool(words & set(no_words))
        return None if yes == no else 'yes' if yes else 'no'

    def number(sentence):
        """문장에 나온 문항 번호를 반환한다. 없으면 None이다."""
        found = re.search(r'(\d+)\s*번', sentence)
        return found and found.group(1)

    for matches in (lambda label: number(text) and number(text) == number(label),
                    lambda label: label and label in text,
                    lambda label: polarity(text) and polarity(text) == polarity(label)):
        found = [key for key, label in choices if matches(label)]
        if found:
            return found[0] if len(found) == 1 else None
    return None
