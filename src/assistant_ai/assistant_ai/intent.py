"""요청 문장에서 의도·과목·문항 번호·물건을 뽑는다. ROS와 외부 API를 사용하지 않는다."""
import re

INTENTS = ('GRADE', 'HINT', 'SOLVE', 'CLEANUP')  # 정해진 문장으로만 받는 명령
ITEMS = ('math_book', 'pen', 'eraser')  # 학생에게 가져다줄 수 있는 물건
KEYWORDS = (*INTENTS, 'math', *ITEMS, 'fetch', 'filler')  # 설정에서 읽는 단어 목록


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


def find_items(text, keywords):
    """물건을 달라는 문장이면 말한 순서대로 물건 이름 목록을, 아니면 빈 목록을 반환한다.

    로봇이 움직이는 명령이라 물건 이름, 달라는 말, 조사 외에 다른 말이 섞이면 인정하지 않는다.
    """
    names = {word: item for item in ITEMS for word in keywords[item]}
    found = re.findall(either(names), text)
    rest, asked = re.subn(either(keywords['fetch']), ' ', re.sub(either(names), ' ', text))
    rest = re.sub(either(keywords['filler']) + r'|[\s,.!?~]', '', rest)
    return list(dict.fromkeys(names[word] for word in found)) if asked and not rest else []


def interpret(text, keywords):
    """해석 액션에서 호출한다. (의도, 과목, 문항 번호, 물건 목록)을 반환한다.

    keywords는 KEYWORDS를 키로 하는 단어 목록이다.
    아는 명령이 아니면 UNKNOWN이다. 과목과 번호가 없으면 빈 문자열이다.
    물건 목록은 의도가 FETCH(말한 물건만 가져오기)일 때만 채운다.
    """
    subject = 'math' if any(word in text for word in keywords['math']) else ''
    for intent in INTENTS:
        matched, number = match_sentence(text, keywords[intent])
        if matched:
            return intent, subject, number, []
    items = find_items(text, keywords)
    return 'FETCH' if items else 'UNKNOWN', subject, '', items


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
