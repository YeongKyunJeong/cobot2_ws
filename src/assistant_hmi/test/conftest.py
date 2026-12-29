"""여러 시험이 함께 쓰는 준비물. 시험마다 고유한 데이터를 만들고, 끝나면 그 데이터만 지운다."""
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from assistant_hmi.concept_graph import read_graph, save_graph
from assistant_hmi.problems import read_problems
from assistant_hmi.records import connect
from assistant_hmi.server import create_app, load_yaml
from helpers import CONFIG, KEY, BreakableStore, add_student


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


@pytest.fixture(scope='module')
def course(store):
    """실제 개념과 문제를 시험용 교육과정으로 저장해 제공하고, 끝나면 그것만 지운다."""
    graph = {**read_graph(CONFIG.parent / 'concepts.yaml'), 'id': f'test-{uuid4()}'}
    rows = read_problems(CONFIG.parent / 'problems.yaml', graph)
    save_graph(store, graph, rows)
    yield graph, rows
    store._write(lambda tx: tx.run(
        'MATCH (n) WHERE any(k IN [n.curriculum_id, n.unit_id, n.concept_id, n.problem_id] '
        'WHERE k STARTS WITH $id) DETACH DELETE n', id=graph['id']).consume())


@pytest.fixture
def problems(course):
    """시험용 교육과정에 등록된 문제를 제공한다."""
    return course[1]


@pytest.fixture
def env(store, course):
    """단계가 빠른 시험용 서버를 켜고 (접속 도구, 저장소, 학생 번호)를 제공한다."""
    prefix = f'test-{uuid4()}-'
    breakable = BreakableStore(store)
    config = {**load_yaml('server.yaml'), 'save_retry_seconds': 0.02}
    for name in 'ab':
        add_student(store, prefix + name, name.upper())
    app = create_app(breakable, config, {**load_yaml('mock.yaml'), 'step_seconds': 0.03}, KEY,
                     *course)
    with TestClient(app, base_url='http://localhost') as client:
        yield client, breakable, prefix
        breakable.down = False
    with store.driver.session(database=store.database) as session:
        session.run('MATCH (u:Student) WHERE u.student_id STARTS WITH $p '
                    'OPTIONAL MATCH (u)-[:STARTED]->(s) OPTIONAL MATCH (s)-[:HAS_TASK]->(t) '
                    'OPTIONAL MATCH (t)-[:HAS_EVENT|HAS_RESULT]->(x) '
                    'OPTIONAL MATCH (s)-[:HAS_PROBLEM]->(b) '
                    'OPTIONAL MATCH (u)-[:SUBMITTED]->(a) OPTIONAL MATCH (a)-[:HAS_HINT]->(h) '
                    'DETACH DELETE u, s, t, x, b, a, h', p=prefix).consume()
