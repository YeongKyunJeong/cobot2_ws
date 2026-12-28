"""요청 문장에서 의도·과목·문항 번호를 뽑는다. ROS와 외부 API를 사용하지 않는다."""
import re

INTENTS = ('PREPARE', 'GRADE', 'HINT', 'SOLVE', 'CLEANUP')


def interpret(text, keywords):
    """해석 액션에서 호출한다. (의도, 과목, 문항 번호)를 반환한다.

    keywords는 INTENTS와 math를 키로 하는 단어 목록이다.
    의도가 없거나 둘 이상이면 UNKNOWN이다. 과목과 번호가 없으면 빈 문자열이다.
    """
    matched = [intent for intent in INTENTS
               if any(word in text for word in keywords[intent])]
    intent = matched[0] if len(matched) == 1 else 'UNKNOWN'
    subject = 'math' if any(word in text for word in keywords['math']) else ''
    number = re.search(r'(\d+)\s*번', text)
    return intent, subject, number.group(1) if number else ''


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
