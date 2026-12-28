"""실행 중인 Neo4j에서 학습 기록의 저장·중복 방지·조회를 시험한다.

시험마다 고유한 접두사를 쓰고, 끝나면 그 접두사가 붙은 데이터만 지운다.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import pytest

from assistant_hmi.records import connect

CONFIG = Path(__file__).parents[1] / 'config' / 'database.yaml'
NOW = datetime(2026, 12, 28, 14, 0, tzinfo=timezone.utc)


@pytest.fixture(scope='module')
def store():
    """시험 전체에서 함께 쓸 DB 창구를 제공하고 끝나면 닫는다."""
    result = connect(CONFIG)
    result.ensure_schema()
    result.ensure_schema()  # 다시 시작해도 오류가 없어야 한다.
    yield result
    result.close()


@pytest.fixture
def pre(store):
    """시험용 접두사를 제공하고, 끝나면 해당 시험 데이터만 삭제한다."""
    prefix = f'test-{uuid4()}-'
    yield prefix
    with store.driver.session(database=store.database) as session:
        session.run('MATCH (s:StudySession)-[:HAS_PROBLEM]->(p) WHERE s.session_id STARTS WITH $p '
                    'DETACH DELETE p', p=prefix).consume()
        session.run('MATCH (n) WHERE any(k IN [n.student_id, n.session_id, n.task_id, '
                    'n.event_id, n.problem_id, n.attempt_id] WHERE k STARTS WITH $p) DETACH DELETE n',
                    p=prefix).consume()


def begin(store, pre, task='t1', student='a', minutes=0):
    """학생의 세션과 풀이 요청을 하나 저장하고 작업 번호를 반환한다."""
    store.start_session(pre + 's-' + student, pre + student, 'math', NOW)
    store.save_request(pre + task, pre + 'req-' + task, pre + 's-' + student,
                       '3번 문제 풀이를 써 줘', 'TEXT', 'MOCK', NOW + timedelta(minutes=minutes))
    return pre + task


def state(task, phase, seconds, **extra):
    """비교하기 쉬운 TaskState 형식의 dict를 반환한다."""
    return {'task_id': task, 'phase': phase, 'intent': 'SOLVE',
            'stamp': NOW + timedelta(seconds=seconds), **extra}


def test_timeline_and_repeated_state(store, pre):
    """반복된 소식은 한 번만 남고, 같은 단계로 돌아온 것은 새 이력으로 남는다."""
    task = begin(store, pre)
    assert store.save_state(state(task, 'OBSERVING', 1)) == 'SAVED'
    assert store.save_state(state(task, 'OBSERVING', 2)) == 'DUPLICATE'
    assert store.save_state(state(task, 'EXECUTING', 3)) == 'SAVED'
    assert store.save_state(state(task, 'OBSERVING', 4)) == 'SAVED'
    result = store.get_task(task)
    assert [e['phase'] for e in result['events']] == ['OBSERVING', 'EXECUTING', 'OBSERVING']
    assert result['request_text'] == '3번 문제 풀이를 써 줘'
    assert result['mode'] == 'MOCK'


def test_late_state_does_not_undo_completion(store, pre):
    """늦게 온 소식과 종료 뒤의 소식이 완료 상태를 되돌리지 않는다."""
    task = begin(store, pre)
    store.save_state(state(task, 'EXECUTING', 5))
    assert store.save_state(state(task, 'OBSERVING', 1)) == 'STALE'
    store.save_state(state(task, 'CANCELED', 6))
    assert store.save_state(state(task, 'EXECUTING', 7)) == 'STALE'
    assert store.get_task(task)['phase'] == 'CANCELED'


def test_blocked_task_can_continue(store, pre):
    """현장 확인이 필요한 보류는 종료가 아니므로 다음 상태를 받을 수 있다."""
    task = begin(store, pre)
    store.save_state(state(task, 'BLOCKED', 1, code='SAFETY_STOP'))
    assert store.save_state(state(task, 'OBSERVING', 2)) == 'SAVED'


def test_simultaneous_same_state(store, pre):
    """화면 두 개처럼 같은 소식을 동시에 보내도 이력은 하나다."""
    task = begin(store, pre)
    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(store.save_state, [state(task, 'SOLVING', 1)] * 8))
    assert sorted(results) == ['DUPLICATE'] * 7 + ['SAVED']
    assert len(store.get_task(task)['events']) == 1


def test_request_retry_and_new_request(store, pre):
    """재전송은 합쳐지고, 나중에 다시 요청한 같은 문제는 새 기록이 된다."""
    first = begin(store, pre)
    begin(store, pre)
    second = begin(store, pre, 't2', minutes=10)
    for task in (first, second):
        store.save_state(state(task, 'SOLVING', 1))
    assert [row['task_id'] for row in store.get_history(pre + 'a')] == [second, first]
    with pytest.raises(ValueError):
        store.save_request(first, pre + 'req-t1', pre + 's-a', '다른 요청', 'TEXT', 'MOCK', NOW)


def test_failed_check_never_stores_answer(store, pre):
    """검산에 실패하면 앞서 저장한 답까지 지우고 실패만 남긴다."""
    task = begin(store, pre)
    store.save_result(task, 'PASSED', '12', '3', '2x+3=11', '양변에서 3을 뺀다', 'x=4', ['2x=8', 'x=4'])
    store.save_result(task, 'PASSED', '12', '3', '2x+3=11', '양변에서 3을 뺀다', 'x=4', ['2x=8', 'x=4'])
    assert store.get_task(task)['answer'] == 'x=4'
    store.save_result(task, 'FAILED', '12', '3', '2x+3=11', '틀린 풀이', 'x=5', ['x=5'])
    result = store.get_task(task)
    assert result['check_state'] == 'FAILED'
    assert result['answer'] is result['explanation'] is result['board_lines'] is None


def test_solution_without_student_rolls_back(store, pre):
    """누구의 요청인지 모르면 풀이 결과도 저장하지 않는다."""
    store.save_state(state(pre + 't1', 'SOLVING', 1))
    with pytest.raises(ValueError):
        store.save_result(pre + 't1', 'PASSED', answer='x=4')
    assert store.get_task(pre + 't1')['check_state'] is None


def test_solved_problem_is_linked_once(store, pre):
    """풀이를 받은 교재 문제는 다시 저장해도 한 번만 연결된다."""
    task = begin(store, pre)
    for _ in range(2):
        store.save_result(task, 'PASSED', '12', '3', '2x+3=11', answer='x=4')
    assert store._read('MATCH (:Task {task_id: $id})-[r:ABOUT]->(p:Problem) '
                       'RETURN count(r) AS n, max(p.page) AS page', id=task) == [
                           {'n': 1, 'page': '12'}]


def test_students_are_separated(store, pre):
    """다른 학생의 기록은 보이지 않고 세션도 넘겨받을 수 없다."""
    for name in ('a', 'b'):
        store.save_state(state(begin(store, pre, 't-' + name, name), 'SOLVING', 1))
    assert [row['task_id'] for row in store.get_history(pre + 'a')] == [pre + 't-a']
    with pytest.raises(ValueError):
        store.start_session(pre + 's-a', pre + 'b', 'math', NOW)
    with pytest.raises(ValueError):
        store.save_state(state(pre + 't-a', 'EXECUTING', 2, session_id=pre + 's-b'))


def test_state_before_request(store, pre):
    """상태가 요청보다 먼저 도착해도 같은 작업으로 합쳐진다."""
    store.save_state(state(pre + 't1', 'INTERPRETING', 1, session_id=pre + 's-a'))
    task = begin(store, pre)
    result = store.get_task(task)
    assert result['phase'] == 'INTERPRETING' and result['request_text']
