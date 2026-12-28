"""요청 문장에서 의도·과목·문항 번호를 뽑는다. ROS와 외부 API를 사용하지 않는다."""
import re


def interpret(text, keywords):
    """해석 액션에서 호출한다. (의도, 과목, 문항 번호)를 반환한다.

    keywords는 PREPARE/SOLVE/CLEANUP/math를 키로 하는 단어 목록이다.
    의도가 없거나 둘 이상이면 UNKNOWN이다. 과목과 번호가 없으면 빈 문자열이다.
    """
    matched = [intent for intent in ('PREPARE', 'SOLVE', 'CLEANUP')
               if any(word in text for word in keywords[intent])]
    intent = matched[0] if len(matched) == 1 else 'UNKNOWN'
    subject = 'math' if any(word in text for word in keywords['math']) else ''
    number = re.search(r'(\d+)\s*번', text)
    return intent, subject, number.group(1) if number else ''
