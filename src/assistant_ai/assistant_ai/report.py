"""채점 결과를 학생에게 들려줄 문장으로 만든다. 정답은 말하지 않는다."""
from assistant_ai.grade import UNFINISHED
from assistant_ai.page_grader import MISSING

ONES = ('', '한', '두', '세', '네', '다섯', '여섯', '일곱', '여덟', '아홉')
TENS = ('', '열', '스물', '서른', '마흔', '쉰', '예순', '일흔', '여든', '아흔')
# 글씨를 못 읽은 것이 아니라 문제를 풀지 못해 채점하지 못한 이유와, 문항마다 화면에 보일 말
UNSOLVED = {'풀 수 없는 문제': '아직 채점하지 못하는 문제예요.', '안내문을 읽지 못함': '문제의 안내문을 읽지 못했어요.',
            MISSING: '사진에서 문제를 찾지 못했어요.', UNFINISHED: '맞게 풀고 있어요. 답까지 구해 보세요.'}
FEEDBACK = {'CORRECT': '맞았어요.', 'INCORRECT': '답이 달라요. 다시 풀어 보세요.', 'BLANK': '아직 풀지 않았어요.'}


def count_problems(count):
    """1~99를 문제를 세는 말로 바꾼다. 예: 9 -> '아홉 문제', 20 -> '스무 문제'."""
    ten, one = divmod(count, 10)
    return ('스무' if count == 20 else TENS[ten] + ONES[one]) + ' 문제'


def list_numbers(numbers):
    """문제 번호 목록을 '은/는'까지 붙인 말로 바꾼다. 셋 이상 이어진 번호는 묶는다. 예: '1번, 5번부터 9번까지는'."""
    runs = []
    for number in sorted(numbers):
        if runs and number == runs[-1][-1] + 1:
            runs[-1].append(number)
        else:
            runs.append([number])
    names = []
    for run in runs:
        names += [f'{run[0]}번부터 {run[-1]}번까지'] if len(run) > 2 else [f'{number}번' for number in run]
    text = '과 '.join(names) if len(names) == len(numbers) == 2 else ', '.join(names)
    return text + ('는' if text.endswith('까지') else '은')


def feedback(grade):
    """문항 하나의 결과를 화면에 보일 한 문장으로 반환한다."""
    return FEEDBACK.get(grade.state) or UNSOLVED.get(grade.reason, '글씨를 확실히 읽지 못했어요.')


def summarize(grades):
    """{번호: Grade}를 요약한 문장을 반환한다. 맞은 개수, 틀린 번호, 안 푼 번호, 풀다 만 번호, 채점하지 못한 번호 순서다.

    "맞혔어요"는 "마쳤어요"와 똑같이 들리므로 쓰지 않는다.
    """
    def pick(state, unsolved=False):
        """state인 번호를 고른다. UNCERTAIN은 채점하지 못한 이유로 나눈다."""
        return [number for number, grade in grades.items()
                if grade.state == state and (grade.reason in UNSOLVED) == unsolved]
    total, right = count_problems(len(grades)), len(pick('CORRECT'))
    if right == len(grades):
        return f'채점했어요. {total}를 모두 맞았어요.'
    said = ['채점했어요.', f'{total} 중 {count_problems(right)}를 맞았어요.' if right else f'{total} 중 맞은 문제가 없어요.']
    wrong, blank = pick('INCORRECT'), pick('BLANK')
    if wrong:
        said.append(f'{list_numbers(wrong)} ' + ('틀렸고,' if blank else '틀렸어요.'))
    if blank:
        said.append(f'{list_numbers(blank)} 안 풀었어요.')
    if unsure := pick('UNCERTAIN'):
        said.append(f'{list_numbers(unsure)} 글씨를 확실히 못 읽었어요. 다시 확인해 주세요.')
    unsolved = pick('UNCERTAIN', True)
    if partly := [number for number in unsolved if grades[number].reason == UNFINISHED]:
        said.append(f'{list_numbers(partly)} 아직 답을 안 썼어요.')
    if unsolved := [number for number in unsolved if number not in partly]:
        said.append(f'{list_numbers(unsolved)} 채점하지 못했어요.')
    return ' '.join(said)
