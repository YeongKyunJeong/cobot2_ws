"""교재에서 촬영해 채점한 결과와 힌트를 Neo4j에 저장한다.

입력은 팀 문서 v0.6의 TaskState와 GradeResult, 출력은 저장한 개수다. 같은 문제를 다시 풀면
한 문제의 새 시도로 남긴다. 미리 등록한 시험용 문제나 로봇에는 접근하지 않는다.
"""
import logging
from uuid import uuid4

from .problems import text_key

# 힌트나 풀이를 받은 시각 {0}에서 아직 $retry일이 지나지 않았는지 한국 날짜로 비교하는 조건. 시각이 없으면 방금으로 본다.
STILL_HELPED = ("date(datetime({{datetime: coalesce({0}, $now), timezone: 'Asia/Seoul'}}))"
                " + duration({{days: $retry}})"
                " > date(datetime({{datetime: $now, timezone: 'Asia/Seoul'}}))")
GRADES = {'CORRECT': True, 'INCORRECT': False, 'BLANK': None, 'UNCERTAIN': None}


def find_problem(tx, owner, page, number, text, unique=True):
    """같은 문제를 찾고 없으면 새로 만들어 문제 번호를 반환한다.

    쪽수와 번호로 찾고, 쪽수를 모르면 같은 세션의 번호와 내용으로 찾는다. 모의 실행과
    실기의 문제는 섞지 않는다. unique가 False면 한 페이지에 같은 번호가 여럿이라 내용도 비교한다.
    식을 잘못 읽어 다시 채점할 수 있으므로 내용은 마지막에 읽은 것으로 바꾸고,
    전에 읽은 것은 같은 문제를 찾는 데만 쓴다.
    """
    key = text_key(text)
    rows = tx.run('''
        MATCH (:Student {student_id: $student})-[:STARTED]->(s)
              -[:HAS_PROBLEM]->(p:Problem {mode: $mode, number: $number})
        RETURN p.problem_id AS id, p.page AS page, [p.text] + coalesce(p.old_texts, []) AS texts,
               collect(s.session_id) AS sessions
        ''', student=owner['student'], mode=owner['mode'], number=number).data()
    same_text = [row for row in rows if key and key in map(text_key, row['texts'])]
    on_page = [row for row in rows if page and row['page'] == page]
    if number and unique and len(on_page) == 1:
        found = on_page
    else:
        found = [row for row in same_text if row in on_page] or [
            row for row in same_text
            if owner['session'] in row['sessions'] and not (page and row['page'])]
    problem_id = found[0]['id'] if found else f'book-{uuid4().hex}'
    tx.run('''
        MATCH (s:StudySession {session_id: $session})
        MERGE (p:Problem {problem_id: $id})
        ON CREATE SET p.mode = $mode, p.number = $number, p.text = $text, p.page = ''
        SET p.page = CASE WHEN $page = '' THEN p.page ELSE $page END,
            p.old_texts = CASE WHEN $text IN ['', p.text] THEN coalesce(p.old_texts, [])
                               ELSE coalesce(p.old_texts, []) + p.text END,
            p.text = CASE WHEN $text = '' THEN p.text ELSE $text END
        MERGE (s)-[:HAS_PROBLEM]->(p)
        ''', session=owner['session'], id=problem_id, mode=owner['mode'], number=number,
           text=text, page=page).consume()
    return problem_id


def find_saved_text(store, student, mode, page, number):
    """이 학생이 예전에 채점한 문제의 (글, 결과 코드)를 반환한다. 못 찾으면 글은 비어 있다.

    글은 마지막 채점에서 받은 그대로다. 같은 쪽에 같은 번호가 여럿이면 짐작하지 않고 AMBIGUOUS로 알린다.
    """
    rows = store._read('''
        MATCH (:Student {student_id: $student})-[:SUBMITTED]->(:Attempt)
              -[:ON]->(p:Problem {mode: $mode, page: $page, number: $number})
        RETURN DISTINCT p.problem_id AS id, p.text AS text
        ''', student=student, mode=mode, page=page, number=number)
    texts = [row['text'] for row in rows if row['text'].strip()]
    return (texts[0], 'OK') if len(texts) == 1 else ('', 'AMBIGUOUS' if texts else 'NOT_FOUND')


def find_owner(tx, task_id):
    """작업을 요청한 학생·세션·실행 환경을 반환한다. 학생을 모르면 예외를 낸다."""
    row = tx.run('MATCH (u:Student)-[:STARTED]->(s)-[:HAS_TASK]->(t:Task {task_id: $id}) '
                 'RETURN u.student_id AS student, s.session_id AS session, t.mode AS mode',
                 id=task_id).single()
    if not row:
        raise ValueError('학생을 알 수 없는 작업입니다')
    return dict(row)


def page_of(grade, state):
    """문항의 쪽수를 반환한다. 문항에 쪽수가 없으면 작업의 쪽수를 쓴다."""
    return grade.get('page') or state['page']


def save_grades(store, state, concept_prefix, retry_days):
    """채점 작업의 문항별 결과를 새 시도로 저장하고 개수를 반환한다. 다시 저장해도 늘지 않는다.

    힌트나 풀이를 받은 지 retry_days일이 안 된 문제의 시도는 help에 HINT나 SOLUTION을 남긴다.
    그 뒤에 푼 답은 혼자 푼 것으로 본다.
    """
    def work(tx):
        """문항마다 같은 문제를 찾고 시도와 개념을 연결한다."""
        owner = find_owner(tx, state['task_id'])
        places = [(page_of(grade, state), grade['problem_number']) for grade in state['grades']]
        for index, grade in enumerate(state['grades']):
            attempt_id = f"{state['task_id']}#{index}"
            if tx.run('MATCH (a:Attempt {attempt_id: $id}) RETURN 1', id=attempt_id).peek():
                continue
            problem_id = find_problem(tx, owner, *places[index], grade['problem_text'],
                                      places.count(places[index]) == 1)
            causes = [concept_prefix + key for key in grade['cause_concept_ids']]
            tx.run(f'''
                MATCH (u:Student {{student_id: $student}}), (p:Problem {{problem_id: $problem}}),
                      (s:StudySession {{session_id: $session}})
                CREATE (u)-[:SUBMITTED]->(a:Attempt {{attempt_id: $id}})-[:ON]->(p),
                       (s)-[:HAS_ATTEMPT]->(a)
                SET a += $values, a.help = CASE
                    WHEN EXISTS {{ (p)<-[:ABOUT]-(t:Task)-[:HAS_RESULT]->
                                   (:Result {{check_state: 'PASSED'}})
                                   WHERE {STILL_HELPED.format('t.state_at')} }} THEN 'SOLUTION'
                    WHEN EXISTS {{ (p)<-[:ON]-(:Attempt)-[:HAS_HINT]->(h:Hint)
                                   WHERE {STILL_HELPED.format('h.at')} }} THEN 'HINT'
                    ELSE '' END
                SET a.help_used = a.help <> ''
                WITH a MATCH (k:Concept) WHERE k.concept_id IN $causes
                CREATE (a)-[:CAUSED_BY]->(k)
                ''', student=owner['student'], session=owner['session'], problem=problem_id,
                   id=attempt_id, causes=causes, retry=retry_days, now=state['stamp'], values={
                       'answer': grade['student_answer'], 'work': grade['student_work'],
                       'grade_state': grade['grade_state'],
                       'correct': GRADES[grade['grade_state']], 'feedback': grade['feedback'],
                       'submitted_at': state['stamp'], 'mode': owner['mode'],
                       'observation_id': state['observation_id'],
                       'candidate_id': grade['candidate_id']}).consume()
            if difficulty := grade.get('difficulty'):    # 난이도를 모르는 문제는 비어 있다.
                tx.run('MATCH (p:Problem {problem_id: $id}) SET p.difficulty = $difficulty',
                       id=problem_id, difficulty=difficulty if difficulty in ('LOW', 'MID', 'HIGH') else '').consume()
            _link_concepts(tx, problem_id, [concept_prefix + key for key in grade['concept_ids']])
        return len(places)
    return store._write(work)


def _link_concepts(tx, problem_id, concepts):
    """문제의 개념을 최근 채점 결과로 바꾼다. 목록에 없는 개념은 빼고, 하나도 없으면 그대로 둔다."""
    known = {row['id'] for row in tx.run(
        'MATCH (k:Concept) WHERE k.concept_id IN $ids RETURN k.concept_id AS id', ids=concepts)}
    if unknown := set(concepts) - known:
        logging.warning('개념 목록에 없는 ID를 무시합니다: %s', sorted(unknown))
    if known:
        tx.run('MATCH (:Problem {problem_id: $id})-[old:TESTS]->() DELETE old',
               id=problem_id).consume()
        tx.run('MATCH (p:Problem {problem_id: $id}) UNWIND range(0, size($ids) - 1) AS i '
               'MATCH (k:Concept {concept_id: $ids[i]}) MERGE (p)-[t:TESTS]->(k) SET t.order = i',
               id=problem_id, ids=concepts).consume()


def save_hint(store, state):
    """학생에게 알려 준 힌트를 채점했던 시도에 한 번만 연결한다. 시도를 못 찾으면 예외를 낸다."""
    grade = state['grades'][0]

    def work(tx):
        """같은 촬영에서 채점한 문항을 찾아 힌트와 제공 시각을 남긴다."""
        owner = find_owner(tx, state['task_id'])
        if not tx.run('''
                MATCH (:Student {student_id: $student})-[:SUBMITTED]->(a:Attempt {
                    observation_id: $observation, candidate_id: $candidate})-[:ON]->(p)
                MATCH (t:Task {task_id: $task})
                MERGE (h:Hint {task_id: $task}) ON CREATE SET h.text = $text, h.at = $at
                MERGE (a)-[:HAS_HINT]->(h) MERGE (t)-[:ABOUT]->(p) RETURN h.task_id AS id
                ''', student=owner['student'], observation=state['observation_id'],
                      candidate=grade['candidate_id'], task=state['task_id'], text=grade['hint'],
                      at=state['stamp']).peek():
            raise ValueError('힌트를 준 채점 기록을 찾을 수 없습니다')
    store._write(work)
