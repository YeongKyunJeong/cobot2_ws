"""학생이 스스로 낸 답과 개념 관계를 모아 개념마다 이해도를 계산하고 판정한다.

입력은 개념 그래프와 DB에서 조회한 문제별 결과다. 출력은 개념별 이해도·판정·까닭·다음 목표, 지금 볼 개념
하나, 최근 푼 쪽, 단원별 오답률이다. DB나 로봇에는 접근하지 않고 AI도 쓰지 않는다.

문제 하나의 무게 = 관련 점수 × 난이도 × 날짜. 약한 정도 = 틀린 문제의 무게 합 ÷ 푼 문제 전체의 무게 합이고
이해도는 100 × (1 - 약한 정도)다. 값은 config/analysis.yaml에 있다.
"""
from datetime import date, timedelta

# 화면에서 먼저 볼 순서. 취약, 연습 필요, 의심, 더 풀어 보기, 양호, 숙달이다.
LEVELS = ('WEAK', 'PRACTICE', 'SUSPECT', 'MORE', 'GOOD', 'MASTERED')
STEPS = ('WEAK', 'PRACTICE', 'GOOD', 'MASTERED')    # 이해도가 오르는 순서
# 이어진 개념으로 세는 관계. 반대와 함께 씀은 틀린 원인으로 보기 어려워 뺀다.
LINKED = ('PREREQUISITE_OF', 'CONFUSED_WITH', 'SAME_PRINCIPLE')
GOAL_LIMIT = 5     # 다음 단계까지 이보다 많이 맞혀야 하면 목표로 보이지 않는다.


def analyze(graph, results, limits):
    """개념별 판정과 최근 푼 쪽을 반환한다. results는 get_problem_results의 결과다."""
    concepts = [concept['id'] for concept in graph['concepts']]
    prefix = graph['id'] + ':'

    def known(ids):
        """DB의 개념 ID 중 현재 그래프에 있는 것만 짧은 ID로 반환한다."""
        return [key for key in (item.removeprefix(prefix) for item in ids) if key in concepts]

    near = _neighbors(concepts, graph['edges'])
    last = max((_day(row) for row in results), default=date.min)
    solved = _weigh(concepts, results, known, last, limits)
    before = {}
    if results:     # 마지막으로 공부한 날에서 trend_days일 전까지의 답만으로 다시 계산한다.
        then = last - timedelta(days=limits['trend_days'])
        past = [row for row in (_as_of(row, then) for row in results) if row]
        old = _weigh(concepts, past, known, then, limits)
        before = {key: _judge(old, near[key], key, limits)['score'] for key in concepts}
    units = {unit['id']: unit['name'] for unit in graph['units']}
    judged = []
    for concept in graph['concepts']:
        key = concept['id']
        found = _judge(solved, near[key], key, limits)
        was, now = before.get(key), found['score']
        judged.append({
            'id': key, 'name': concept['name'], 'unit': units[concept['unit']], **found,
            'change': now - was if None not in (was, now) else None,
            'goal': _goal(solved, near[key], key, found['level'], limits),
            'accuracy': sum(found['tried'] >= count for count in limits['accuracy_problems']),
            'evidence': sorted(({**{name: row[name] for name in ('problem_id', 'page', 'number', 'question', 'text')},
                                 'cause': item['cause'], 'direct': item['direct'], 'hard': item['hard']}
                                for row, item in ((item['row'], item) for item in solved[key].values())
                                if not item['correct']), key=lambda item: (not item['cause'], not item['direct']))})
    # 정렬해도 순서가 같으면 교재에서 먼저 나오는 개념이 앞에 남는다.
    judged.sort(key=lambda item: (LEVELS.index(item['level']), not item['tried'],
                                  item['score'] if item['score'] is not None else 0, -item['wrong']))
    _add_before(judged, graph['edges'])
    answers = [(known(row['concepts']), row['correct']) for row in results]
    return {'limits': limits, 'tried_count': len(results), 'concepts': judged,
            'focus': _focus(judged), 'recent': _recent(results, known),
            'unknown_count': sum(not names for names, _ in answers),
            'shelves': [{'name': unit['name'], 'concepts': [
                item['id'] for item in graph['concepts'] if item['unit'] == unit['id']]}
                for unit in graph['units']],
            'units': _unit_rates(graph, answers), 'edges': graph['edges']}


def _day(row):
    """문제를 푼 한국 날짜를 반환한다."""
    return date.fromisoformat(row['solved_at'][:10])


def _as_of(row, day):
    """day까지 낸 답 중 마지막 것으로 바꾼 결과를 반환한다. 그때까지 풀지 않았으면 None이다."""
    if _day(row) <= day:
        return row
    past = max((old for old in row.get('past', ()) if _day(old) <= day), key=lambda old: old['solved_at'], default=None)
    return past and {**row, **past, 'days': [text for text in row['days'] if text and date.fromisoformat(text) <= day]}


def _weigh(concepts, results, known, last, limits):
    """개념마다 관련된 문제의 결과와 무게를 {개념: {문제 번호: 값}}으로 모은다.

    맞힌 문제는 대표 개념(첫 번째)을 가장 크게 센다. 틀린 문제는 AI가 짚은 원인 개념을 크게 세고 나머지는
    작게 센다. 원인을 모르면 대표 개념을 원인으로 본다. 대표가 아닌 원인은 맞혔을 때 받는 점수도 작으므로
    대표보다 작게 센다. direct는 이 개념 때문에 틀렸는지이며, 화면의 오답률은 이것만 센다.
    """
    solved = {key: {} for key in concepts}
    for row in results:
        names, causes = known(row['concepts']), known(row['causes'])
        blamed = names[:1] if row['correct'] else causes or names[:1]
        kind = row.get('difficulty') or 'MID'
        ago = (last - _day(row)).days
        shared = (limits['right_difficulty' if row['correct'] else 'wrong_difficulty'][kind]
                  * max(limits['oldest_weight'], 1 - limits['day_slope'] * ago))
        for key in {*names, *causes}:
            points = 'side_points' if key not in blamed else 'main_points' if key in names[:1] else 'cause_points'
            solved[key][row['problem_id']] = {
                'row': row, 'correct': row['correct'], 'cause': key in causes,
                'direct': not row['correct'] and key in blamed, 'hard': kind == 'HIGH',
                'weight': limits[points] * shared}
    return solved


def _neighbors(keys, edges):
    """개념마다 관계도에서 한 칸 떨어진 개념들을 반환한다."""
    near = {key: set() for key in keys}
    for edge in edges:
        if edge['kind'] in LINKED:
            near[edge['from']].add(edge['to'])
            near[edge['to']].add(edge['from'])
    return near


def _weakness(items, limits):
    """약한 정도(0~1)를 반환한다. 문제가 min_problems보다 적으면 None이다."""
    if len(items) < limits['min_problems']:
        return None
    return sum(item['weight'] for item in items if not item['correct']) / sum(item['weight'] for item in items)


def _judge(solved, near, key, limits, extra=0):
    """개념 하나의 푼 수, 오답률, 이해도, 판정과 그 까닭(own, near, count, days)을 반환한다.

    바로 이어진 개념이 더 약하면 그 차이의 link_share만큼만 이해도를 낮춘다. 더 잘해도 올리지는 않는다.
    extra는 다음 목표를 찾을 때 앞으로 맞혔다고 가정하는, 이 개념이 대표인 보통 문제의 수다.
    """
    own = solved[key]
    items = [*own.values(), *[{'correct': True, 'weight': limits['main_points'], 'direct': False}] * extra]
    linked = {problem: item for other in near for problem, item in solved[other].items() if problem not in own}
    around = _weakness(list(linked.values()), limits)
    tried, wrong = len(items), sum(item['direct'] for item in items)
    result = {'tried': tried, 'wrong': wrong, 'rate': wrong / tried if tried >= limits['min_problems'] else None,
              'near': around, 'score': None}
    alone = _weakness(items, limits)
    if alone is None:
        if (around or 0) >= limits['practice_rate']:
            return {**result, 'level': 'SUSPECT', 'reason': 'near'}
        half = tried >= limits['suspect_problems'] and wrong / tried >= limits['weak_rate']
        return {**result, 'level': 'SUSPECT' if half else 'MORE', 'reason': 'own' if half else 'count'}
    weak = alone + limits['link_share'] * max(0, (around or 0) - alone)
    level = _level(weak, limits)
    reason = 'own' if level == _level(alone, limits) else 'near'
    days = len({day for item in own.values() if item['correct'] for day in item['row']['days'] if day}) + bool(extra)
    if level == 'MASTERED' and (tried < limits['mastered_problems'] or days < limits['mastered_days']):
        level, reason = 'GOOD', 'count' if tried < limits['mastered_problems'] else 'days'
    return {**result, 'level': level, 'reason': reason, 'score': _score(weak, level, limits)}


def _level(weak, limits):
    """약한 정도를 네 단계로 나눈다."""
    return next((level for level, rate in (('WEAK', 'weak_rate'), ('PRACTICE', 'practice_rate'))
                 if weak >= limits[rate] - 1e-9), 'GOOD' if weak > limits['mastered_rate'] + 1e-9 else 'MASTERED')


def _score(weak, level, limits):
    """약한 정도를 100점 만점의 이해도로 바꾼다. 단계마다 정해진 범위 안에 두어 이름과 어긋나 보이지 않게 한다."""
    low, middle, high = (round(100 * (1 - limits[name])) for name in ('weak_rate', 'practice_rate', 'mastered_rate'))
    least, most = {'WEAK': (0, low), 'PRACTICE': (low + 1, middle), 'GOOD': (middle + 1, high - 1),
                   'MASTERED': (high, 100)}[level]
    return min(max(round(100 * (1 - weak)), least), most)


def _goal(solved, near, key, level, limits):
    """다음 단계가 되려면 몇 문제를 더 맞히면 되는지 {count, level}로 반환한다. 너무 멀거나 숙달이면 None이다."""
    for count in range(1, GOAL_LIMIT + 1):
        next_level = _judge(solved, near, key, limits, count)['level']
        if next_level in STEPS and (level not in STEPS or STEPS.index(next_level) > STEPS.index(level)):
            return {'count': count, 'level': next_level}
    return None


def _add_before(judged, edges):
    """개념마다 아직 양호하지 않은 선행 개념을 급한 순서로 before에 넣는다."""
    order = {item['id']: number for number, item in enumerate(judged)}
    unsure = {item['id'] for item in judged if item['level'] not in ('GOOD', 'MASTERED')}
    for item in judged:
        found = [edge for edge in edges if edge['kind'] == 'PREREQUISITE_OF'
                 and edge['to'] == item['id'] and edge['from'] in unsure]
        item['before'] = [{'id': edge['from'], 'reason': edge['reason']}
                          for edge in sorted(found, key=lambda edge: order[edge['from']])]


def _focus(judged):
    """풀어 본 개념 중 지금 볼 하나의 ID를 반환한다. 모두 양호 이상이면 빈 문자열이다."""
    return next((item['id'] for item in judged
                 if item['tried'] and item['level'] not in ('GOOD', 'MASTERED')), '')


def _recent(results, known, limit=6):
    """최근에 푼 쪽부터 날짜, 푼 수, 틀린 수, 나온 개념을 반환한다. 쪽수를 모르면 그날의 문제로 묶는다."""
    pages = {}
    for row in sorted(results, key=lambda row: row['solved_at'], reverse=True):
        day = row['solved_at'][:10]
        page = pages.setdefault((day, row['page']), {
            'day': day, 'page': row['page'], 'tried': 0, 'wrong': 0, 'concepts': []})
        page['tried'] += 1
        page['wrong'] += not row['correct']
        page['concepts'] += [key for key in known(row['concepts']) if key not in page['concepts']]
    return list(pages.values())[:limit]


def _unit_rates(graph, answers):
    """한 문제라도 푼 단원의 이름, 푼 수, 틀린 수를 교재 순서로 반환한다. 문제의 첫 개념으로 단원을 정한다."""
    unit_of = {concept['id']: concept['unit'] for concept in graph['concepts']}
    rows = []
    for unit in graph['units']:
        found = [correct for concepts, correct in answers
                 if concepts and unit_of[concepts[0]] == unit['id']]
        if found:
            rows.append({'name': unit['name'], 'tried': len(found), 'wrong': found.count(False)})
    return rows
