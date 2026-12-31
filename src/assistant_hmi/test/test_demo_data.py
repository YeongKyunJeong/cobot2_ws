"""데모 기록이 저장 규칙에 맞고, 지울 때 실제 기록은 남는지 실제 Neo4j로 시험한다."""
from assistant_hmi.demo_data import KOREA, add, load_pages, remove
from assistant_hmi.server import load_yaml
from helpers import begin


def test_every_problem_uses_known_concepts():
    """개념 ID가 모두 있고, 피드백과 힌트가 다시 푼 답을 알려 주지 않는다."""
    units = {key: unit['id'] for unit in load_yaml('concepts.yaml')['units'] for key in unit['concepts']}
    used = set()
    for page in load_yaml('demo.yaml')['pages']:
        assert len(page['difficulty']) == len(page['problems']) and set(page['difficulty']) <= {'LOW', 'MID', 'HIGH'}
        for _, _, answer, concepts, *more in page['problems']:
            used.update(concepts)
            assert isinstance(answer, str)
            for extra in more:
                assert extra.get('cause', 'prime') in units and extra['feedback'] and extra['hint']
                if 'again' in extra:
                    assert extra['again'] not in extra['feedback'] + extra['hint']
    assert used <= set(units) and {units[key] for key in used} == set(units.values())


def test_two_months_and_same_problem_keeps_its_text():
    """두 달에 걸쳐 있고, 다시 푼 문제는 쪽수·번호와 내용이 처음과 같다."""
    pages, seen = load_pages(), {}
    assert 55 <= (pages[-1]['at'] - pages[0]['at']).days <= 65
    assert pages == sorted(pages, key=lambda page: page['at'])
    for page in pages:
        for number, text, *_ in page['problems']:
            assert seen.setdefault((page['page'], number), text) == text


def test_demo_pages_do_not_meet_the_mock_page():
    """모의 작업 관리자가 읽는 쪽과 겹치면 다른 문제가 하나로 합쳐지므로 쪽수가 달라야 한다."""
    assert load_yaml('mock.yaml')['page'] not in {str(page['page']) for page in load_yaml('demo.yaml')['pages']}


def test_adding_twice_and_removing_keeps_real_records(store, pre):
    """두 번 넣어도 늘지 않고, 지우면 데모만 사라진다."""
    begin(store, pre, 't1')
    pages = load_pages()[:2]
    student, login = pre + 'a', pre + 'login'
    try:
        for _ in range(2):
            add(store, student, login, pages, 'middle-1-1:')
            rows = store.get_attempts(student, 'MOCK')
            assert len(rows) == 22 and {row['help'] for row in rows} == {'', 'HINT'}
        # 시연용이므로 실제 실행의 기록과 실력 화면에도 나온다.
        assert len(store.get_attempts(student, 'REAL')) == 22 and store.get_problem_results(student, 'REAL')
        assert 'MID' in {row['difficulty'] for row in store.get_problem_results(student, 'REAL')}
        assert not any(row['task_id'].startswith('demo-') for row in store.list_tasks('REAL'))
        assert min(row['submitted_at'] for row in rows).astimezone(KOREA).strftime('%m%d') == '1028'
    finally:
        remove(store, login)
    assert store.get_attempts(student, 'MOCK') == []
    assert store._read('MATCH (t:Task {task_id: $id}) RETURN t.task_id AS id', id=pre + 't1')
