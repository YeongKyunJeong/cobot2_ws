"""학습 세션·풀이 요청·결과·상태 이력을 Neo4j에 저장하고 조회한다.

입력은 작업 관리자의 상태와 학생 요청, 출력은 화면에 표시할 dict다.
Neo4j에만 접근하며 로봇이나 ROS에는 명령을 보내지 않는다.
"""
import os
import time

import yaml
from neo4j import GraphDatabase
from neo4j.exceptions import ServiceUnavailable, TransientError

from .textbook import STILL_HELPED, find_owner, find_problem

# 통신 문서에서 정한 종료 상태. BLOCKED는 현장 확인 뒤 이어질 수 있어 제외한다.
# 실제 실행의 화면에 보일 기록. 모의 기록은 빼고, 시연하려고 넣은 데모 기록(demo_data.py)은 남긴다.
SHOWN = "($mode <> 'REAL' OR {0}.mode = 'REAL' OR {1} STARTS WITH 'demo-')"
FINAL_PHASES = {'SUCCEEDED', 'PREVIEWED', 'CANCELED', 'FAILED'}

# 두 상태가 같은 소식인지 비교할 항목. 발행 시각은 반복할 때마다 바뀌므로 제외한다.
EVENT_FIELDS = ('step_id', 'phase', 'stage', 'current_object_id', 'code', 'detail')

# 점의 종류마다 번호가 겹치지 않게 막는 규칙: (규칙 이름, 점 종류, 고유 항목)
UNIQUE_KEYS = (
    ('student_id', 'Student', 'student_id'),
    ('login_id', 'Student', 'login_id'),
    ('session_id', 'StudySession', 'session_id'),
    ('task_id', 'Task', 'task_id'),
    ('request_id', 'Task', 'request_id'),
    ('result_task_id', 'Result', 'task_id'),
    ('event_id', 'TaskEvent', 'event_id'),
    ('problem_id', 'Problem', 'problem_id'),
    ('curriculum_id', 'Curriculum', 'curriculum_id'),
    ('unit_id', 'Unit', 'unit_id'),
    ('concept_id', 'Concept', 'concept_id'),
    ('attempt_id', 'Attempt', 'attempt_id'),
    ('hint_task_id', 'Hint', 'task_id'),
)


def connect(config_path):
    """시작할 때 YAML 설정을 읽고 접속을 확인한 RecordStore를 반환한다."""
    with open(config_path, encoding='utf-8') as file:
        config = yaml.safe_load(file)
    password = os.environ.get(config['password_env'])
    if not password:
        raise RuntimeError(f"환경변수 {config['password_env']}가 비어 있습니다")
    # 아직 저장된 적 없는 항목을 조회할 때마다 나오는 안내는 끈다.
    driver = GraphDatabase.driver(config['uri'], auth=(config['user'], password),
                                  notifications_disabled_classifications=['UNRECOGNIZED'],
                                  max_transaction_retry_time=config['retry_seconds'])
    try:
        _wait_until_ready(driver, config['database'], config['start_wait_seconds'])
    except Exception:
        driver.close()
        raise
    return RecordStore(driver, config['database'])


def _wait_until_ready(driver, database, seconds):
    """DB가 켜지는 동안 정한 시간까지 기다린다. 비밀번호가 틀린 것 같은 다른 오류는 바로 낸다."""
    deadline, told = time.monotonic() + seconds, False
    while True:
        try:
            driver.execute_query('RETURN 1', database_=database)
            return
        except (ServiceUnavailable, TransientError) as error:
            if time.monotonic() >= deadline:
                raise RuntimeError(f'DB에 {seconds}초 동안 접속하지 못했습니다. '
                                   'docker compose로 DB를 켰는지 확인하세요') from error
        if not told:
            print('DB가 켜지기를 기다리고 있습니다', flush=True)
            told = True
        time.sleep(0.5)


def _require_time(value, name):
    """저장 전에 시간대가 있는 시각인지 검사한다. 반환값은 없고 잘못되면 예외를 낸다."""
    if value is None or value.tzinfo is None:
        raise ValueError(f'{name}에는 시간대가 있는 시각이 필요합니다')


def _plain(record):
    """조회 결과의 Neo4j 시각을 Python datetime으로 바꾼 dict를 반환한다."""
    return {key: value.to_native() if hasattr(value, 'to_native') else value
            for key, value in dict(record).items()}


def _lock_task(tx, task_id):
    """작업 점을 하나만 만들고, 저장이 끝날 때까지 다른 저장이 끼어들지 못하게 잠근다."""
    if not task_id:
        raise ValueError('task_id가 필요합니다')
    tx.run('MERGE (t:Task {task_id: $id}) SET t.lock = randomUUID()', id=task_id).consume()


def _link_session(tx, task_id, session_id):
    """작업을 세션에 연결한다. 이미 다른 세션의 작업이면 섞이지 않도록 예외를 낸다."""
    if not session_id:
        return
    linked = tx.run('MATCH (s:StudySession)-[:HAS_TASK]->(:Task {task_id: $id}) '
                    'RETURN s.session_id AS id', id=task_id).single()
    if linked and linked['id'] != session_id:
        raise ValueError('이미 다른 학습 세션에 속한 작업입니다')
    tx.run('MATCH (t:Task {task_id: $task}) MERGE (s:StudySession {session_id: $session}) '
           'MERGE (s)-[:HAS_TASK]->(t)', task=task_id, session=session_id).consume()


class RecordStore:
    """백엔드가 학습 기록을 저장하고 조회할 때 사용하는 창구다."""

    def __init__(self, driver, database):
        """connect가 만든 Neo4j 연결과 DB 이름을 보관한다."""
        self.driver = driver
        self.database = database

    def close(self):
        """백엔드를 종료할 때 DB 연결을 닫는다."""
        self.driver.close()

    def _write(self, work):
        """저장 작업 전체를 한 묶음으로 실행하고 결과를 반환한다. 도중에 실패하면 모두 취소된다."""
        with self.driver.session(database=self.database) as session:
            return session.execute_write(work)

    def _read(self, query, **values):
        """조회문을 실행하고 dict 목록을 반환한다."""
        with self.driver.session(database=self.database) as session:
            return session.execute_read(
                lambda tx: [_plain(record) for record in tx.run(query, **values)])

    def ensure_schema(self):
        """백엔드를 시작할 때 중복 방지 규칙을 만든다. 이미 있으면 그대로 둔다."""
        with self.driver.session(database=self.database) as session:
            for name, label, key in UNIQUE_KEYS:
                session.run(f'CREATE CONSTRAINT unique_{name} IF NOT EXISTS '
                            f'FOR (n:{label}) REQUIRE n.{key} IS UNIQUE').consume()

    def start_session(self, session_id, student_id, subject, started_at):
        """학습을 시작할 때 가명 학생과 세션을 연결한다. 다른 학생의 세션이면 예외를 낸다."""
        _require_time(started_at, 'started_at')
        if not session_id or not student_id:
            raise ValueError('session_id와 student_id가 필요합니다')

        def work(tx):
            """세션 주인을 확인한 뒤 학생과 세션을 저장한다."""
            tx.run('MERGE (s:StudySession {session_id: $id}) SET s.lock = randomUUID()',
                   id=session_id).consume()
            owner = tx.run('MATCH (u:Student)-[:STARTED]->(:StudySession {session_id: $id}) '
                           'RETURN u.student_id AS id', id=session_id).single()
            if owner and owner['id'] != student_id:
                raise ValueError('이미 다른 학생의 학습 세션입니다')
            tx.run('''
                MATCH (s:StudySession {session_id: $session})
                SET s.subject = coalesce(s.subject, $subject),
                    s.started_at = coalesce(s.started_at, $started_at)
                MERGE (u:Student {student_id: $student})
                MERGE (u)-[:STARTED]->(s)
                ''', session=session_id, student=student_id, subject=subject,
                   started_at=started_at).consume()
        self._write(work)

    def end_session(self, session_id, ended_at):
        """학습을 마칠 때 종료 시각을 한 번 기록한다. 없는 세션이면 예외를 낸다."""
        _require_time(ended_at, 'ended_at')
        found = self._write(lambda tx: tx.run(
            'MATCH (s:StudySession {session_id: $id}) '
            'SET s.ended_at = coalesce(s.ended_at, $at) RETURN s.session_id AS id',
            id=session_id, at=ended_at).single())
        if not found:
            raise ValueError('학습 세션을 찾을 수 없습니다')

    def save_request(self, task_id, request_id, session_id, text, source, mode, requested_at):
        """접수된 요청 문장을 저장한다. 같은 요청을 다시 보내면 처음 내용을 유지한다.

        mode는 REAL / MOCK / UNKNOWN이며 모의 실행을 실제 성공과 구분하는 데 쓴다.
        """
        _require_time(requested_at, 'requested_at')
        if not request_id:
            raise ValueError('request_id가 필요합니다')
        if mode not in ('REAL', 'MOCK', 'UNKNOWN'):
            raise ValueError('mode는 REAL, MOCK, UNKNOWN 중 하나입니다')

        def work(tx):
            """기존 요청 번호와 내용이 맞는지 확인한 뒤 요청을 저장한다."""
            _lock_task(tx, task_id)
            old = tx.run('MATCH (t:Task {task_id: $id}) '
                         'RETURN t.request_id AS request_id, t.request_text AS text',
                         id=task_id).single()
            if old['request_id'] and (old['request_id'], old['text']) != (request_id, text):
                raise ValueError('같은 작업 번호에 다른 요청이 들어왔습니다')
            _link_session(tx, task_id, session_id)
            if not old['request_id']:
                tx.run('MATCH (t:Task {task_id: $id}) SET t += $values', id=task_id,
                       values={'request_id': request_id, 'request_text': text,
                               'source': source, 'mode': mode,
                               'requested_at': requested_at}).consume()
        self._write(work)

    def save_state(self, state):
        """TaskState를 받을 때마다 호출한다. 처리 결과를 문자열로 반환한다.

        SAVED는 새 이력 저장, DUPLICATE는 반복된 소식, STALE은 늦게 온 옛 소식이다.
        state에는 TaskState와 같은 이름의 값과 stamp(datetime)를 넣는다.
        """
        stamp, phase = state.get('stamp'), state.get('phase')
        _require_time(stamp, 'stamp')
        if not phase:
            raise ValueError('phase가 필요합니다')
        event = {name: state.get(name) or '' for name in EVENT_FIELDS}

        def work(tx):
            """작업의 마지막 이력과 비교해 새 소식만 추가한다."""
            _lock_task(tx, state.get('task_id'))
            task_id = state['task_id']
            _link_session(tx, task_id, state.get('session_id'))
            task = tx.run('MATCH (t:Task {task_id: $id}) RETURN t.phase AS phase, '
                          't.state_at AS at, coalesce(t.event_count, 0) AS count',
                          id=task_id).single()
            if task['at'] and stamp < task['at'].to_native():
                return 'STALE'
            if task['phase'] in FINAL_PHASES and phase != task['phase']:
                return 'STALE'
            last = tx.run('MATCH (e:TaskEvent {event_id: $id}) RETURN properties(e) AS e',
                          id=f"{task_id}#{task['count']}").single()
            is_new = not last or any(last['e'].get(k) != v for k, v in event.items())
            values = {'phase': phase, 'state_at': stamp}
            for name in ('intent', 'completed_ids', 'unresolved_ids'):
                if state.get(name) is not None:
                    values[name] = state[name]
            for name in ('page', 'problem_number', 'problem_text'):
                if state.get(name):
                    values[name] = state[name]
            if is_new:
                number = task['count'] + 1
                values['event_count'] = number
                tx.run('MATCH (t:Task {task_id: $task}) '
                       'CREATE (t)-[:HAS_EVENT]->(e:TaskEvent {event_id: $id}) SET e += $values',
                       task=task_id, id=f'{task_id}#{number}',
                       values={**event, 'number': number, 'at': stamp}).consume()
            tx.run('MATCH (t:Task {task_id: $id}) SET t += $values',
                   id=task_id, values=values).consume()
            return 'SAVED' if is_new else 'DUPLICATE'
        return self._write(work)

    def save_result(self, task_id, check_state, page='', problem_number='', problem_text='',
                    explanation='', answer='', board_lines=()):
        """판독문과 풀이를 작업당 하나만 저장한다.

        검산이 PASSED일 때만 해설·답·판서용 식을 남기고, 풀이를 받은 교재 문제로 연결한다.
        """
        if check_state not in ('PASSED', 'FAILED', 'UNKNOWN'):
            raise ValueError('check_state는 PASSED, FAILED, UNKNOWN 중 하나입니다')
        passed = check_state == 'PASSED'

        def work(tx):
            """풀이 결과를 갱신하고, 검산을 통과했으면 같은 교재 문제를 찾아 연결한다."""
            _lock_task(tx, task_id)
            tx.run('''
                MATCH (t:Task {task_id: $id})
                SET t.problem_number = $number, t.problem_text = $text
                MERGE (r:Result {task_id: $id})
                MERGE (t)-[:HAS_RESULT]->(r)
                SET r += $values
                ''', id=task_id, number=problem_number, text=problem_text,
                   values={'check_state': check_state,
                           'explanation': explanation if passed else None,
                           'answer': answer if passed else None,
                           'board_lines': list(board_lines) if passed else None}).consume()
            if passed:
                problem_id = find_problem(tx, find_owner(tx, task_id), page, problem_number,
                                          problem_text)
                tx.run('MATCH (t:Task {task_id: $id}), (p:Problem {problem_id: $problem}) '
                       'OPTIONAL MATCH (t)-[old:ABOUT]->(other) WHERE other <> p DELETE old '
                       'MERGE (t)-[:ABOUT]->(p)', id=task_id, problem=problem_id).consume()
        self._write(work)

    def save_attempt(self, attempt_id, student_id, problem_id, answer, correct, submitted_at,
                     retry_days, session_id=None):
        """시험용 등록 문제의 답과 채점 결과를 저장하고 반환한다. 같은 제출은 한 번만 남긴다.

        해설을 본 지 retry_days일이 안 된 문제면 help_used가 True다. 교재에서 촬영한 답은 textbook.save_grades가 저장한다.
        """
        _require_time(submitted_at, 'submitted_at')

        def work(tx):
            """제출 점을 잠근 뒤, 처음 받은 제출일 때만 학생·문제·세션과 연결한다."""
            tx.run('MERGE (a:Attempt {attempt_id: $id}) SET a.lock = randomUUID()',
                   id=attempt_id).consume()
            old = tx.run('MATCH (u:Student)-[:SUBMITTED]->(a:Attempt {attempt_id: $id})'
                         '-[:ON]->(p) RETURN u.student_id AS student, p.problem_id AS problem, '
                         'a.answer AS answer, a.correct AS correct, a.help_used AS help_used',
                         id=attempt_id).single()
            if old:
                if (old['student'], old['problem'], old['answer']) != (
                        student_id, problem_id, answer):
                    raise ValueError('같은 제출 번호에 다른 답이 들어왔습니다')
                return {'correct': old['correct'], 'help_used': old['help_used']}
            row = tx.run(f'''
                MATCH (a:Attempt {{attempt_id: $id}}), (p:Problem {{problem_id: $problem}})
                MERGE (u:Student {{student_id: $student}})
                CREATE (u)-[:SUBMITTED]->(a)-[:ON]->(p)
                SET a.answer = $answer, a.correct = $correct, a.submitted_at = $now,
                    a.mode = 'MOCK', a.help_used = EXISTS {{
                        (u)-[v:VIEWED_SOLUTION]->(p) WHERE {STILL_HELPED.format('v.at')} }}
                WITH u, a OPTIONAL MATCH (u)-[:STARTED]->(s:StudySession {{session_id: $session}})
                FOREACH (x IN CASE WHEN s IS NULL THEN [] ELSE [s] END |
                         CREATE (x)-[:HAS_ATTEMPT]->(a))
                RETURN a.correct AS correct, a.help_used AS help_used
                ''', id=attempt_id, problem=problem_id, student=student_id, answer=answer,
                         correct=correct, now=submitted_at, retry=retry_days,
                         session=session_id).single()
            if not row:
                raise ValueError('등록되지 않은 문제입니다')
            return dict(row)
        return self._write(work)

    def save_solution_view(self, student_id, problem_id, viewed_at):
        """학생이 등록된 문제의 해설을 마지막으로 본 시각을 남긴다. 없는 문제면 예외를 낸다."""
        _require_time(viewed_at, 'viewed_at')
        if not self._write(lambda tx: tx.run(
                'MATCH (p:Problem {problem_id: $problem}) '
                'MERGE (u:Student {student_id: $student}) MERGE (u)-[v:VIEWED_SOLUTION]->(p) '
                'SET v.at = $at RETURN p.problem_id AS id',
                problem=problem_id, student=student_id, at=viewed_at).single()):
            raise ValueError('등록되지 않은 문제입니다')

    def get_attempts(self, student_id, mode='REAL'):
        """학생이 낸 답과 채점 결과를 최신순으로 조회한다. mode가 REAL이면 모의로 낸 답은 뺀다. 같은 때 낸 답은 쪽과 문항 순서로 둔다."""
        return self._read('''
            MATCH (:Student {student_id: $id})-[:SUBMITTED]->(a)-[:ON]->(p)
            WHERE ''' + SHOWN.format('a', 'a.attempt_id') + '''
            OPTIONAL MATCH (a)-[:HAS_HINT]->(h)
            WITH a, p, h ORDER BY h.at
            WITH a, p, head(collect(h.text)) AS hint
            OPTIONAL MATCH (s:StudySession)-[:HAS_ATTEMPT]->(a)
            RETURN a.attempt_id AS attempt_id, s.session_id AS session_id,
                   p.problem_id AS problem_id, p.page AS page, p.number AS number,
                   p.question AS question, p.text AS text, a.answer AS answer, a.work AS work,
                   a.correct AS correct, a.help_used AS help_used, a.help AS help,
                   coalesce(a.grade_state, CASE WHEN a.correct THEN 'CORRECT' ELSE 'INCORRECT' END)
                       AS grade_state,
                   a.feedback AS feedback, hint, a.submitted_at AS submitted_at,
                   coalesce(a.mode, 'MOCK') AS mode
            ORDER BY a.submitted_at DESC, toIntegerOrNull(p.page), toIntegerOrNull(p.number),
                     p.number
            ''', id=student_id, mode=mode)

    def get_problem_results(self, student_id, mode):
        """도움 없이 푼 문제마다 마지막 결과와 개념을 조회한다. mode가 다른 기록은 섞지 않는다.
        다만 데모 기록은 언제나 센다.

        빈칸과 확인 필요는 세지 않는다. days는 맞힌 날짜들, causes는 틀린 원인으로 본 개념, solved_at은
        마지막으로 푼 한국 시각이다. past는 그 전에 낸 답들의 correct, solved_at, causes다.
        """
        return self._read('''
            MATCH (:Student {student_id: $id})-[:SUBMITTED]->(a:Attempt {help_used: false})
                  -[:ON]->(p:Problem)
            WHERE a.correct IS NOT NULL AND (coalesce(a.mode, 'MOCK') = $mode OR a.attempt_id STARTS WITH 'demo-')
            WITH p, a ORDER BY a.submitted_at DESC
            WITH p, head(collect(a)) AS a, tail(collect(a)) AS older, collect(DISTINCT CASE WHEN a.correct THEN toString(
                 date(datetime({datetime: a.submitted_at, timezone: 'Asia/Seoul'}))) END) AS days
            RETURN p.problem_id AS problem_id, a.correct AS correct, days, p.page AS page,
                   coalesce(p.difficulty, '') AS difficulty,
                   [x IN older | {correct: x.correct,
                       solved_at: toString(datetime({datetime: x.submitted_at, timezone: 'Asia/Seoul'})),
                       causes: CASE WHEN x.correct THEN [] ELSE [(x)-[:CAUSED_BY]->(k) | k.concept_id] END}] AS past,
                   toString(datetime({datetime: a.submitted_at, timezone: 'Asia/Seoul'}))
                       AS solved_at,
                   p.number AS number, p.question AS question, p.text AS text,
                   COLLECT { MATCH (p)-[t:TESTS]->(k) RETURN k.concept_id ORDER BY t.order }
                       AS concepts,
                   CASE WHEN a.correct THEN [] ELSE
                       [(a)-[:CAUSED_BY]->(k) | k.concept_id] END AS causes
            ORDER BY problem_id
            ''', id=student_id, mode=mode)

    def get_task(self, task_id, student_id=None):
        """작업 하나의 요청·결과·시간순 이력을 조회한다. 없으면 None이다.

        학생 화면에서는 student_id를 넣어 본인 작업만 조회한다.
        """
        rows = self._read('''
            MATCH (t:Task {task_id: $id})
            WHERE $student IS NULL OR EXISTS {
                (:Student {student_id: $student})-[:STARTED]->(:StudySession)-[:HAS_TASK]->(t)}
            OPTIONAL MATCH (s:StudySession)-[:HAS_TASK]->(t)
            OPTIONAL MATCH (t)-[:HAS_RESULT]->(r)
            RETURN t.task_id AS task_id, s.session_id AS session_id, t.intent AS intent,
                   t.request_text AS request_text, t.source AS source, t.mode AS mode,
                   t.requested_at AS requested_at, t.phase AS phase, t.state_at AS state_at,
                   t.completed_ids AS completed_ids, t.unresolved_ids AS unresolved_ids,
                   t.problem_number AS problem_number, t.problem_text AS problem_text,
                   r.check_state AS check_state, r.explanation AS explanation,
                   r.answer AS answer, r.board_lines AS board_lines
            ''', id=task_id, student=student_id)
        if not rows:
            return None
        events = self._read('''
            MATCH (:Task {task_id: $id})-[:HAS_EVENT]->(e)
            RETURN e.number AS number, e.at AS at, e.step_id AS step_id, e.phase AS phase,
                   e.stage AS stage, e.current_object_id AS current_object_id,
                   e.code AS code, e.detail AS detail ORDER BY e.number
            ''', id=task_id)
        return {**rows[0], 'events': events}

    def get_owner(self, task_id):
        """작업을 요청한 학생과 세션을 조회한다. 학생이 없거나 저장하지 않은 작업이면 None이다."""
        rows = self._read('''
            MATCH (u:Student)-[:STARTED]->(s:StudySession)-[:HAS_TASK]->(:Task {task_id: $id})
            RETURN u.student_id AS student_id, s.session_id AS session_id,
                   s.started_at AS started_at
            ''', id=task_id)
        return rows[0] if rows else None

    def list_tasks(self, mode='REAL'):
        """관리자의 이벤트 화면에서 모든 작업을 최신순으로 조회한다. mode가 REAL이면 실제 작업만 준다. 학생 정보는 넣지 않는다."""
        return self._read('''
            MATCH (t:Task) WHERE $mode <> 'REAL' OR t.mode = 'REAL'
            OPTIONAL MATCH (last:TaskEvent {event_id: t.task_id + '#' + toString(t.event_count)})
            RETURN t.task_id AS task_id, t.requested_at AS requested_at, t.intent AS intent,
                   t.request_text AS request_text, t.problem_number AS problem_number,
                   t.phase AS phase, t.mode AS mode, last.code AS code
            ORDER BY coalesce(t.requested_at, t.state_at) DESC
            ''', mode=mode)

    def get_history(self, student_id, mode='REAL'):
        """학생 웹의 '내 기록'에서 해당 학생의 풀이만 최신순으로 조회한다. mode가 REAL이면 모의 풀이는 뺀다."""
        return self._read('''
            MATCH (:Student {student_id: $id})-[:STARTED]->(s)-[:HAS_TASK]->(t:Task)
            WHERE t.intent = 'SOLVE' AND ''' + SHOWN.format('t', 't.task_id') + '''
            OPTIONAL MATCH (t)-[:HAS_RESULT]->(r) OPTIONAL MATCH (t)-[:ABOUT]->(p)
            RETURN t.task_id AS task_id, s.session_id AS session_id, s.subject AS subject,
                   p.problem_id AS problem_id, p.page AS page,
                   t.requested_at AS requested_at, t.request_text AS request_text,
                   t.problem_number AS problem_number, t.problem_text AS problem_text,
                   t.phase AS phase, t.mode AS mode, r.check_state AS check_state,
                   r.explanation AS explanation, r.answer AS answer
            ORDER BY coalesce(t.requested_at, t.state_at) DESC
            ''', id=student_id, mode=mode)
