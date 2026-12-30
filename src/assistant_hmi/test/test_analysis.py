"""오답률에 따른 판정, 이어진 개념의 반영, 최근 푼 쪽을 시험한다. DB는 쓰지 않는다."""
import pytest

from assistant_hmi.analysis import analyze

LIMITS = {'min_problems': 3, 'weak_rate': 0.5, 'practice_rate': 0.3, 'mastered_rate': 0.1,
          'mastered_problems': 5, 'mastered_days': 2, 'suspect_problems': 2,
          'accuracy_problems': [3, 5, 10]}
# a → b → c → d 순서로 배우고, x는 a의 반대, y는 a와 함께 쓰는 개념이다.
EDGES = [{'from': a, 'to': b, 'kind': kind, 'reason': f'{a}{b}'} for a, b, kind in (
    ('a', 'b', 'PREREQUISITE_OF'), ('b', 'c', 'PREREQUISITE_OF'), ('c', 'd', 'PREREQUISITE_OF'),
    ('a', 'x', 'OPPOSITE_OF'), ('a', 'y', 'USED_WITH'))]
GRAPH = {'id': 'g', 'units': [{'id': 'u', 'name': '단원'}], 'edges': EDGES,
         'concepts': [{'id': key, 'name': key, 'unit': 'u'} for key in 'abcdxy']}


def problem(name, correct, *concepts, causes=(), day='2026-12-10', page='1'):
    """DB에서 조회한 것과 같은 모양으로 문제 하나의 결과를 만든다."""
    return {'problem_id': name, 'page': page, 'number': '1', 'question': None, 'text': name,
            'correct': correct, 'concepts': ['g:' + key for key in concepts],
            'causes': ['g:' + key for key in causes], 'days': [day if correct else None],
            'solved_at': f'{day}T17:00:00+09:00'}


def solve(concept, right, wrong, days=2):
    """한 개념의 문제를 맞힌 수와 틀린 수만큼 만든다. 맞힌 날은 days일에 나눈다."""
    return [problem(f'{concept}{i}', i < right, concept, day=f'2026-12-{10 + i % days}')
            for i in range(right + wrong)]


def judge(*groups):
    """문제 묶음들을 분석해 개념별 결과를 반환한다."""
    rows = [row for group in groups for row in group]
    return {item['id']: item for item in analyze(GRAPH, rows, LIMITS)['concepts']}


@pytest.mark.parametrize('right, wrong, days, level, reason', [
    (0, 0, 1, 'MORE', 'count'), (2, 0, 1, 'MORE', 'count'), (0, 1, 1, 'MORE', 'count'),
    (1, 1, 1, 'SUSPECT', 'own'), (0, 2, 1, 'SUSPECT', 'own'),
    (0, 3, 1, 'WEAK', 'own'), (5, 5, 2, 'WEAK', 'own'), (6, 5, 2, 'PRACTICE', 'own'),
    (7, 3, 2, 'PRACTICE', 'own'), (8, 3, 2, 'GOOD', 'own'), (8, 1, 2, 'GOOD', 'own'),
    (9, 1, 2, 'MASTERED', 'own'), (5, 0, 2, 'MASTERED', 'own'), (5, 0, 1, 'GOOD', 'days'),
    (4, 0, 2, 'GOOD', 'count')])
def test_own_rate(right, wrong, days, level, reason):
    """이 개념의 오답률이 50% 이상이면 취약, 30% 이상이면 연습 필요, 10% 이하면 숙달이다."""
    found = judge(solve('a', right, wrong, days))['a']
    assert (found['level'], found['reason']) == (level, reason)


@pytest.mark.parametrize('right, wrong, days, score', [
    (2, 0, 1, None), (0, 2, 1, None), (0, 3, 1, 0), (5, 5, 2, 50), (6, 5, 2, 55), (7, 3, 2, 70),
    (8, 3, 2, 73), (8, 1, 2, 89), (9, 1, 2, 90), (5, 0, 2, 100), (5, 0, 1, 89), (3, 0, 1, 89)])
def test_score(right, wrong, days, score):
    """맞힌 비율이 점수이고, 문제가 부족하면 점수가 없다. 숙달이 아니면 다 맞혀도 89점까지다."""
    assert judge(solve('a', right, wrong, days))['a']['score'] == score


def test_score_never_contradicts_level():
    """어떤 결과가 나와도 점수의 순서와 판정의 순서가 뒤바뀌지 않는다."""
    bands = {'WEAK': (0, 50), 'PRACTICE': (51, 70), 'GOOD': (71, 89), 'MASTERED': (90, 100)}
    for right in range(13):
        for wrong in range(13 - right):
            for other in ((5, 0), (7, 3), (0, 9)):
                item = judge(solve('a', right, wrong), solve('b', *other))['a']
                if item['score'] is not None:
                    low, high = bands[item['level']]
                    assert low <= item['score'] <= high, (right, wrong, other)
    assert judge(solve('a', 5, 0), solve('b', 0, 9))['a']['score'] == 70


@pytest.mark.parametrize('right, wrong, near, far', [
    (1, 1, 'MASTERED', 'MASTERED'), (8, 2, 'MASTERED', 'MASTERED'), (7, 3, 'GOOD', 'MASTERED'),
    (5, 5, 'PRACTICE', 'GOOD'), (0, 9, 'PRACTICE', 'GOOD')])
def test_linked_rate_is_weaker_when_farther(right, wrong, near, far):
    """다 맞힌 개념은 이어진 개념을 많이 틀려도 취약이 되지 않고, 멀수록 약하게 반영한다."""
    found = judge(solve('a', 5, 0), solve('b', right, wrong))['a']
    assert (found['level'], found['near']['wrong']) == (near, wrong)
    found = judge(solve('a', 5, 0), solve('c', right, wrong))['a']
    assert (found['level'], found['far']['wrong']) == (far, wrong)
    assert judge(solve('a', 5, 0), solve('d', right, wrong))['a']['level'] == 'MASTERED'


@pytest.mark.parametrize('other, level', [
    ('b', 'SUSPECT'), ('c', 'SUSPECT'), ('d', 'MORE'), ('x', 'MORE'), ('y', 'MORE')])
def test_few_problems_become_suspect_only_by_links(other, level):
    """문제가 부족하면 이어진 개념의 오답률이 30% 이상일 때만 의심이다. 반대와 함께 씀은 세지 않는다."""
    assert judge(solve('a', 2, 0), solve(other, 7, 3))['a']['level'] == level
    assert judge(solve('a', 2, 0), solve(other, 8, 3))['a']['level'] == 'MORE'


def test_shared_problem_and_cause_count_once():
    """함께 나온 문제는 이어진 개념에서 다시 세지 않고, 틀린 원인으로 짚은 개념은 함께 센다."""
    found = judge([problem(str(i), False, 'a', 'b') for i in range(3)])
    assert (found['a']['wrong'], found['a']['near']['tried'], found['b']['level']) == (3, 0, 'WEAK')
    found = judge([problem('p', False, 'b', causes=['a'])])['a']
    assert (found['tried'], found['wrong'], found['evidence'][0]['cause']) == (1, 1, True)


@pytest.mark.parametrize('count, accuracy', [(0, 0), (2, 0), (3, 1), (4, 1), (5, 2), (9, 2), (10, 3)])
def test_accuracy_grows_with_problems(count, accuracy):
    """분석 정확도는 이 개념을 푼 문제 수로만 정한다."""
    assert judge(solve('a', count, 0))['a']['accuracy'] == accuracy


def test_problem_without_concept_is_reported():
    """개념을 모르는 문제는 푼 문제에만 세고 어느 개념도 판정하지 않는다."""
    result = analyze(GRAPH, [problem('p', False)], LIMITS)
    assert (result['tried_count'], result['unknown_count'], result['units']) == (1, 1, [])
    assert {item['level'] for item in result['concepts']} == {'MORE'} and result['focus'] == ''


def test_focus_and_what_to_see_first():
    """지금 볼 개념은 풀어 본 것 중 가장 급한 하나이고, 먼저 볼 것은 양호하지 않은 선행 개념이다."""
    result = analyze(GRAPH, solve('b', 0, 3) + solve('c', 2, 1), LIMITS)
    found = {item['id']: item for item in result['concepts']}
    assert result['focus'] == 'b' and found['a']['level'] == 'SUSPECT'
    assert found['b']['before'] == [{'id': 'a', 'reason': 'ab'}]
    assert analyze(GRAPH, solve('b', 5, 0), LIMITS)['focus'] == ''
    assert [item['before'] for item in judge(solve('b', 5, 0)).values() if item['id'] == 'c'] == [[]]


def test_recent_pages():
    """최근에 푼 쪽이 먼저 나오고, 같은 날 같은 쪽의 문제와 개념을 한 번씩만 묶는다."""
    rows = [problem('1', True, 'a', day='2026-12-10', page='3'),
            problem('2', False, 'a', 'b', day='2026-12-12', page='5'),
            problem('3', True, 'a', day='2026-12-12', page='5'),
            problem('4', True, 'b', day='2026-12-12', page=None)]
    assert [(p['day'][-2:], p['page'], p['tried'], p['wrong'], p['concepts'])
            for p in analyze(GRAPH, rows, LIMITS)['recent']] == [
        ('12', '5', 2, 1, ['a', 'b']), ('12', None, 1, 0, ['b']), ('10', '3', 1, 0, ['a'])]
