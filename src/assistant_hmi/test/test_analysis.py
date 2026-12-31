"""이해도와 판정, 난이도·날짜·이어진 개념의 반영, 최근 푼 쪽을 시험한다. DB는 쓰지 않는다."""
from datetime import date, timedelta

import pytest

from assistant_hmi.analysis import analyze

LIMITS = {'min_problems': 3, 'weak_rate': 0.5, 'practice_rate': 0.3, 'mastered_rate': 0.1,
          'mastered_problems': 5, 'mastered_days': 2, 'suspect_problems': 2,
          'accuracy_problems': [3, 5, 10], 'main_points': 5, 'cause_points': 3, 'side_points': 2,
          'right_difficulty': {'LOW': .8, 'MID': 1, 'HIGH': 1.2}, 'wrong_difficulty': {'LOW': 1.2, 'MID': 1, 'HIGH': .8},
          'day_slope': 0, 'oldest_weight': .4, 'link_share': .3, 'trend_days': 7}
# a → b → c → d 순서로 배우고, x는 a의 반대, y는 a와 함께 쓰는 개념이다.
EDGES = [{'from': a, 'to': b, 'kind': kind, 'reason': f'{a}{b}'} for a, b, kind in (
    ('a', 'b', 'PREREQUISITE_OF'), ('b', 'c', 'PREREQUISITE_OF'), ('c', 'd', 'PREREQUISITE_OF'),
    ('a', 'x', 'OPPOSITE_OF'), ('a', 'y', 'USED_WITH'))]
GRAPH = {'id': 'g', 'units': [{'id': 'u', 'name': '단원'}], 'edges': EDGES,
         'concepts': [{'id': key, 'name': key, 'unit': 'u'} for key in 'abcdxy']}


def problem(name, correct, *concepts, causes=(), day='2026-12-10', page='1', difficulty='', past=()):
    """DB에서 조회한 것과 같은 모양으로 문제 하나의 결과를 만든다."""
    return {'problem_id': name, 'page': page, 'number': '1', 'question': None, 'text': name,
            'correct': correct, 'concepts': ['g:' + key for key in concepts],
            'causes': ['g:' + key for key in causes], 'days': [day if correct else None],
            'solved_at': f'{day}T17:00:00+09:00', 'difficulty': difficulty, 'past': list(past)}


def solve(concept, right, wrong, days=2):
    """한 개념의 문제를 맞힌 수와 틀린 수만큼 만든다. 맞힌 날은 days일에 나눈다."""
    return [problem(f'{concept}{i}', i < right, concept, day=f'2026-12-{10 + i % days}')
            for i in range(right + wrong)]


def judge(*groups, **changes):
    """문제 묶음들을 분석해 개념별 결과를 반환한다. changes는 바꿀 기준이다."""
    rows = [row for group in groups for row in group]
    return {item['id']: item for item in analyze(GRAPH, rows, {**LIMITS, **changes})['concepts']}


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
    assert judge(solve('a', 5, 0), solve('b', 0, 9))['a']['score'] == 70    # 이어진 개념은 많아야 30만큼 낮춘다.


@pytest.mark.parametrize('right, wrong, level, score', [
    (9, 1, 'MASTERED', 97), (6, 4, 'GOOD', 88), (0, 9, 'PRACTICE', 70)])
def test_linked_concept_lowers_a_little(right, wrong, level, score):
    """이어진 개념이 더 약하면 차이의 30%만 낮춘다. 더 잘해도 올리지 않고, 두 칸 떨어진 개념은 세지 않는다."""
    found = judge(solve('a', 5, 0), solve('b', right, wrong))['a']
    assert (found['level'], found['score'], found['wrong']) == (level, score, 0)
    for other in 'cdxy':
        assert judge(solve('a', 5, 0), solve(other, right, wrong))['a']['score'] == 100
    assert judge(solve('a', 2, 3), solve('b', 9, 0))['a']['score'] == 40


@pytest.mark.parametrize('other, level', [('b', 'SUSPECT'), ('c', 'MORE'), ('x', 'MORE'), ('y', 'MORE')])
def test_few_problems_become_suspect_only_by_links(other, level):
    """문제가 부족하면 바로 이어진 개념의 약한 정도가 30% 이상일 때만 의심이다. 반대와 함께 씀은 세지 않는다."""
    assert judge(solve('a', 2, 0), solve(other, 7, 3))['a']['level'] == level
    assert judge(solve('a', 2, 0), solve(other, 8, 3))['a']['level'] == 'MORE'


def test_blame_goes_to_the_cause():
    """대표 개념 5점, 대표가 아닌 원인 3점, 나머지 2점으로 센다. 오답률은 원인인 문제만 센다."""
    rows = [problem(f'r{i}', True, 'a', 'c') for i in range(2)]
    found = judge(rows, [problem('w', False, 'a', 'c', causes=['c'])])
    assert (found['a']['score'], found['a']['wrong'], found['a']['rate']) == (83, 0, 0)       # 1 - 2/12
    assert (found['c']['score'], found['c']['wrong']) == (57, 1)                              # 1 - 3/7
    assert [item['direct'] for item in found['a']['evidence']] == [False]
    found = judge(rows, [problem('w', False, 'a', 'c')])                      # 원인을 모르면 대표 개념에서 틀린 것이다.
    assert (found['a']['score'], found['a']['wrong'], found['c']['wrong']) == (67, 1, 0)


def test_difficulty_never_punishes_a_challenge():
    """어려운 문제는 맞히면 더 크게, 틀리면 덜 센다. 난이도를 모르면 보통과 같다."""
    def score(right, wrong):
        """맞힌 문제와 틀린 문제의 난이도에 따른 이해도를 반환한다."""
        return judge([problem(f'r{i}', True, 'a', difficulty=right) for i in range(2)],
                     [problem(f'w{i}', False, 'a', difficulty=wrong) for i in range(2)])['a']['score']
    assert score('', '') == score('MID', 'MID') == 50
    assert score('MID', 'HIGH') > 50 > score('MID', 'LOW') and score('HIGH', 'MID') > 50 > score('LOW', 'MID')


def test_recent_answers_count_more_but_rest_changes_nothing():
    """최근 답을 더 크게 세고, 마지막으로 공부한 날부터 세므로 쉬기만 해서는 이해도가 바뀌지 않는다."""
    def score(shift, wrong_first):
        """한 달 간격으로 맞힌 것과 틀린 것의 순서를 바꿔 이해도를 구한다."""
        early, late = (str(date(2026, 10, 1) + timedelta(days=shift + gap)) for gap in (0, 30))
        return judge([problem(f'{i}', (i < 2) != wrong_first, 'a', day=early if i < 2 else late)
                      for i in range(4)], day_slope=.02)['a']['score']
    assert score(0, True) == 71 and score(0, False) == 29
    assert score(50, True) == 71


def test_change_uses_the_answers_of_that_day():
    """일주일 전의 답으로 다시 계산해 비교한다. 그 뒤에 다시 풀어 맞힌 문제는 그때 틀린 것으로 센다."""
    old = {'correct': False, 'solved_at': '2026-12-01T17:00:00+09:00', 'causes': []}
    rows = [problem('p', True, 'a', day='2026-12-10', past=[old]),
            *[problem(f'q{i}', True, 'a', day='2026-12-01') for i in range(2)]]
    found = judge(rows)['a']
    assert (found['score'], found['change']) == (89, 22)
    assert judge(solve('a', 3, 0))['a']['change'] is None        # 일주일 전에는 풀지 않았다.


def test_goal_is_reachable():
    """목표만큼 더 맞히면 정말 그 단계가 된다. 너무 멀거나 가장 높은 단계면 목표가 없다."""
    for right, wrong in ((1, 0), (2, 3), (6, 4), (8, 2), (4, 0)):
        goal = judge(solve('a', right, wrong))['a']['goal']
        if goal:
            more = [problem(f'new{i}', True, 'a', day='2026-12-20') for i in range(goal['count'])]
            assert judge(solve('a', right, wrong), more)['a']['level'] == goal['level'], (right, wrong)
    assert judge(solve('a', 2, 3))['a']['goal'] and judge(solve('a', 0, 30))['a']['goal'] is None
    assert judge(solve('a', 9, 0))['a']['goal'] is None


def test_shared_problem_and_cause_count_once():
    """함께 나온 문제는 이어진 개념에서 다시 세지 않고, 틀린 원인으로 짚은 개념은 함께 센다."""
    found = judge([problem(str(i), False, 'a', 'b') for i in range(3)])
    assert (found['a']['wrong'], found['a']['near'], found['b']['level']) == (3, None, 'WEAK')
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
