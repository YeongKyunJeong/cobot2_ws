"""문제의 해설·답·판서 줄을 만든다. 현재는 고정 예제만 답하는 모의 구현이다."""


def solve(problem_text, example):
    """풀이 액션에서 호출한다. SolveProblem 결과 필드의 dict를 반환한다.

    문제가 예제와 다르면 틀린 판서를 막기 위해 판서 줄 없이 NOT_IMPLEMENTED를 반환한다.
    """
    if problem_text.replace(' ', '') != example['problem'].replace(' ', ''):
        return {'check_state': 'UNKNOWN', 'code': 'NOT_IMPLEMENTED',
                'detail': '모의 풀이는 예제 문제만 지원합니다.'}
    return {'explanation': example['explanation'], 'answer': example['answer'],
            'board_lines': list(example['board_lines']), 'check_state': 'PASSED',
            'code': 'OK', 'detail': '모의 응답(고정 예제)'}
