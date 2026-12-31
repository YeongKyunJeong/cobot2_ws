"""문장으로 된 문제를 GPT-4o의 도움으로 푼다. ROS와 OCR 모델을 부르지 않는다.

책에 인쇄된 문제 글만 OpenAI로 보낸다. 사진과 학생이 쓴 글은 보내지 않는다. 같은 문제를 두 방법으로 따로 묻는다.
식 세우기는 GPT가 식만 세우고 계산은 우리 계산기가 하며, 직접 풀기는 GPT가 답까지 구한다. 두 답이 같을 때만 믿는다.
채점 환경에 라이브러리를 더 설치하지 않도록 표준 라이브러리로 통신한다. 키는 환경 변수 OPENAI_API_KEY로 받고, 채점 노드는 없으면 .env에서 찾는다.
"""
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from assistant_ai.equation import evaluate, gap, root
from assistant_ai.mistake import is_mistake, solve_mistake
from assistant_ai.written import match_values

URL = 'https://api.openai.com/v1/chat/completions'
READ = '사진에서 읽은 글이라 글자가 조금 틀릴 수 있다. 문맥에 맞게 읽는다.'
EQUATE = f"""너는 중학교 1학년 수학 문장 문제를 일차방정식으로 옮기는 도우미다. 계산은 하지 않는다. 아래 차례로 적는다.
- x_means: x가 무엇인지 단위와 함께 정한다. 문제에 'x라 할 때'가 있으면 그대로 따른다.
  없으면 다른 양을 모두 x로 나타내기 쉬운 것을 고른다. 꼭 물은 것이 아니어도 된다(예: 사탕의 수를 물어도 학생 수를 x로 놓는다).
- quantities: 식에 필요한 양을 하나씩 x로 나타낸다. 예: 소 x마리, 닭 (13-x)마리, 소의 다리 4x개, 닭의 다리 2(13-x)개
- equation: quantities를 적을 때 쓰지 않은 남은 조건으로 등식 한 개를 세운다. 예: 4x+2(13-x)=42
  x+(13-x)=13처럼 x에 무엇을 넣어도 참인 식은 안 된다. 숫자, x, + - × ÷ / ( ) = 만 쓰고 다른 문자는 쓰지 않는다.
  x가 분모에 들어가지 않게 쓴다. 분수가 x나 괄호 앞에 오면 (1/2)x처럼 괄호로 묶는다.
  단위를 맞춘다. 속력이 시속이면 분은 시간으로 고친다(30분은 1/2). 퍼센트는 분수나 소수로 고친다. 일의 양은 전체를 1로 놓는다.
  방정식 없이 수의 계산만 하면 되는 문제면 구하는 값을 x로 놓고 계산할 식을 그대로 쓴다. 예: 2/3의 역수와 -4의 곱은 x=(3/2)×(-4)
- answers: 문제가 마지막에 구하라고 한 것을 빠짐없이 차례로 넣는다. '각각'이나 '두 수를'처럼 여러 개를 물으면 모두 넣는다.
  name은 물은 것의 이름이다(예: 소). value는 그 값을 x로 나타낸 식이다(예: x, x+4, 13-x).
  물음이 (1), (2)로 나뉘어 있으면 마지막 물음의 것만 넣는다.
{READ}"""
ANSWER = f"""너는 중학교 1학년 수학 문제를 푸는 도우미다. steps에 풀이를 차근차근 쓰고, 구한 답을 문제의 조건에 넣어 검산한다.
answers에는 문제가 마지막에 구하라고 한 것을 빠짐없이 차례로 넣는다. '각각'이나 '두 수를'처럼 여러 개를 물으면 모두 넣는다.
name은 물은 것의 이름이다(예: 소). value에는 단위 없이 수만 쓴다(예: 8, -3, 1/2). 물음이 (1), (2)로 나뉘어 있으면 마지막 물음의 답만 넣는다.
{READ}"""
WRITE = f"""너는 중학교 1학년 수학에서 문장을 등식으로 옮기는 도우미다. 번호가 붙은 문장마다 thought에 어떤 양이 어떤 양과 같은지 짧게 적고,
equation에 문장의 뜻 그대로 등식 한 개를 쓴다. 계산해서 정리하지 않는다. 숫자, x, + - × ÷ / ( ) = 만 쓴다.
한 개의 가격이 x원인지, 여러 개의 가격이 x원인지 구분한다. 문장에 나온 큰 양에서 작은 양을 뺀 것이 차다. x를 분모에 쓰지 않는다.
{READ}"""
MOST_TOKENS = 1200  # 답의 최대 길이. GPT가 수를 끝없이 늘어놓을 때 60초까지 걸려서 끊는다. 보통 답은 600을 넘지 않는다
TEXT = {'type': 'string'}
VALUES = {'type': 'array', 'items': {'type': 'object', 'additionalProperties': False, 'required': ['name', 'value'], 'properties': {'name': TEXT, 'value': TEXT}}}
FIELDS = {EQUATE: {'x_means': TEXT, 'quantities': TEXT, 'equation': TEXT, 'answers': VALUES}, ANSWER: {'steps': TEXT, 'answers': VALUES},
          WRITE: {'equations': {'type': 'array', 'items': {'type': 'object', 'additionalProperties': False, 'required': ['thought', 'equation'],
                                                           'properties': {'thought': TEXT, 'equation': TEXT}}}}}
BROKEN = (ValueError, ZeroDivisionError, KeyError, IndexError, TypeError)  # 답이 약속한 모양이 아니거나 계산할 수 없을 때


def plain(text):
    """LLM이 쓴 식의 기호를 우리 계산기의 표기로 바꾼다."""
    return re.sub(r'\s', '', text).translate(str.maketrans({'*': '×', '·': '×', '−': '-', '–': '-', '{': '(', '}': ')', '[': '(', ']': ')'}))


def lift_letter(equation):
    """x가 분모에 있는 등식을 양변에 분모를 곱한 꼴로 바꾼다. 다른 꼴이면 그대로 둔다. 예: '40/(500-x)=0.1' → '40=(0.1)(500-x)'"""
    found = re.fullmatch(r'([^=]+)/\(([^()]*x[^()]*)\)=([^x]+)', equation) or re.fullmatch(r'([^=]+)/(x)=([^x]+)', equation)
    return f'{found[1]}=({found[3]})({found[2]})' if found else equation


def solve_equation(made):
    """식 세우기의 답 {equation, answers}를 계산해 [(이름, 값)]을 반환한다. 해가 하나로 정해지지 않으면 ValueError다."""
    gaps = [gap(lift_letter(one)) for one in re.split('[,;]', plain(made['equation'])) if one]
    roots = {root(one, 'x') for one in gaps if one}  # 'x+(13-x)=13'처럼 늘 참인 등식은 버린다
    if len(roots) != 1:
        raise ValueError('해가 하나가 아님')
    value = roots.pop()
    return [(one['name'], evaluate(plain(one['value']), {'x': value})) for one in made['answers']]


def find_key(path='.env'):
    """환경 변수나 실행한 폴더의 .env에 적힌 OPENAI_API_KEY를 반환한다. 없으면 빈 글이다.

    팀의 launch로 한 번에 켜면 .env를 읽지 않은 터미널이어서 환경 변수가 비어 있다. 키는 로그에 남기지 않는다.
    """
    if key := os.environ.get('OPENAI_API_KEY'):
        return key
    try:
        found = re.search(r'^\s*(?:export\s+)?OPENAI_API_KEY=["\']?([\w-]+)', Path(path).read_text(encoding='utf-8', errors='ignore'), re.M | re.A)
    except OSError:
        return ''
    return found[1] if found else ''


class Teller:
    """문장으로 된 문제의 답을 알려 주는 객체. 한 번 물은 문제는 다시 묻지 않는다."""

    def __init__(self, model, timeout_seconds, key=None, send=None):
        """키가 없으면 ValueError다. send는 시험에서 통신 대신 쓸 함수 (지시문, 글) → dict다."""
        self.model, self.timeout, self.key = model, timeout_seconds, key or os.environ.get('OPENAI_API_KEY', '')
        if not self.key and not send:
            raise ValueError('OPENAI_API_KEY가 없음')
        self.send = send or self.ask
        self.known = {}  # (지시문, 글): 답
        self.error = ''  # 마지막 통신 오류. 노드가 로그에 남기고 지운다

    def ask(self, prompt, text):
        """지시문과 글을 보내고 답을 dict로 반환한다. 잠깐 바쁘다는 답(429, 5xx)이면 한 번만 다시 보낸다."""
        body = {'model': self.model, 'temperature': 0, 'store': False, 'max_tokens': MOST_TOKENS,
                'messages': [{'role': 'system', 'content': prompt}, {'role': 'user', 'content': text}],
                'response_format': {'type': 'json_schema', 'json_schema': {'name': 'made', 'strict': True, 'schema': {
                    'type': 'object', 'additionalProperties': False, 'required': list(FIELDS[prompt]), 'properties': FIELDS[prompt]}}}}
        request = Request(URL, json.dumps(body).encode(), {'Content-Type': 'application/json', 'Authorization': f'Bearer {self.key}'})
        for again in (True, False):
            try:
                with urlopen(request, timeout=self.timeout) as reply:
                    return json.loads(json.load(reply)['choices'][0]['message']['content'])
            except HTTPError as error:
                if not again or error.code != 429 and error.code < 500:
                    raise
                time.sleep(1)

    def tell(self, *jobs):
        """(지시문, 글)마다 GPT에 한꺼번에 묻고 답 목록을 반환한다. 통신이 안 되거나 답이 깨졌으면 그 자리는 None이다."""
        def one(job):
            """하나를 묻는다. 오류가 나면 이유를 남기고 None을 반환한다. 다음 채점에서는 다시 묻는다."""
            if job not in self.known:
                try:
                    self.known[job] = self.send(*job)
                except (OSError, HTTPException, *BROKEN) as error:  # HTTPException은 답을 받다가 끊긴 것이다
                    self.error = f'{type(error).__name__}: {error}'
                    if isinstance(error, json.JSONDecodeError):  # 너무 길어 끊긴 답이다. 다시 물어도 같다
                        self.known[job] = None
                    return None
            return self.known[job]

        with ThreadPoolExecutor(len(jobs)) as pool:
            return list(pool.map(one, jobs))

    def solve(self, text):
        """문제 글의 답을 [(이름, 값)]으로 반환한다. 두 방법의 답이 다르거나 풀지 못했으면 None이다."""
        if is_mistake(text):  # GPT의 두 방법이 똑같이 틀리는 꼴이라 직접 계산한다
            try:
                return [('', evaluate(solve_mistake(text)[0]))]
            except BROKEN:
                return None
        equated, answered = self.tell((EQUATE, text), (ANSWER, text))
        try:
            first = solve_equation(equated)
            second = [(re.sub(r'\s', '', one['name']), evaluate(plain(one['value']))) for one in answered['answers']]
        except BROKEN:
            return None
        return first if first and len(first) == len(second) and match_values(second, first) else None  # '소 5, 닭 8'은 '소 8, 닭 5'와 다른 답이다

    def write(self, sentences):
        """문장마다 뜻이 같은 등식을 세워 목록으로 반환한다. 개수가 맞지 않거나 읽을 수 없는 식이 있으면 None이다."""
        told, = self.tell((WRITE, '\n'.join(f'{index}. {sentence}' for index, sentence in enumerate(sentences, 1))))
        try:
            made = [plain(one['equation']) for one in told['equations']]
            return made if len(made) == len(sentences) and all(gap(one) for one in made) else None
        except BROKEN:
            return None
