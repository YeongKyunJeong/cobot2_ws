"""문제의 해설·답·판서 줄을 만든다. 계산식은 실제로 풀고, 방정식은 고정 예제만 답한다."""
from .explain import explain


def introduce(number, sentence):
    """쓰기 시작할 때 읽을 안내를 만든다. sentence의 'N번'을 문항 번호로 바꾸고, 번호를 모르면 뺀다."""
    return sentence.replace('N번', f'{number}번' if number else '').strip()


def solve(problem_text, example, intro):
    """풀이 액션에서 호출한다. SolveProblem 결과 필드의 dict를 반환한다.

    explanation의 첫 줄은 쓰기 시작할 때 읽을 안내(intro)이고, 다음 줄부터는 답을 쓰기 시작할 때 읽을 풀이다.
    풀 수 없는 문제면 틀린 판서를 막기 위해 판서 줄 없이 NOT_IMPLEMENTED를 반환한다.
    """
    if solved := explain(problem_text):
        answer, _, steps, lines = solved
        return {'explanation': '\n'.join([intro, *steps]), 'answer': answer, 'board_lines': lines,
                'check_state': 'PASSED', 'code': 'OK', 'detail': ''}
    if problem_text.replace(' ', '') != example['problem'].replace(' ', ''):
        return {'check_state': 'UNKNOWN', 'code': 'NOT_IMPLEMENTED',
                'detail': '계산식과 예제 문제만 풀 수 있습니다.'}
    return {'explanation': f"{intro}\n{example['explanation']}", 'answer': example['answer'],
            'board_lines': list(example['board_lines']), 'check_state': 'PASSED',
            'code': 'OK', 'detail': '모의 응답(고정 예제)'}
