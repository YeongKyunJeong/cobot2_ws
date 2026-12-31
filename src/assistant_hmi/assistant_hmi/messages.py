"""작업 상태를 화면에 보일 말, 물건별 진행, 오류의 원인으로 바꾼다.

입력은 TaskState와 같은 이름의 dict, 출력은 문구와 목록이다. 통신이나 DB에는 접근하지 않는다.
"""
from .path_block import can_clear, is_blocked, kind_of
from .records import FINAL_PHASES
from .recovery import is_recovered

ITEM_NAMES = {'math_book': '수학책', 'pen': '펜', 'eraser': '지우개', 'mechanical_pencil': '샤프'}
ITEM_INTENTS = ('PREPARE', 'FETCH', 'RETURN', 'CLEANUP')    # 물건을 옮기는 작업
# 로봇이 움직이는 단계의 stage. 같은 서버 오류라도 여기서 나면 AI가 아니라 로봇 쪽 문제다.
ROBOT_STAGES = ('VIEW', 'TRANSFER', 'RETREATING', 'WRITE', 'WRITING', 'VIEWING', 'FETCH_ITEM', 'RETURN_ITEM',
                'OBSERVING', 'GRASPING', 'MOVING', 'PLACING', 'VERIFYING')    # 뒤의 다섯은 로봇이 물건을 옮기며 알리는 단계
SERVER_CODES = ('SERVER_UNAVAILABLE', 'SERVER_LOST', 'GOAL_REJECTED', 'ACTION_FAILED')
ROBOT_CODES = ('ROBOT_LOST', 'ROBOT_NOT_READY', 'DRIVER_LOST', 'SAFETY_STOP', 'OPERATOR_STOP',
               'RECOVERY_FAILED', 'GRIP_UNCERTAIN', 'STOP_UNCONFIRMED', 'PLAN_FAILED', 'PLACE_FAILED', 'INVALID_GOAL',
               'OPERATOR_STOPPED', 'MOTION_INHIBITED', 'RETURN_MODE_MISMATCH', 'SCAN_FAILED')
CAMERA_CODES = ('CAMERA_UNAVAILABLE', 'TF_UNAVAILABLE', 'INVALID_DEPTH', 'STALE_OBSERVATION',
                'PAGE_UNREADABLE', 'BOOK_STATE_UNKNOWN', 'ZONE_UNKNOWN')
AI_CODES = ('CHECK_FAILED', 'EMPTY_BOARD_LINES', 'UNKNOWN_INTENT', 'NO_HINT', 'UNSUPPORTED_GLYPH',
            'BOARD_BOUNDS_EXCEEDED', 'SPEAK_FAILED', 'AUDIO_ERROR')
ITEM_CODES = ('INVALID_ITEMS', 'NO_RECORD', 'ZONE_OCCUPIED', 'VERIFY_FAILED')

MESSAGES = {
    'INTERPRETING': '요청을 확인하고 있어요', 'WAITING_USER': '답을 기다리고 있어요',
    'SOLVING': '풀이를 만들고 확인하고 있어요', 'CANCELING': '작업을 멈추고 있어요',
    'CANCELED': '작업을 취소했어요', 'PREVIEWED': '풀이 경로를 미리 확인했어요. 로봇은 쓰지 않았어요',
    'FAILED': '작업을 마치지 못했어요'}
BLOCKED = '로봇에 가까이 가지 말고 관리자에게 알려 주세요'
NOT_WRITTEN = '풀이를 보드에 끝까지 쓰지 못했어요. 풀이는 화면에서 볼 수 있어요'
PATH_BLOCKED = '로봇이 지나갈 길이 막혔어요. 물건을 치우고 다시 말해 주세요'
PLACE_BLOCKED = '물건을 놓을 자리가 막혔어요. 자리를 치우고 다시 말해 주세요'
BESIDE_BLOCKED = '바로 옆에 다른 물건이 있어 집지 못했어요. 치우고 다시 말해 주세요'
CUP_BLOCKED = '펜이 연필꽂이에 너무 붙어 있어요. 조금 떼어 놓고 다시 말해 주세요'
NO_WAY = '로봇이 지나갈 길을 찾지 못했어요. 관리자에게 알려 주세요'
STEP_ASIDE = '촬영할게요. 책에서 손을 떼고 물러나 주세요'
INTENT_MESSAGES = {
    'GRADE': {'EXECUTING': STEP_ASIDE, 'OBSERVING': '풀이를 확인하고 있어요',
              'GRADING': '채점하고 있어요', 'SUCCEEDED': '채점을 마쳤어요'},
    'HINT': {'GRADING': '힌트를 알려 드리고 있어요', 'SUCCEEDED': '힌트를 보고 다시 풀어 볼까요?'},
    'SOLVE': {'OBSERVING': '교재에서 문제를 찾고 있어요', 'EXECUTING': STEP_ASIDE,
              'VERIFYING': '판서 결과를 확인하고 있어요', 'SUCCEEDED': '풀이를 모두 마쳤어요'},
    'CLEANUP': {'SUCCEEDED': '정리를 마쳤어요'}, 'PREPARE': {'SUCCEEDED': '공부 준비를 마쳤어요'}}
ITEM_MESSAGES = {'OBSERVING': '{} 위치를 찾고 있어요', 'EXECUTING': '{} 옮기는 중이에요',
                 'VERIFYING': '{} 위치를 확인하고 있어요'}
CODE_MESSAGES = {
    'PAGE_UNREADABLE': '페이지가 잘 안 보여요. 책을 바로 놓고 다시 말해 주세요',
    'NO_HINT': '이 문제에는 드릴 힌트가 없어요. 필요하면 풀이를 요청해 주세요',
    'HINT_REPEATED': '아까 드린 힌트를 다시 알려 드려요. 그래도 어려우면 풀이를 요청해 주세요',
    'CHECK_FAILED': '풀이를 확인하지 못했어요. 다시 요청해 주세요',
    'UNKNOWN_INTENT': '무엇을 도와드릴지 알 수 없었어요. 다시 말해 주세요',
    'NOT_IMPLEMENTED': '아직 할 수 없는 일이에요. 다른 도움이 필요하면 말해 주세요',
    'NOT_FOUND': '교재에서 문제를 찾지 못했어요. 다시 말해 주세요',
    'STALE_OBSERVATION': '교재가 바뀐 것 같아요. 다시 말해 주세요',
    'EMPTY_BOARD_LINES': '풀이를 만들지 못했어요. 다시 요청해 주세요',
    'MANAGER_LOST': '연결이 끊겨서 끝까지 했는지 알 수 없어요. 다시 말해 주세요',
    'INVALID_ITEMS': '어떤 물건인지 알 수 없었어요. 물건 이름을 다시 말해 주세요',
    'NO_RECORD': '제가 가져온 물건이 없어서 정리할 것이 없어요',
    'ZONE_OCCUPIED': '놓을 자리에 다른 물건이 있어요. 치운 뒤 다시 말해 주세요',
    'VERIFY_FAILED': '물건이 제자리에 놓였는지 확인하지 못했어요. 관리자에게 알려 주세요',
    'CAMERA_UNAVAILABLE': '카메라가 보이지 않아요. 관리자에게 알려 주세요',
    'BOOK_STATE_UNKNOWN': '책이 닫혔는지 알 수 없었어요. 책을 닫고 다시 말해 주세요',
    **dict.fromkeys(ROBOT_CODES, '로봇이 일을 마치지 못했어요. 관리자에게 알려 주세요'),
    'SCAN_FAILED': '페이지를 찍지 못했어요. 책을 바로 놓고 다시 말해 주세요',
    **dict.fromkeys(('SPEAK_FAILED', 'AUDIO_ERROR'), '소리를 내지 못해서 멈췄어요. 관리자에게 알려 주세요'),
    **dict.fromkeys(('ZONE_UNKNOWN', 'TF_UNAVAILABLE', 'INVALID_DEPTH'),
                    '물건의 자리를 정확히 보지 못했어요. 관리자에게 알려 주세요'),
    **dict.fromkeys(SERVER_CODES, 'AI 선생님과 연결하지 못했어요. 잠시 뒤 다시 말해 주세요')}


def is_filming(state):
    """로봇이 교재를 촬영하는 중인지 반환한다. 팀의 작업 관리자는 촬영도 EXECUTING으로 알린다."""
    return state['phase'] == 'EXECUTING' and state.get('stage') == 'VIEWING'


def with_object(name):
    """이름 뒤에 받침에 맞는 ‘을’이나 ‘를’을 붙여 반환한다."""
    return name + ('을' if (ord(name[-1]) - 0xAC00) % 28 else '를')


def is_in_place(state):
    """정리할 물건이 이미 제자리에 있어 옮기지 않았는지 반환한다. 로봇은 이것을 코드가 아니라 detail의 문장으로 알린다."""
    return (state['phase'] == 'FAILED' and not is_recovered(state)
            and '이미 제자리에 있음' in (state.get('detail') or ''))


def is_retreating(state):
    """촬영이나 물건 옮기기를 마친 로봇이 물러나는 중인지 반환한다.

    채점 결과가 나온 뒤의 이동은 stage가 없어도 물러나는 것이다.
    """
    return state['phase'] == 'EXECUTING' and (
        state.get('stage') == 'RETREATING'
        or state.get('intent') == 'GRADE' and bool(state.get('grades')))


def error_source(state):
    """오류가 난 쪽을 ROBOT, CAMERA, AI, ITEM 중 하나로 반환한다. 오류가 아니거나 모르면 빈 문자열이다."""
    code = state.get('code')
    if is_in_place(state):
        return 'ITEM'
    if code in SERVER_CODES:
        if state.get('stage') in ROBOT_STAGES:
            return 'ROBOT'
        return 'CAMERA' if state.get('intent') in ITEM_INTENTS else 'AI'
    return next((source for source, codes in (
        ('ROBOT', ROBOT_CODES), ('CAMERA', CAMERA_CODES), ('AI', AI_CODES), ('ITEM', ITEM_CODES))
        if code in codes), '')


def student_message(state):
    """상태 dict를 학생이 읽을 쉬운 문장으로 바꿔 반환한다. 로봇이 멈춘 상태를 가장 먼저 본다."""
    phase, intent, stage = state['phase'], state.get('intent'), state.get('stage')
    code, moving = state.get('code'), intent in ITEM_INTENTS
    item = ITEM_NAMES.get(state.get('current_object_id'), '물건')
    if phase == 'BLOCKED':
        return BLOCKED
    if is_recovered(state):
        return '로봇이 다시 준비됐어요. 필요한 것을 다시 말해 주세요'
    if is_blocked(state):
        return NO_WAY if not can_clear(state) else {'PLACE': PLACE_BLOCKED, 'BESIDE': f'{item} {BESIDE_BLOCKED}', 'CUP': CUP_BLOCKED,
                                                    'PATH': PATH_BLOCKED}[kind_of(state)]
    if is_in_place(state):
        return f"{item}{'은' if (ord(item[-1]) - 0xAC00) % 28 else '는'} 이미 제자리에 있어요"
    if code == 'NOT_FOUND' and not intent:
        code = 'UNKNOWN_INTENT'    # 문제를 찾기 전, 요청의 뜻을 정하지 못한 것이다.
    if moving and code in ('NOT_FOUND', 'STALE_OBSERVATION'):
        return f'{with_object(item)} 찾지 못했어요. 잘 보이게 놓고 다시 말해 주세요'
    if phase == 'FAILED' and intent == 'SOLVE' and state.get('check_state') == 'PASSED' and state.get('board_lines'):
        return NOT_WRITTEN    # 풀이는 나왔고 판서에서 멈췄다.
    if code == 'NOT_IMPLEMENTED' and intent == 'SOLVE' and stage == 'SOLVE':
        return '이 문제는 아직 풀이를 만들지 못해요. 다른 문제를 말해 주세요'
    if code == 'NOT_IMPLEMENTED' and intent in ('CLEANUP', 'RETURN') and state.get('unresolved_ids'):
        return f"{with_object(', '.join(item_names(state['unresolved_ids'])))} 아직 정리하지 못해요. 직접 정리해 주세요"
    if code == 'NO_HINT' and '이미 맞은' in state.get('detail', ''):
        return '이미 맞은 문제예요. 다른 문제를 말해 주세요'
    if code in SERVER_CODES and error_source(state) != 'AI':
        return CODE_MESSAGES['CAMERA_UNAVAILABLE' if error_source(state) == 'CAMERA' else 'ROBOT_LOST']
    if code in CODE_MESSAGES:
        return CODE_MESSAGES[code]
    if stage == 'WAIT_ROBOT_READY' and phase == 'WAITING_USER':
        return '안전 확인을 기다리고 있어요'
    # 팀의 작업 관리자는 작업이 끝나도 마지막 stage를 남겨 두므로 phase도 함께 본다.
    if phase == 'EXECUTING' and stage in ('WRITING', 'WRITE'):
        return '아크릴판에 풀이를 쓰고 있어요'
    if phase == 'SOLVING' and stage == 'SPEAKING':
        return '풀이를 말로 설명하고 있어요'
    if is_filming(state):
        return '로봇이 페이지를 찍고 있어요. 책을 움직이지 말아 주세요'
    if is_retreating(state):
        return '로봇이 물러나고 있어요. 잠시만 기다려 주세요'
    if phase == 'SUCCEEDED' and intent == 'CLEANUP' and '찾지 못' in (state.get('detail') or ''):    # 책상에 없어 넘어간 물건이 있다.
        return f"정리를 마쳤어요. {state['detail'].rstrip('.')}" if state.get('completed_ids') else '정리할 물건을 찾지 못했어요'
    if phase in INTENT_MESSAGES.get(intent, {}):
        return INTENT_MESSAGES[intent][phase]
    if phase in ITEM_MESSAGES:
        return ITEM_MESSAGES[phase].format(item)
    if phase == 'SUCCEEDED' and moving:
        names = ', '.join(item_names(state.get('completed_ids') or ())) or '물건'
        if state.get('detail') in ('이미 가져왔습니다.', '이미 정리했습니다.'):    # 로봇이 움직이지 않은 까닭이다.
            return f"{with_object(names)} 이미 {'가져왔어요' if intent == 'FETCH' else '정리했어요'}"
        return with_object(names) + (' 가져왔어요' if intent == 'FETCH' else ' 정리했어요')
    return MESSAGES.get(phase, '상태를 확인하고 있어요')


def item_names(items):
    """물건 번호 목록을 화면에 보일 이름으로 바꾼다. 모르는 물건은 번호를 그대로 쓴다."""
    return [ITEM_NAMES.get(item, item) for item in items]


def item_statuses(state):
    """이 작업에서 지금까지 확인된 물건의 이름과 진행 상태를 순서대로 반환한다.

    작업 관리자는 요청한 물건의 전체 목록을 보내지 않는다. 요청하지 않은 물건이 기다리는 것처럼 보이지 않게
    완료, 진행 중, 미확인으로 알려 온 물건만 넣는다.
    """
    if state['intent'] not in ITEM_INTENTS:
        return []
    done, unresolved = state['completed_ids'], state['unresolved_ids']
    halted = state['phase'] in FINAL_PHASES or state['phase'] in ('BLOCKED', 'CANCELING')

    def status(item):
        """물건 하나의 상태를 확인된 결과부터 차례로 판단해 반환한다."""
        if item in done:
            return 'DONE'
        if item in unresolved:
            return 'UNRESOLVED'
        return 'STOPPED' if halted else 'ACTIVE'
    items = dict.fromkeys(item for item in (*done, state['current_object_id'], *unresolved) if item)
    return [{'name': name, 'status': status(item)} for item, name in zip(items, item_names(items))]
