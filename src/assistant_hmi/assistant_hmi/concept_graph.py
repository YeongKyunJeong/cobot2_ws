"""사람이 작성한 개념 그래프와 문제 YAML을 검사하고 Neo4j에 똑같이 반영한다.

입력은 config의 concepts.yaml과 problems.yaml, 출력은 교육과정·단원·개념·문제 점과 관계다.
학생 기록은 바꾸지 않으며, 문제가 연결된 개념은 지우지 않고 멈춘다.
"""
from graphlib import CycleError, TopologicalSorter
from pathlib import Path

import yaml

from assistant_hmi.problems import read_problems, write_problems
from assistant_hmi.records import connect

CONFIG = Path(__file__).parents[1] / 'config'
PREREQUISITE = 'PREREQUISITE_OF'
RELATIONS = (PREREQUISITE, 'OPPOSITE_OF', 'SAME_PRINCIPLE', 'CONFUSED_WITH', 'USED_WITH')


def read_graph(path):
    """YAML을 읽어 검사한 뒤 저장하기 쉬운 dict로 반환한다. 잘못된 곳이 있으면 예외를 낸다."""
    with open(path, encoding='utf-8') as file:
        source = yaml.safe_load(file)
    units, concepts, edges = [], [], []
    for order, unit in enumerate(source['units']):
        units.append({'id': unit['id'], 'name': unit['name'], 'order': order})
        concepts += [{'id': key, 'name': name, 'unit': unit['id'], 'order': number}
                     for number, (key, name) in enumerate(unit['concepts'].items())]
    for kind, rows in source['relations'].items():
        edges += [{'kind': kind, 'from': first, 'to': second, 'reason': reason}
                  for first, second, reason in rows]
    _check([unit['id'] for unit in units], [concept['id'] for concept in concepts], edges)
    return {'id': source['curriculum_id'], 'name': source['name'],
            'reviewed': source['reviewed'], 'units': units, 'concepts': concepts, 'edges': edges}


def _check(unit_ids, concept_ids, edges):
    """저장 전에 중복, 없는 개념, 빈 이유, 돌고 도는 선행 관계, 외톨이 개념을 찾아 예외를 낸다."""
    known, seen, before = set(concept_ids), set(), {}
    if len(known) != len(concept_ids) or len(set(unit_ids)) != len(unit_ids):
        raise ValueError('단원 또는 개념 ID가 겹칩니다')
    for edge in edges:
        ends = (edge['from'], edge['to'])
        if edge['kind'] not in RELATIONS:
            raise ValueError(f"알 수 없는 관계 종류입니다: {edge['kind']}")
        if not set(ends) <= known or ends[0] == ends[1]:
            raise ValueError(f'관계의 개념을 확인하세요: {ends}')
        if not edge['reason']:
            raise ValueError(f'관계의 이유가 비어 있습니다: {ends}')
        key = (edge['kind'], frozenset(ends))
        if key in seen:
            raise ValueError(f'같은 관계가 두 번 있습니다: {ends}')
        seen.add(key)
        if edge['kind'] == PREREQUISITE:
            before.setdefault(ends[1], []).append(ends[0])
    try:
        TopologicalSorter(before).prepare()
    except CycleError as error:
        raise ValueError(f'선행 관계가 돌고 돕니다: {error.args[1]}') from error
    alone = known - {end for _, ends in seen for end in ends}
    if alone:
        raise ValueError(f'아무 관계도 없는 개념입니다: {sorted(alone)}')


def save_graph(store, graph, problems):
    """검사한 그래프와 문제를 한 묶음으로 저장한다. 파일에서 빠진 단원·개념·관계는 DB에서도 지운다.

    DB의 단원·개념 ID 앞에는 교육과정 ID를 붙여 다른 학년과 겹치지 않게 한다.
    """
    prefix = graph['id'] + ':'

    def work(tx):
        """점을 갱신하고 빠진 것을 정리한 뒤 개념 관계를 다시 만든다."""
        tx.run('MERGE (c:Curriculum {curriculum_id: $id}) SET c.name = $name, '
               'c.reviewed = $reviewed', id=graph['id'], name=graph['name'],
               reviewed=graph['reviewed']).consume()
        tx.run('''
            MATCH (c:Curriculum {curriculum_id: $id}) UNWIND $units AS row
            MERGE (u:Unit {unit_id: $prefix + row.id})
            SET u.name = row.name, u.order = row.order MERGE (c)-[:HAS_UNIT]->(u)
            ''', id=graph['id'], prefix=prefix, units=graph['units']).consume()
        tx.run('''
            UNWIND $concepts AS row MATCH (u:Unit {unit_id: $prefix + row.unit})
            MERGE (k:Concept {concept_id: $prefix + row.id})
            SET k.name = row.name, k.order = row.order
            WITH u, k OPTIONAL MATCH (other:Unit)-[old:HAS_CONCEPT]->(k) WHERE other <> u
            DELETE old MERGE (u)-[:HAS_CONCEPT]->(k)
            ''', prefix=prefix, concepts=graph['concepts']).consume()

        write_problems(tx, prefix, problems)

        keep = [prefix + concept['id'] for concept in graph['concepts']]
        used = tx.run('MATCH (k:Concept)--(:Problem) WHERE k.concept_id STARTS WITH $prefix '
                      'AND NOT k.concept_id IN $keep RETURN collect(DISTINCT k.name) AS names',
                      prefix=prefix, keep=keep).single()['names']
        if used:
            raise ValueError(f'문제가 연결된 개념은 지울 수 없습니다: {used}')
        tx.run('MATCH (k:Concept) WHERE k.concept_id STARTS WITH $prefix '
               'AND NOT k.concept_id IN $keep DETACH DELETE k', prefix=prefix, keep=keep).consume()
        tx.run('MATCH (u:Unit) WHERE u.unit_id STARTS WITH $prefix '
               'AND NOT u.unit_id IN $keep DETACH DELETE u', prefix=prefix,
               keep=[prefix + unit['id'] for unit in graph['units']]).consume()

        tx.run(f"MATCH (k:Concept)-[r:{'|'.join(RELATIONS)}]->() "
               'WHERE k.concept_id STARTS WITH $prefix DELETE r', prefix=prefix).consume()
        for kind in RELATIONS:
            tx.run(f'''
                UNWIND $edges AS row
                MATCH (a:Concept {{concept_id: $prefix + row.from}}),
                      (b:Concept {{concept_id: $prefix + row.to}})
                CREATE (a)-[:{kind} {{reason: row.reason}}]->(b)
                ''', prefix=prefix,
                   edges=[edge for edge in graph['edges'] if edge['kind'] == kind]).consume()
    store._write(work)


def load_course(store):
    """설정의 개념과 문제를 DB에 반영하고 (그래프, 문제 dict)를 반환한다. 서버를 켤 때도 쓴다."""
    graph = read_graph(CONFIG / 'concepts.yaml')
    problems = read_problems(CONFIG / 'problems.yaml', graph)
    save_graph(store, graph, problems)
    return graph, problems


def main():
    """개념과 문제 파일을 DB에 반영하고 저장한 개수를 출력한다."""
    store = connect(CONFIG / 'database.yaml')
    try:
        store.ensure_schema()
        graph, problems = load_course(store)
    finally:
        store.close()
    print(f"{graph['name']}: 단원 {len(graph['units'])}개, 개념 {len(graph['concepts'])}개, "
          f"관계 {len(graph['edges'])}개, 문제 {len(problems)}개를 저장했습니다.")


if __name__ == '__main__':
    main()
