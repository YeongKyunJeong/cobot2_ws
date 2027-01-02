"""여러 시험이 함께 쓰는 값과 도구. 학생 웹의 요청과 시험용 계정을 흉내 낸다."""
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import pytest
from neo4j.exceptions import ServiceUnavailable

from assistant_hmi.accounts import hash_password
from assistant_hmi.textbook import save_grades

CONFIG = Path(__file__).parents[1] / 'config' / 'database.yaml'
SOCKET = 'ws://localhost/ws'
KEY = 'test-operator-key'
PASSWORD = '시험 비밀번호'
HASH = hash_password(PASSWORD)
OPERATOR = {'Authorization': 'Bearer ' + KEY}
NOW = datetime(2026, 12, 28, 14, 0, tzinfo=timezone.utc)
DONE = '다 풀었어요'


class BreakableStore:
    """진짜 저장소를 감싸고 down이 True인 동안 DB가 꺼진 것처럼 동작한다."""

    def __init__(self, store):
        """감쌀 저장소를 보관한다."""
        self.store = store
        self.down = False

    def __getattr__(self, name):
        """저장소의 기능을 부를 때 꺼짐 여부를 먼저 확인하는 함수를 반환한다."""
        function = getattr(self.store, name)

        def call(*args, **values):
            """꺼진 상태면 연결 오류를 내고, 아니면 원래 기능을 실행한다."""
            if self.down:
                raise ServiceUnavailable('시험용 DB 중단')
            return function(*args, **values)
        return call


def add_student(store, student, name):
    """시험용 계정을 만든다. 로그인 아이디와 학생 번호를 같게 해 찾기 쉽게 한다."""
    store._write(lambda tx: tx.run(
        'CREATE (:Student {student_id: $id, login_id: $id, name: $name, password_hash: $hash})',
        id=student, name=name, hash=HASH).consume())


def login(client, student):
    """시험용 학생으로 접속한다."""
    assert client.post('/api/login', json={
        'login_id': student, 'password': PASSWORD}).status_code == 200


def ask(client, text='3번 문제 풀이를 써 줘', request_id=None):
    """작업을 요청하고 HTTP 응답을 반환한다."""
    return client.post('/api/tasks', json={'request_id': request_id or str(uuid4()), 'text': text})


def wait(client, *phases, storage=None):
    """원하는 상태가 될 때까지 현재 상태를 확인하고 반환한다."""
    end = time.monotonic() + 8
    while time.monotonic() < end:
        view = client.get('/api/current').json()
        if view['phase'] in phases and (storage is None or view['storage'] == storage):
            return view
        time.sleep(0.01)
    pytest.fail(f'{phases} 상태가 되지 않음: {view}')


def reply(client, choice_id):
    """현재 질문이 나올 때까지 기다렸다가 답한다."""
    view = wait(client, 'WAITING_USER')
    url = f"/api/tasks/{view['task_id']}/answer"
    assert client.post(url, json={'prompt_id': view['prompt']['prompt_id'],
                                  'choice_id': choice_id}).status_code == 200


def solve(client, text='3번 문제 풀이를 써 줘'):
    """풀이를 요청하고 읽어 준 식이 맞다고 답한 뒤 작업 번호를 반환한다."""
    task = ask(client, text).json()['task_id']
    reply(client, 'confirm')
    return task


def begin(store, pre, task='t1', student='a', minutes=0):
    """학생의 세션과 풀이 요청을 하나 저장하고 작업 번호를 반환한다."""
    store.start_session(pre + 's-' + student, pre + student, 'math', NOW)
    store.save_request(pre + task, pre + 'req-' + task, pre + 's-' + student,
                       '3번 문제 풀이를 써 줘', 'TEXT', 'MOCK', NOW + timedelta(minutes=minutes))
    return pre + task


def grades(store, pre, name, *rows, page='', session='a', at=NOW):
    """(번호, 식, 결과) 문항들을 채점한 작업 하나를 저장하고 저장 함수에 넣은 상태를 반환한다."""
    task = begin(store, pre, name) if session == 'a' else None
    if not task:
        task = pre + name
        store.start_session(pre + 's-' + session, pre + 'a', 'math', NOW)
        store.save_request(task, pre + 'req-' + name, pre + 's-' + session, DONE, 'VOICE',
                           'MOCK', NOW)
    state = {'task_id': task, 'page': page, 'stamp': at, 'observation_id': str(uuid4()),
             'grades': [{'candidate_id': str(i), 'problem_number': number, 'problem_text': text,
                         'student_answer': '', 'student_work': [], 'grade_state': result,
                         'feedback': '', 'hint': '', 'concept_ids': ['no-such-concept'],
                         'cause_concept_ids': []}
                        for i, (number, text, result) in enumerate(rows)]}
    save_grades(store, state, 'test:', 3)
    return state
