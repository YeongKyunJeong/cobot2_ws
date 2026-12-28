"""데모 기록이 저장 규칙에 맞고, 지울 때 실제 기록은 남는지 실제 Neo4j로 시험한다."""
from assistant_hmi.demo_data import KOREA, add, load_pages, remove
from assistant_hmi.server import load_yaml
from test_records import NOW, begin, pre, store  # noqa: F401


def test_every_problem_uses_known_concepts():
    """개념 ID가 모두 있고, 피드백과 힌트가 다시 푼 답을 알려 주지 않는다."""
    units = {key: unit['id'] for unit in load_yaml('concepts.yaml')['units'] for key in unit['concepts']}
    used = set()
    for page in load_yaml('demo.yaml')['pages']:
        for _, _, answer, concepts, *more in page['problems']:
            used.update(concepts)
            assert isinstance(answer, str)
            for extra in more:
                assert extra.get('cause', 'prime') in units and extra['feedback'] and extra['hint']
                if 'again' in extra:
                    assert extra['again'] not in extra['feedback'] + extra['hint']
    assert used <= set(units) and {units[key] for key in used} == set(units.values())


def test_adding_twice_and_removing_keeps_real_records(store, pre):  # noqa: F811
    """두 번 넣어도 늘지 않고, 지우면 데모만 사라진다."""
    begin(store, pre, 't1')
    pages = load_pages()[:2]
    student, login = pre + 'a', pre + 'login'
    try:
        for _ in range(2):
            add(store, student, login, pages, 'middle-1-1:')
            rows = store.get_attempts(student)
            assert len(rows) == 22 and {row['help'] for row in rows} == {'', 'HINT'}
        assert min(row['submitted_at'] for row in rows).astimezone(KOREA).day == 14
    finally:
        remove(store, login)
    assert store.get_attempts(student) == []
    assert store._read('MATCH (t:Task {task_id: $id}) RETURN t.task_id AS id', id=pre + 't1')
