"""학생에게 물을 문장과 선택지 문구를 만든다. ROS 통신과 장비를 사용하지 않는다."""
import re

READINGS = {'+': ' 더하기 ', '-': ' 빼기 ', '²': ' 제곱'}
NOT_READY = '로봇이 준비되지 않아서 요청을 끝내지 못했어요.'
# 결과 코드별로 말할 문장. 없는 코드는 상태의 설명에서 끝의 괄호를 빼고 읽는다
SPOKEN_FAILURES = {
    **dict.fromkeys(('SERVER_UNAVAILABLE', 'ROBOT_NOT_READY', 'GOAL_REJECTED', 'ACTION_FAILED',
                     'INVALID_GOAL'), NOT_READY),
    'NOT_FOUND': '물건을 찾지 못했어요.', 'INVALID_ITEMS': '그 물건은 아직 옮길 수 없어요.',
    'VERIFY_FAILED': '물건이 제대로 놓였는지 확인하지 못했어요.'}


def topic_particle(text):
    """앞말 뒤에 붙일 '은' 또는 '는'을 반환한다. 읽었을 때 받침이 없는 끝 글자만 '는'이다."""
    return '는' if text[-1:] in tuple('2459x') else '은'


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


def failure_sentence(state):
    """물품 작업이 실패하거나 보류됐을 때 음성으로 읽을 문장을 반환한다. 읽지 않을 상태면 빈 문자열이다.

    통신 이름처럼 말로 듣기 어려운 사유는 짧은 안내로 바꾼다. 자세한 내용은 TaskState에 남는다.
    """
    if state.intent not in ('PREPARE', 'FETCH', 'RETURN', 'CLEANUP'):
        return ''
    if state.phase == 'BLOCKED':
        return '로봇이 멈췄어요. 가까이 가지 말고 관리자에게 알려 주세요.'
    if state.phase != 'FAILED':
        return ''
    return SPOKEN_FAILURES.get(state.code) or re.sub(r'\s*\([^()]*\)$', '', state.detail)
