"""규칙이 모르는 문장의 뜻을 LLM에 묻고, 확인 질문과 정해진 명령 문장으로 바꾼다.

받아쓴 글자만 OpenAI로 보내며 음성은 보내지 않는다. LLM의 답은 정해진 의도와 물건 중에서만
고르게 하고 로봇이나 작업 관리자에 그대로 전달하지 않는다. 키는 환경 변수 OPENAI_API_KEY로 받는다.
"""
import json
import re

from .intent import INTENTS, ITEMS, VERBS

NAMES = {'math_book': '수학책', 'pen': '펜', 'eraser': '지우개'}
SENTENCES = {  # 의도: (확인 질문, 규칙이 알아듣는 명령 문장)
    'GRADE': ('채점해 드릴까요?', '다 풀었어요'),
    'HINT': ('{number}번 힌트를 드릴까요?', '{number}번 힌트 주세요'),
    'SOLVE': ('{number}번 풀이를 해 드릴까요?', '{number}번 풀어 주세요'),
    'CLEANUP': ('다 정리해 드릴까요?', '다 정리해 주세요'),
    'FETCH': ('{items} 가져다드릴까요?', '{items} 주세요'),
    'RETURN': ('{items} 정리해 드릴까요?', '{items} 정리해 주세요')}
PROMPT = """너는 책상에서 수학 공부를 돕는 로봇의 명령 분류기다. 학생이 한 말의 뜻을 고른다.
- FETCH: 물건이 필요하다. items에 필요한 물건만 넣는다. math_book=수학책, pen=펜, eraser=지우개
  물건 이름 없이 공부를 준비해 달라고 하면 math_book, pen, eraser를 순서대로 모두 넣는다.
  준비를 이미 마쳤다는 말은 NONE이다
- GRADE: 문제를 다 풀었으니 확인해 달라
- HINT: 문제를 푸는 데 도움이 필요하다
- SOLVE: 풀이 과정이나 답을 알려 달라
- RETURN: 특정 물건을 다 썼으니 제자리에 치워 달라. items에 치울 물건만 넣는다
- CLEANUP: 물건을 정하지 않고, 공부를 마쳤거나 그만하겠으니 치워 달라
- NONE: 위에 없는 요청, 잡담, 뜻이 분명하지 않은 말, 하지 말라는 말
음성을 받아쓴 글이라 발음이 비슷한 다른 말로 적힐 수 있다. "지옥 해주세요", "디옥 해주세요"는 지우개 주세요,
"수학찍 주세요"는 수학책 주세요다. 발음이 분명히 비슷할 때만 고쳐 읽고, 아니면 NONE이다.
목록에 없는 물건(칠판지우개, 보드마카, 물 등)을 달라거나 치워 달라고 하면 NONE이다.
problem_number에는 학생이 말한 문항 번호를 숫자로만 넣고, 없으면 빈 문자열을 넣는다.
page에는 학생이 말한 책의 쪽 번호를 숫자로만 넣고("142쪽 5번"이면 142), 없으면 빈 문자열을 넣는다. "왼쪽", "오른쪽"은 쪽 번호가 아니다.
볼펜, 연필, 샤프처럼 쓰는 도구는 pen이고, 고무는 eraser, 문제집과 교과서는 math_book이다.
"다시", "또"가 붙어도 뜻은 같다. "펜 다시 주세요"는 FETCH, "볼펜 치워줘"는 RETURN, "다 치워줘"는 CLEANUP이다.
힌트나 풀이를 달라는 말에서는 문항 번호가 "한 번", "두 번", "삼번"처럼 잘못 적힐 수 있다. 1, 2, 3으로 바꾼다.
"한 번 더 말해 줘"처럼 횟수를 뜻하면 문항 번호가 아니며 NONE이다."""
SCHEMA = {
    'type': 'object', 'additionalProperties': False,
    'required': ['intent', 'items', 'problem_number', 'page'],
    'properties': {
        'intent': {'type': 'string', 'enum': [*INTENTS, *VERBS, 'NONE']},
        'items': {'type': 'array', 'items': {'type': 'string', 'enum': list(ITEMS)}},
        'problem_number': {'type': 'string'}, 'page': {'type': 'string'}}}


def to_sentences(intent, items, number, again=False, page=''):
    """LLM의 답을 (확인 질문, 명령 문장)으로 바꾼다. 명령이 아니면 None을 반환한다.

    물건 없는 가져오기와 물건별 정리도 명령이 아니다. 힌트·풀이에 문항 번호가 없으면 번호를 묻는 안내 음성 이름과
    번호 자리가 N인 명령 문장을 반환한다. again이면 가져오기 문장에 "다시"를 남겨 이미 가져온 물건도 가지러 가게 한다.
    page는 힌트·풀이에 말한 쪽 번호이고, 문장 앞에 "142쪽 "처럼 붙인다.
    """
    if intent not in SENTENCES or intent in VERBS and not items:
        return None
    place = f'{page}쪽 ' if page.isdigit() and intent in ('HINT', 'SOLVE') else ''
    if intent in ('HINT', 'SOLVE') and not number.isdigit():
        return 'number', place + SENTENCES[intent][1].format(number='N')
    names = ', '.join(NAMES[item] for item in dict.fromkeys(items)) + (' 다시' if again and intent == 'FETCH' else '')
    return tuple(place + text.format(number=number, items=names) for text in SENTENCES[intent])


class Guesser:
    """문장의 뜻을 LLM에 묻는 객체."""

    def __init__(self, model, timeout_seconds):
        """OpenAI 연결을 준비한다. 키나 라이브러리가 없으면 예외가 난다."""
        from openai import OpenAI
        self.client = OpenAI(timeout=timeout_seconds, max_retries=0)
        self.model = model

    def guess(self, text):
        """문장 하나를 보내 (확인 질문, 명령 문장)이나 None을 반환한다. 통신 오류는 예외로 알린다."""
        response = self.client.chat.completions.create(
            model=self.model, temperature=0, store=False,
            messages=[{'role': 'system', 'content': PROMPT}, {'role': 'user', 'content': text}],
            response_format={'type': 'json_schema', 'json_schema': {
                'name': 'command', 'strict': True, 'schema': SCHEMA}})
        answer = json.loads(response.choices[0].message.content)
        return to_sentences(answer['intent'], answer['items'], answer['problem_number'], bool(re.search('다시|또', text)), answer['page'])
