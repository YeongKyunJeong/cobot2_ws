"""문제의 해설·답·판서 줄을 만든다. 실제로 계산해 풀며, 풀 수 없는 문제는 거절한다."""
from .any_solution import make_any_solution
from .equation import split_ask
from .long_solution import make_long_solution
from .solution import make_solution
from .tone import soften

ANSWERS = {'O': '○', 'X': '×'}


def introduce(number, sentence):
    """쓰기 시작할 때 읽을 안내를 만든다. sentence의 'N번'을 문항 번호로 바꾸고, 번호를 모르면 뺀다."""
    return sentence.replace('N번', f'{number}번' if number else '').strip()


def solve(problem_text, intro, tell=None, full=''):
    """풀이 액션에서 호출한다. SolveProblem 결과 필드의 dict를 반환한다. problem_text는 채점 결과(GradeResult)의 물음,
    full은 problem_store에서 찾은 보기와 선택지까지 있는 글이다. 없으면 물음만으로 푼다.

    explanation의 첫 줄은 쓰기 시작할 때 읽을 안내(intro)이고, 다음 줄부터는 답을 쓰기 시작할 때 읽을 풀이다. 풀이는 옆에서 말해 주듯 '~해요'로 끝낸다(tone).
    계산 문제는 solution, 객관식과 문장 문제는 long_solution, 둘 다 모르는 문제는 any_solution이 푼다. tell(story.Teller)이 없으면 앞의 둘 가운데 계산으로 풀리는 것만 푼다.
    풀 수 없는 문제면 틀린 판서를 막기 위해 판서 줄 없이 NOT_IMPLEMENTED를 반환한다. 말로만 설명하는 문제는 판서 줄이 빈 목록이다.
    """
    full = full or problem_text
    solution = make_solution(*split_ask(problem_text)) or make_long_solution(split_ask(full)[0], tell) or make_any_solution(full, tell)
    if solution is None:
        return {'check_state': 'UNKNOWN', 'code': 'NOT_IMPLEMENTED', 'detail': '풀이를 준비하지 못한 문제예요.'}
    return {'explanation': '\n'.join([intro, *map(soften, solution.steps)]), 'answer': ANSWERS.get(solution.answer, solution.answer),
            'board_lines': solution.lines, 'check_state': 'PASSED', 'code': 'OK', 'detail': ''}
