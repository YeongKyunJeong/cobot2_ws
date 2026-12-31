"""화면을 보여 주기 위한 가짜 학습 기록을 학생 한 명에게 넣거나 지운다.

입력은 학생의 로그인 아이디와 config/demo.yaml, 출력은 Neo4j의 기록이다. AI가 보낸 채점 결과를 저장하는
것과 같은 함수를 쓴다. 번호가 모두 demo-로 시작하므로 --remove를 붙이면 실제 기록은 두고 이것만 지운다.
"""
import argparse
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

from .records import connect
from .textbook import save_grades, save_hint

CONFIG_DIR = Path(__file__).parents[1] / 'config'
KOREA = timezone(timedelta(hours=9))


def load_pages():
    """config/demo.yaml의 쪽들을 읽고 공부한 때를 한국 시각으로 바꾼다."""
    pages = yaml.safe_load((CONFIG_DIR / 'demo.yaml').read_text(encoding='utf-8'))['pages']
    return [{**page, 'at': datetime.strptime(page['at'], '%Y-%m-%d %H:%M').replace(tzinfo=KOREA)}
            for page in pages]


def grade_of(row, again, difficulty):
    """설정의 문제 한 줄을 GradeResult 모양으로 바꾼다. again이면 다시 푼 결과다."""
    number, text, answer, concepts = row[:4]
    wrong = row[4] if len(row) > 4 else {}
    if again and 'again' in wrong:
        answer, wrong = wrong['again'], {}
    state = 'CORRECT' if not wrong else 'BLANK' if wrong.get('blank') else 'INCORRECT'
    return {'candidate_id': f'q{number}', 'problem_number': number, 'problem_text': text,
            'student_answer': answer, 'student_work': [], 'grade_state': state,
            'feedback': wrong.get('feedback', '잘 풀었어요.'), 'hint': wrong.get('hint', ''),
            'concept_ids': concepts, 'difficulty': difficulty,
            'cause_concept_ids': [wrong['cause']] if 'cause' in wrong else []}


def add(store, student_id, login_id, pages, prefix):
    """쪽마다 세션을 하나씩 만들어 채점, 힌트, 다시 채점, 풀이를 시간 순서로 저장한다."""
    limits = yaml.safe_load((CONFIG_DIR / 'analysis.yaml').read_text(encoding='utf-8'))
    retry_days = limits['retry_days']
    for page in pages:
        start = page['at']
        session = f"demo-{login_id}-{start:%m%d}-{page['page']}"
        store.start_session(session, student_id, 'math', start)

        def task(name, text, intent, minutes, **values):
            """끝난 작업 하나를 저장하고 그 상태를 반환한다."""
            stamp = start + timedelta(minutes=minutes)
            state = {'task_id': f'{session}-{name}', 'session_id': session, 'intent': intent,
                     'phase': 'SUCCEEDED', 'stamp': stamp, 'page': str(page['page']),
                     'observation_id': f'{session}-photo', **values}
            store.save_request(state['task_id'], state['task_id'], session, text, 'VOICE', 'MOCK',
                               stamp - timedelta(minutes=1))
            store.save_state(state)
            return state

        rows = page['problems']
        first = [grade_of(row, False, level) for row, level in zip(rows, page['difficulty'], strict=True)]
        save_grades(store, task('grade', '다 풀었어요', 'GRADE', 20, grades=first), prefix,
                    retry_days)
        extra = [row[4] if len(row) > 4 else {} for row in rows]
        for order, (grade, more) in enumerate(zip(first, extra)):
            if more.get('hinted'):
                number = grade['problem_number']
                save_hint(store, task(f'hint{number}', f'{number}번 힌트 주세요', 'HINT', 22 + order,
                                      problem_number=number, grades=[grade]))
        if any('again' in more for more in extra):
            save_grades(store, task('again', '다 풀었어요', 'GRADE', 35, grades=[
                grade_of(row, True, level) for row, level in zip(rows, page['difficulty'], strict=True)],
                observation_id=f'{session}-photo2'), prefix, retry_days)
        if solution := page.get('solution'):
            number = solution['number']
            text = next(row[1] for row in rows if row[0] == number)
            state = task('solve', f'{number}번 풀어 주세요', 'SOLVE', 40, problem_number=number,
                         problem_text=text)
            store.save_result(state['task_id'], 'PASSED', state['page'], number, text,
                              solution['explanation'], solution['answer'],
                              solution['board_lines'])
        store.end_session(session, start + timedelta(minutes=45))


def remove(store, login_id):
    """이 학생의 데모 기록만 지운다. 실제 공부에서도 나온 문제는 남긴다."""
    store._write(lambda tx: tx.run('''
        MATCH (s:StudySession) WHERE s.session_id STARTS WITH $prefix
        OPTIONAL MATCH (s)-[:HAS_TASK]->(t) OPTIONAL MATCH (t)-[:HAS_EVENT|HAS_RESULT]->(x)
        OPTIONAL MATCH (s)-[:HAS_ATTEMPT]->(a) OPTIONAL MATCH (a)-[:HAS_HINT]->(h)
        OPTIONAL MATCH (s)-[:HAS_PROBLEM]->(p) WHERE NOT EXISTS {
            (other:StudySession)-[:HAS_PROBLEM]->(p)
            WHERE NOT other.session_id STARTS WITH $prefix }
        DETACH DELETE s, t, x, a, h, p''', prefix=f'demo-{login_id}-').consume())


def main():
    """로그인 아이디로 학생을 찾아 데모 기록을 새로 넣거나 지운다."""
    parser = argparse.ArgumentParser(description='데모용 학습 기록을 넣거나 지웁니다.')
    parser.add_argument('login_id')
    parser.add_argument('--remove', action='store_true', help='데모 기록만 지웁니다')
    options = parser.parse_args()
    store = connect(CONFIG_DIR / 'database.yaml')
    try:
        rows = store._read('MATCH (u:Student {login_id: $id}) RETURN u.student_id AS id, '
                           'u.name AS name', id=options.login_id)
        if not rows:
            raise SystemExit(f'{options.login_id} 학생이 없습니다')
        remove(store, options.login_id)
        if not options.remove:
            course = yaml.safe_load((CONFIG_DIR / 'concepts.yaml').read_text(encoding='utf-8'))
            add(store, rows[0]['id'], options.login_id, load_pages(),
                course['curriculum_id'] + ':')
        print(f"{rows[0]['name']} 학생의 데모 기록을 {'지웠습니다' if options.remove else '넣었습니다'}")
    finally:
        store.close()


if __name__ == '__main__':
    main()
