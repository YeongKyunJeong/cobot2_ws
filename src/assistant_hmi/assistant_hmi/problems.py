"""등록한 문제 YAML을 검사하고, 관련 개념과 연결해 Neo4j에 반영한다.

입력은 config/problems.yaml과 개념 그래프, 출력은 문제 번호로 찾는 dict다.
학생이 답을 낸 문제는 파일에서 빠져도 기록을 위해 DB에 남긴다.
"""
import yaml

from .grading import AnswerError, is_correct


def text_key(text):
    """판독한 문제와 등록한 문제를 비교하기 위해 공백을 없앤 문자열을 반환한다."""
    return ''.join(text.split())


def read_problems(path, graph):
    """문제 파일을 읽어 {문제 번호: 문제}로 반환한다. 잘못된 문제가 있으면 예외를 낸다."""
    with open(path, encoding='utf-8') as file:
        rows = yaml.safe_load(file)
    units = {unit['id']: unit['name'] for unit in graph['units']}
    unit_of = {concept['id']: units[concept['unit']] for concept in graph['concepts']}
    result, texts = {}, set()
    for row in rows:
        problem = {'kind': 'value', 'choices': [], **row,
                   'problem_id': f"{graph['id']}:{row['id']}"}
        unknown = set(problem['concepts']) - set(unit_of)
        if unknown or not problem['concepts']:
            raise ValueError(f"{row['id']}: 개념을 확인하세요 {sorted(unknown)}")
        if problem['problem_id'] in result or text_key(problem['text']) in texts:
            raise ValueError(f"{row['id']}: 문제 번호나 문제가 겹칩니다")
        try:
            is_correct(problem, problem['answer'])
        except AnswerError as error:
            raise ValueError(f"{row['id']}: 정답을 채점할 수 없습니다. {error}") from error
        problem['unit'] = unit_of[problem['concepts'][0]]
        texts.add(text_key(problem['text']))
        result[problem['problem_id']] = problem
    return result


def write_problems(tx, prefix, problems):
    """문제와 개념 연결을 저장한다. 파일에서 빠진 문제는 학생 기록이 없을 때만 지운다."""
    rows = [{'id': key, 'question': problem['question'], 'text': problem['text'],
             'answer': problem['answer'], 'difficulty': problem.get('difficulty', ''),
             'concepts': [prefix + concept for concept in problem['concepts']]}
            for key, problem in problems.items()]
    tx.run('''
        UNWIND $rows AS row MERGE (p:Problem {problem_id: row.id})
        SET p.question = row.question, p.text = row.text, p.answer = row.answer,
            p.difficulty = row.difficulty
        WITH p, row OPTIONAL MATCH (p)-[old:TESTS]->(:Concept) DELETE old
        WITH DISTINCT p, row UNWIND range(0, size(row.concepts) - 1) AS i
        MATCH (k:Concept {concept_id: row.concepts[i]}) MERGE (p)-[t:TESTS]->(k) SET t.order = i
        ''', rows=rows).consume()
    tx.run('''
        MATCH (p:Problem) WHERE p.problem_id STARTS WITH $prefix AND NOT p.problem_id IN $keep
        AND NOT EXISTS { (p)<-[:ON|ABOUT|VIEWED_SOLUTION]-() } DETACH DELETE p
        ''', prefix=prefix, keep=list(problems)).consume()
