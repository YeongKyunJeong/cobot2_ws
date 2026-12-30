"""학생이 스스로 낸 답과 개념 관계를 모아 개념마다 실력을 판정한다.

입력은 개념 그래프와 DB에서 조회한 문제별 결과다. 출력은 개념별 판정·까닭·분석 정확도, 지금 볼 개념
하나, 최근 푼 쪽, 단원별 오답률이다. DB나 로봇에는 접근하지 않고 AI도 쓰지 않는다.
"""

# 화면에서 먼저 볼 순서. 취약, 연습 필요, 의심, 더 풀어 보기, 양호, 숙달이다.
LEVELS = ('WEAK', 'PRACTICE', 'SUSPECT', 'MORE', 'GOOD', 'MASTERED')
# 이어진 개념으로 세는 관계. 반대와 함께 씀은 틀린 원인으로 보기 어려워 뺀다.
LINKED = ('PREREQUISITE_OF', 'CONFUSED_WITH', 'SAME_PRINCIPLE')


def analyze(graph, results, limits):
    """개념별 판정과 최근 푼 쪽을 반환한다. results는 get_problem_results의 결과다.

    같은 문제는 한 개념에 한 번만 센다. AI가 틀린 원인으로 짚은 개념도 그 문제를 틀린 것으로 센다.
    """
    prefix = graph['id'] + ':'
    solved = {concept['id']: {} for concept in graph['concepts']}
    days = {key: set() for key in solved}
    evidence = {key: [] for key in solved}

    def known(ids):
        """DB의 개념 ID 중 현재 그래프에 있는 것만 짧은 ID로 반환한다."""
        return [key for key in (item.removeprefix(prefix) for item in ids) if key in solved]

    answers = []
    for row in results:
        concepts, causes = known(row['concepts']), known(row['causes'])
        answers.append((concepts, row['correct']))
        for concept in {*concepts, *causes}:
            solved[concept][row['problem_id']] = row['correct']
            days[concept].update(day for day in row['days'] if day)
            if not row['correct']:
                evidence[concept].append({
                    **{key: row[key] for key in ('problem_id', 'page', 'number', 'question', 'text')},
                    'cause': concept in causes})
    units = {unit['id']: unit['name'] for unit in graph['units']}
    near = _neighbors(solved, graph['edges'])
    judged = []
    for concept in graph['concepts']:
        key = concept['id']
        far = set().union(*(near[other] for other in near[key])) - near[key] - {key}
        own = _rate(solved[key], limits)
        close = _rate(_problems(solved, near[key], solved[key]), limits)
        distant = _rate(_problems(solved, far, {
            **solved[key], **_problems(solved, near[key], {})}), limits)
        level, reason = _judge(own, close, distant, len(days[key]), limits)
        judged.append({
            'id': key, 'name': concept['name'], 'unit': units[concept['unit']], **own,
            'level': level, 'reason': reason, 'score': _score(own, level, limits), 'near': close, 'far': distant,
            'accuracy': sum(own['tried'] >= count for count in limits['accuracy_problems']),
            'evidence': sorted(evidence[key], key=lambda item: not item['cause'])})
    # 정렬해도 순서가 같으면 교재에서 먼저 나오는 개념이 앞에 남는다.
    judged.sort(key=lambda item: (LEVELS.index(item['level']), not item['tried'],
                                  -(item['rate'] or 0), -item['wrong']))
    _add_before(judged, graph['edges'])
    return {'limits': limits, 'tried_count': len(results), 'concepts': judged,
            'focus': _focus(judged), 'recent': _recent(results, known),
            'unknown_count': sum(not concepts for concepts, _ in answers),
            'shelves': [{'name': unit['name'], 'concepts': [
                item['id'] for item in graph['concepts'] if item['unit'] == unit['id']]}
                for unit in graph['units']],
            'units': _unit_rates(graph, answers), 'edges': graph['edges']}


def _neighbors(keys, edges):
    """개념마다 관계도에서 한 칸 떨어진 개념들을 반환한다."""
    near = {key: set() for key in keys}
    for edge in edges:
        if edge['kind'] in LINKED:
            near[edge['from']].add(edge['to'])
            near[edge['to']].add(edge['from'])
    return near


def _problems(solved, concepts, skip):
    """여러 개념의 문제를 겹치지 않게 모은다. 이미 센 문제(skip)는 뺀다."""
    return {problem: correct for concept in concepts
            for problem, correct in solved[concept].items() if problem not in skip}


def _rate(problems, limits):
    """푼 수, 틀린 수, 오답률을 반환한다. 문제가 min_problems보다 적으면 오답률은 None이다."""
    tried, wrong = len(problems), sum(not correct for correct in problems.values())
    return {'tried': tried, 'wrong': wrong,
            'rate': wrong / tried if tried >= limits['min_problems'] else None}


def _judge(own, near, far, days, limits):
    """판정과, 그렇게 정한 까닭(own, near, far, count, days)을 반환한다.

    이 개념, 한 칸(near), 두 칸(far) 떨어진 개념 순으로 약하게 반영한다. 오답률을 모르는 쪽은 건너뛴다.
    """
    weak, practice = limits['weak_rate'], limits['practice_rate']
    around, away = near['rate'] or 0, far['rate'] or 0
    if own['rate'] is None:
        if around >= practice or away >= practice:
            return 'SUSPECT', 'near' if around >= practice else 'far'
        if own['tried'] >= limits['suspect_problems'] and own['wrong'] / own['tried'] >= weak:
            return 'SUSPECT', 'own'
        return 'MORE', 'count'
    for level, reason, found in (
            ('WEAK', 'own', own['rate'] >= weak), ('PRACTICE', 'own', own['rate'] >= practice),
            ('PRACTICE', 'near', around >= weak), ('GOOD', 'own', own['rate'] > limits['mastered_rate']),
            ('GOOD', 'near', around >= practice), ('GOOD', 'far', away >= weak),
            ('GOOD', 'count', own['tried'] < limits['mastered_problems']),
            ('GOOD', 'days', days < limits['mastered_days'])):
        if found:
            return level, reason
    return 'MASTERED', 'own'


def _score(own, level, limits):
    """맞힌 비율을 100점 만점으로 바꿔 반환한다. 문제가 부족하면 None(측정 중)이다.

    점수와 판정이 어긋나 보이지 않게 판정마다 정해진 범위 안에 둔다. 이어진 개념이 약하거나 아직 적게
    풀어 판정이 낮아졌으면 다 맞혔어도 그 판정의 가장 높은 점수까지만 준다.
    """
    if own['rate'] is None:
        return None
    weak, practice, mastered = (round(100 * (1 - limits[name]))
                                for name in ('weak_rate', 'practice_rate', 'mastered_rate'))
    low, high = {'WEAK': (0, weak), 'PRACTICE': (weak + 1, practice),
                 'GOOD': (practice + 1, mastered - 1), 'MASTERED': (mastered, 100)}[level]
    return min(max(round(100 * (1 - own['rate'])), low), high)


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
