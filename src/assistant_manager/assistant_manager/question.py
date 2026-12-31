"""학생에게 물을 문장과 선택지 문구를 만든다. ROS 통신과 장비를 사용하지 않는다."""
import re

READINGS = {'+': ' 더하기 ', '-': ' 빼기 ', '²': ' 제곱'}
ROBOT_STOPPED = '로봇이 멈췄어요. 가까이 가지 말고 관리자에게 알려 주세요.'
NOT_READY = '로봇이 준비되지 않아서 요청을 끝내지 못했어요.'
# 결과 코드별로 말할 문장. 없는 코드는 상태의 설명에서 끝의 괄호를 빼고 읽는다
SPOKEN_FAILURES = {
    **dict.fromkeys(('SERVER_UNAVAILABLE', 'ROBOT_NOT_READY', 'GOAL_REJECTED', 'ACTION_FAILED',
                     'INVALID_GOAL'), NOT_READY),
    'NOT_FOUND': '물건을 찾지 못했어요.', 'INVALID_ITEMS': '그 물건은 아직 옮길 수 없어요.',
    'VERIFY_FAILED': '물건이 제대로 놓였는지 확인하지 못했어요.'}
# 물품 작업이 성공으로 끝났지만 알려 줄 것이 있을 때의 상태 설명. 앞의 둘은 화면(HMI)도 같은 문장으로 알아본다
ALREADY_FETCHED, ALREADY_TIDIED = '이미 가져왔습니다.', '이미 정리했습니다.'
NOTHING_TO_TIDY = '정리할 물건을 찾지 못했습니다.'
SKIPPED = '찾지 못해 넘어갔습니다.'
SPOKEN_NOTICES = {ALREADY_FETCHED: '이미 가져왔어요. 또 필요하면 다시 가져다 달라고 말해 주세요.',
                  ALREADY_TIDIED: '이미 제자리에 있어요.', NOTHING_TO_TIDY: '정리할 물건을 찾지 못했어요.'}
GRADE_WAIT = '사진을 다 찍었어요. 채점하는 데 몇 분 걸려요. 잠시만 기다려 주세요.'
GRADE_NOTICE = '아직 채점하고 있어요. 조금만 기다려 주세요.'  # 채점이 길어질 때 일정한 간격으로 읽는다
# 채점이 실패한 코드별로 말할 문장. 없는 코드는 GRADE_FAILED를 읽는다
GRADE_FAILED = '채점을 끝내지 못했어요. 다시 말해 주세요.'
GRADE_FAILURES = {
    **dict.fromkeys(('SERVER_UNAVAILABLE', 'ROBOT_NOT_READY', 'NOT_IMPLEMENTED'),
                    '채점할 준비가 안 됐어요. 관리자에게 알려 주세요.'),
    'SCAN_FAILED': '페이지를 찍지 못했어요. 책이 바로 놓여 있는지 확인하고 다시 말해 주세요.',
    'PAGE_UNREADABLE': '페이지가 잘 안 보여요. 책을 바로 놓고 다시 말해 주세요.'}

RECOVERED = '로봇을 다시 쓸 수 있어요. 필요한 것을 다시 말해 주세요.'
WIPE_NOTICE = '기존 판서를 지울게요.'  # 보드에 글씨가 남아 있어 쓰기 전에 지울 때 읽는다
NOT_WRITTEN = '풀이를 끝까지 쓰지 못했어요. 관리자에게 알려 주세요.'
# 풀이가 실패한 코드별로 말할 문장. 없는 코드는 상태의 설명을 읽는다
SOLVE_FAILURES = {
    **dict.fromkeys(('SERVER_UNAVAILABLE', 'SERVER_LOST', 'ROBOT_NOT_READY', 'GOAL_REJECTED',
                     'INVALID_GOAL'), NOT_READY),
    **dict.fromkeys(('ACTION_FAILED', 'PLAN_FAILED', 'VERIFY_FAILED', 'OPERATOR_STOPPED',
                     'MOTION_INHIBITED', 'UNSUPPORTED_GLYPH', 'BOARD_BOUNDS_EXCEEDED'), NOT_WRITTEN)}


def find_said_page(text):
    """요청문에서 책에 인쇄된 쪽 번호를 반환한다. 없으면 빈 글이다. 예: '142쪽 5번 풀어 주세요' → '142'"""
    found = re.search(r'(\d+)\s*(?:쪽|페이지)', text)
    return found[1] if found else ''


def is_long(problem):
    """소리 내어 끝까지 읽기에는 긴 문제인지 반환한다. 객관식과 문장으로 된 문제다."""
    return '①' in problem or len(re.findall('[가-힣]', problem)) > 15


def topic_particle(text):
    """앞말 뒤에 붙일 '은' 또는 '는'을 반환한다. 읽었을 때 받침이 없는 끝 글자만 '는'이다."""
    return '는' if text[-1:] in tuple('2459x') else '은'


def skipped_notice(labels):
    """전체 정리에서 찾지 못해 넘어간 물건을 알릴 문장을 반환한다. 예: 펜은 찾지 못해 넘어갔습니다."""
    last = labels[-1][-1]
    return f'{", ".join(labels)}{"은" if (ord(last) - 0xAC00) % 28 else "는"} {SKIPPED}'


def read_formula(formula):
    """판독한 식을 소리 내어 읽을 문장으로 바꿔 반환한다. 예: 2x+3=11 → 2x 더하기 3은 11"""
    sides = []
    for side in re.sub(r'\s+', '', formula).split('='):
        side = re.sub(r'^-', '마이너스 ', side)
        for sign, reading in READINGS.items():
            side = side.replace(sign, reading)
        sides.append(side.strip())
    return ' '.join(side + topic_particle(side) for side in sides[:-1]) + (
        ' ' if len(sides) > 1 else '') + sides[-1]


def confirm_question(number, formula):
    """풀이 전에 번호와 식을 확인하는 질문을 반환한다."""
    return f'{number}번, {read_formula(formula)}, 맞나요?'


def problem_labels(problems):
    """문항 선택지 문구 목록을 반환한다. 번호가 겹치는 문항에는 식을 함께 적는다."""
    numbers = [item.problem_number for item in problems]
    return [f'{item.problem_number}번' if numbers.count(item.problem_number) == 1
            else f'{item.problem_number}번 · {item.text}' for item in problems]


def name_objects(objects):
    """(이름, 구역, 개별 ID) 목록을 서로 다른 선택지 문구로 바꾼다. 겹칠 때만 구역과 ID를 덧붙인다."""
    names = [name for name, _, _ in objects]
    for parts in (1, 2):
        names = [name if names.count(name) == 1 else ' '.join([item[0], *item[1:1 + parts]])
                 for name, item in zip(names, objects)]
    return names


def solve_sentence(state):
    """풀이 작업에서 읽을 문장을 반환한다. 판서를 시작할 때는 해설의 첫 줄(시작 안내), 못 끝내면 그 사유다.

    나머지 해설은 답을 쓰기 시작할 때 Speaker.explain이 읽는다.
    """
    if state.phase == 'EXECUTING':
        return state.explanation.split('\n')[0]
    if state.phase == 'BLOCKED':
        return ROBOT_STOPPED
    if state.phase != 'FAILED':
        return ''
    return SOLVE_FAILURES.get(state.code) or re.sub(r'\s*\([^()]*\)$', '', state.detail)


def failure_sentence(state):
    """물품 작업이 실패하거나 보류됐을 때, 로봇이 옮기지 않고 끝냈을 때 음성으로 읽을 문장을 반환한다. 읽지 않을 상태면 빈 문자열이다.

    통신 이름처럼 말로 듣기 어려운 사유는 짧은 안내로 바꾼다. 자세한 내용은 TaskState에 남는다.
    """
    if state.intent not in ('PREPARE', 'FETCH', 'RETURN', 'CLEANUP'):
        return ''
    if state.phase == 'BLOCKED':
        return ROBOT_STOPPED
    if state.phase == 'SUCCEEDED':
        return SPOKEN_NOTICES.get(state.detail) or (state.detail if state.detail.endswith(SKIPPED) else '')
    if state.phase != 'FAILED':
        return ''
    return SPOKEN_FAILURES.get(state.code) or re.sub(r'\s*\([^()]*\)$', '', state.detail)


def announcement(state):
    """질문이 아닌데 음성으로 읽을 문장을 반환한다. 읽을 것이 없으면 빈 문자열이다.

    채점은 기다려 달라는 안내, AI가 만든 결과 요약, 실패 사유를 읽는다. 힌트는 줄 힌트가 없을 때만 읽는다. 힌트 자체는
    HintFlow가 단계로 말한다. 풀이는 판서를 시작할 때의 안내와 실패를, 나머지 작업은 실패만 읽는다.
    """
    if state.phase == 'FAILED' and state.stage == 'RECOVERED':
        return RECOVERED
    if state.intent == 'HINT':
        return state.detail if (state.phase, state.code) == ('FAILED', 'NO_HINT') else ''
    if state.intent == 'SOLVE':
        return solve_sentence(state)
    if state.intent != 'GRADE':
        return failure_sentence(state)
    return {'GRADING': GRADE_WAIT, 'SUCCEEDED': state.detail, 'BLOCKED': ROBOT_STOPPED,
            'FAILED': GRADE_FAILURES.get(state.code, GRADE_FAILED)}.get(state.phase, '')
