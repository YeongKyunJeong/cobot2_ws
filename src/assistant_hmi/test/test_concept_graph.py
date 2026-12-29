"""개념 그래프 파일의 검사와 Neo4j 반영을 시험한다. 시험용 교육과정만 만들고 지운다."""
from copy import deepcopy
from pathlib import Path
from uuid import uuid4

import pytest
import yaml

from assistant_hmi.concept_graph import read_graph, save_graph
from assistant_hmi.problems import read_problems
from assistant_hmi.records import connect

CONFIG = Path(__file__).parents[1] / 'config'
SMALL = {
    'curriculum_id': 'test', 'name': '시험', 'reviewed': False,
    'units': [{'id': 'u1', 'name': '단원 1', 'concepts': {'a': '가', 'b': '나'}},
              {'id': 'u2', 'name': '단원 2', 'concepts': {'c': '다'}}],
    'relations': {'PREREQUISITE_OF': [['a', 'b', '이유 1'], ['b', 'c', '이유 2']],
                  'CONFUSED_WITH': [['a', 'c', '이유 3']]},
}


@pytest.fixture
def load(tmp_path):
    """dict를 임시 YAML로 저장한 뒤 read_graph로 읽는 함수를 제공한다."""
    def run(source):
        """원본 dict를 파일로 거쳐 검사한 결과를 반환한다."""
        path = tmp_path / 'graph.yaml'
        path.write_text(yaml.safe_dump(source, allow_unicode=True), encoding='utf-8')
        return read_graph(path)
    return run


@pytest.fixture
def store():
    """DB 창구를 제공하고, 끝나면 시험용 교육과정과 문제만 지운다."""
    result = connect(CONFIG / 'database.yaml')
    result.ensure_schema()
    result.test_id = f'test-{uuid4()}'
    yield result
    result._write(lambda tx: tx.run(
        'MATCH (n) WHERE any(k IN [n.curriculum_id, n.unit_id, n.concept_id, n.problem_id] '
        'WHERE k STARTS WITH $id) DETACH DELETE n', id=result.test_id).consume())
    result.close()


def saved(store):
    """DB에 있는 시험용 개념 이름과 관계를 비교하기 쉬운 형태로 반환한다."""
    nodes = store._read('MATCH (:Curriculum {curriculum_id: $id})-[:HAS_UNIT]->(u)'
                        '-[:HAS_CONCEPT]->(k) RETURN u.name AS unit, k.name AS name',
                        id=store.test_id)
    edges = store._read('MATCH (a:Concept)-[r]->(b:Concept) WHERE a.concept_id STARTS WITH $id '
                        'RETURN a.name AS a, type(r) AS kind, b.name AS b, r.reason AS reason',
                        id=store.test_id)
    return (sorted((n['unit'], n['name']) for n in nodes),
            sorted((e['a'], e['kind'], e['b'], e['reason']) for e in edges))


def test_project_files_cover_every_concept():
    """실제로 쓸 개념과 문제 파일이 검사를 통과하고, 모든 개념에 문제가 하나 이상 있다."""
    graph = read_graph(CONFIG / 'concepts.yaml')
    problems = read_problems(CONFIG / 'problems.yaml', graph)
    used = {concept for problem in problems.values() for concept in problem['concepts']}
    assert used == {concept['id'] for concept in graph['concepts']}


def test_problems_follow_file(store, load, tmp_path):
    """파일에서 뺀 문제는 지우되 학생이 답을 낸 문제는 남기고, 잘못된 정답은 거절한다."""
    graph = load({**deepcopy(SMALL), 'curriculum_id': store.test_id})
    path = tmp_path / 'problems.yaml'

    def read(*names, answer='1'):
        """이름만 다른 시험용 문제를 파일로 거쳐 읽는다."""
        path.write_text(yaml.safe_dump([
            {'id': name, 'question': 'q', 'text': name, 'answer': answer, 'concepts': ['a'],
             'solution': 's'} for name in names]), encoding='utf-8')
        return read_problems(path, graph)

    save_graph(store, graph, read('p1', 'p2', 'p3'))
    store._write(lambda tx: tx.run(
        'MATCH (p:Problem {problem_id: $id + ":p1"}) '
        'CREATE (:Attempt {problem_id: $id + "-attempt"})-[:ON]->(p)', id=store.test_id).consume())
    save_graph(store, graph, read('p3'))
    left = store._read('MATCH (p:Problem)-[:TESTS]->(k) WHERE p.problem_id STARTS WITH $id '
                       'RETURN p.text AS text, k.name AS name', id=store.test_id)
    assert sorted((row['text'], row['name']) for row in left) == [('p1', '가'), ('p3', '가')]
    with pytest.raises(ValueError, match='채점할 수 없습니다'):
        read('p1', answer='1 +')


@pytest.mark.parametrize('kind, row, message', [
    ('PREREQUISITE_OF', ['c', 'a', '이유'], '돌고'),
    ('PREREQUISITE_OF', ['a', 'zz', '이유'], '개념을 확인'),
    ('CONFUSED_WITH', ['c', 'a', '이유'], '두 번'),
    ('CONFUSED_WITH', ['a', 'b', ''], '이유가'),
    ('TYPO', ['a', 'b', '이유'], '알 수 없는'),
])
def test_wrong_relation_is_rejected(load, kind, row, message):
    """잘못 적은 관계는 저장하기 전에 알려준다."""
    source = deepcopy(SMALL)
    source['relations'].setdefault(kind, []).append(row)
    with pytest.raises(ValueError, match=message):
        load(source)


def test_isolated_concept_is_rejected(load):
    """어디에도 이어지지 않은 개념을 찾아낸다."""
    source = deepcopy(SMALL)
    source['units'][1]['concepts']['d'] = '라'
    with pytest.raises(ValueError, match='아무 관계도'):
        load(source)


def test_database_matches_file(store, load):
    """다시 저장해도 늘지 않고, 고치거나 뺀 내용이 DB에도 그대로 반영된다."""
    source = {**deepcopy(SMALL), 'curriculum_id': store.test_id}
    save_graph(store, load(source), {})
    first = saved(store)
    save_graph(store, load(source), {})
    assert saved(store) == first
    assert len(first[0]) == 3 and len(first[1]) == 3

    source['units'] = [{'id': 'u1', 'name': '새 이름', 'concepts': {'a': '가', 'c': '다'}}]
    source['relations'] = {'USED_WITH': [['a', 'c', '새 이유']]}
    save_graph(store, load(source), {})
    assert saved(store) == ([('새 이름', '가'), ('새 이름', '다')],
                            [('가', 'USED_WITH', '다', '새 이유')])


def test_concept_with_problem_is_kept(store, load):
    """문제가 연결된 개념을 파일에서 빼면 아무것도 바꾸지 않고 멈춘다."""
    source = {**deepcopy(SMALL), 'curriculum_id': store.test_id}
    save_graph(store, load(source), {})
    before = saved(store)
    store._write(lambda tx: tx.run(
        'MATCH (k:Concept {concept_id: $id + ":b"}) '
        'CREATE (:Problem {problem_id: $id})-[:USES]->(k)', id=store.test_id).consume())
    source['units'][0]['concepts'] = {'a': '가'}
    source['relations'] = {'USED_WITH': [['a', 'c', '이유']]}
    with pytest.raises(ValueError, match='지울 수 없습니다'):
        save_graph(store, load(source), {})
    assert saved(store) == before
