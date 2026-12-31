"""문제의 해설·답·판서 줄을 만든다. 실제로 계산해 풀며, 풀 수 없는 문제는 거절한다."""
from .equation import split_ask
from .solution import make_solution

ANSWERS = {'O': '○', 'X': '×'}


def introduce(number, sentence):
    """쓰기 시작할 때 읽을 안내를 만든다. sentence의 'N번'을 문항 번호로 바꾸고, 번호를 모르면 뺀다."""
    return sentence.replace('N번', f'{number}번' if number else '').strip()


def solve(problem_text, intro):
    """풀이 액션에서 호출한다. SolveProblem 결과 필드의 dict를 반환한다. problem_text는 채점 결과(GradeResult)의 문제 글이다.

    explanation의 첫 줄은 쓰기 시작할 때 읽을 안내(intro)이고, 다음 줄부터는 답을 쓰기 시작할 때 읽을 풀이다.
    풀 수 없는 문제면 틀린 판서를 막기 위해 판서 줄 없이 NOT_IMPLEMENTED를 반환한다. 말로만 설명하는 문제는 판서 줄이 빈 목록이다.
    """
    solution = make_solution(*split_ask(problem_text))
    if solution is None:
        return {'check_state': 'UNKNOWN', 'code': 'NOT_IMPLEMENTED', 'detail': '풀이를 준비하지 못한 문제입니다.'}
    return {'explanation': '\n'.join([intro, *solution.steps]), 'answer': ANSWERS.get(solution.answer, solution.answer),
            'board_lines': solution.lines, 'check_state': 'PASSED', 'code': 'OK', 'detail': ''}
