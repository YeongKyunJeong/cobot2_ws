"""현재 작업 상태를 관리자 화면에 필요한 내용으로 바꾼다.

입력은 LearningService의 상태, 출력은 JSON으로 보낼 dict다. 학생 정보와 해설은 관리자 앱에서 쓰지 않으므로 넣지 않는다.
"""
from .messages import ITEM_INTENTS, ROBOT_CODES, SERVER_CODES, error_source, is_in_place, item_statuses
from .path_block import can_clear, is_blocked
from .records import FINAL_PHASES
from .recovery import is_recovered, recovery_view

TITLES = {'GRADE': '페이지 채점', 'HINT': '힌트 안내', 'SOLVE': '문제 풀이 판서',
          'PREPARE': '공부 준비', 'FETCH': '물품 가져오기', 'RETURN': '일부 물품 정리',
          'CLEANUP': '물품 정리'}
# 작업 종류마다 보여 줄 단계와, 각 phase가 몇 번째 단계인지.
STEPS = {
    'GRADE': (('요청 접수', '촬영 자세', '페이지 촬영', '채점 · 안내', '후퇴 확인'),
              {'EXECUTING': 1, 'OBSERVING': 2, 'GRADING': 3, 'RETREATING': 4}),
    'HINT': (('요청 접수', '힌트 안내'), {'GRADING': 1}),
    'SOLVE': (('요청 접수', '교재 판독 · 확인', '풀이 검산', '판서', '반납 · 확인'),
              {'OBSERVING': 1, 'WAITING_USER': 1, 'SOLVING': 2, 'EXECUTING': 3, 'VERIFYING': 4,
               'RETREATING': 4})}
WAITING = {'WAITING_USER': '학생이 질문에 답하기를 기다리고 있습니다',
           'CANCELING': '로봇이 멈췄다는 확인을 기다리고 있습니다',
           'BLOCKED': '현장 확인을 기다리고 있습니다'}
GUIDES = {
    'SAFETY_STOP': '로봇 주변과 잡고 있는 물건을 확인하세요. 자동으로 다시 움직이지 않습니다. '
                   '안전 정지를 푼 뒤 아래에서 복구를 실행하세요.',
    'OPERATOR_STOP': '관리자가 긴급 정지했습니다. 주변을 확인하고 정지를 푼 뒤 아래에서 복구를 실행하세요.',
    'RECOVERY_FAILED': '복구가 끝나지 않아 보류를 유지합니다. 로봇 주변과 그리퍼를 확인한 뒤 다시 실행하세요.',
    'PAGE_UNREADABLE': '촬영했지만 문제를 읽지 못했습니다. 책 위치와 조명, 카메라 초점을 확인하세요.',
    'CHECK_FAILED': '풀이 검산에 실패해 판서하지 않았습니다. 판독한 식이 교재와 같은지 확인하세요.',
    'UNKNOWN_INTENT': '요청의 뜻을 알 수 없었습니다. 학생에게 다시 요청하도록 안내하세요.',
    'INTERNAL_ERROR': '프로그램 오류입니다. 백엔드 로그를 확인하세요.',
    'NOT_IMPLEMENTED': '작업 관리자에 아직 없는 기능입니다. 고장이 아닙니다.',
    'NOT_FOUND': '요청이나 문항을 찾지 못했습니다. 학생에게 다시 요청하도록 안내하세요.',
    'MODE_MISMATCH': '미리보기에서 예상하지 못한 결과가 나왔습니다. 로봇 주변을 확인하고 작업 관리자를 '
                     '다시 켜세요. 취소로는 풀리지 않습니다.',
    'MANAGER_LOST': '작업 관리자가 다시 시작돼 결과를 알 수 없습니다. 로봇과 물건의 상태를 확인하세요.',
    'INVALID_ITEMS': '요청한 물건을 확인할 수 없습니다. 수학책, 펜, 지우개 중에서 다시 말하도록 안내하세요.',
    'NO_RECORD': '이 세션에서 로봇이 가져온 물건이 없어 옮기지 않았습니다.',
    'ZONE_OCCUPIED': '놓을 곳에 다른 물건이 있습니다. 치운 뒤 다시 요청하세요.',
    'VERIFY_FAILED': '물건이 놓였는지 확인하지 못했습니다. 실제 위치를 직접 확인하세요.',
    'BOOK_STATE_UNKNOWN': '책이 닫혔는지 확인하지 못했습니다. 책을 닫고 다시 요청하세요.',
    'STALE_OBSERVATION': '관측이 요청과 맞지 않아 쓰지 않았습니다. 다시 요청하세요.',
    'ZONE_UNKNOWN': '놓을 곳이 비었는지 확인하지 못했습니다. 카메라 시야를 가리는 것이 있는지 확인하세요.',
    'OPERATOR_STOPPED': '로봇 PC에서 작업자가 멈췄거나 Enter 확인이 끊겼습니다. 주변을 확인한 뒤 다시 요청하세요.',
    'MOTION_INHIBITED': '로봇의 움직임이 막혀 있습니다. 로봇 서버 터미널에 나온 이유를 확인하세요.',
    'RETURN_MODE_MISMATCH': '가져올 때와 다른 제어 방식이라 놓은 자리를 알 수 없습니다. 같은 방식으로 다시 켜거나 직접 정리하세요.',
    'SCAN_FAILED': '페이지 촬영을 마치지 못했습니다. 촬영 프로그램(page_scan_wait.py)의 화면을 확인하세요.',
    'UNSUPPORTED_GLYPH': '로봇이 쓸 수 없는 글자가 풀이에 있어 판서하지 않았습니다. 로봇 고장이 아닙니다.',
    'BOARD_BOUNDS_EXCEEDED': '풀이가 보드보다 길어 판서하지 않았습니다. 로봇 고장이 아닙니다.',
    'SPEAK_FAILED': '안내를 말하지 못해 로봇을 움직이지 않았습니다. 음성 노드와 스피커를 확인하세요.',
    'AUDIO_ERROR': '소리를 내지 못했습니다. 음성 노드와 스피커를 확인하세요.',
    'CAMERA_UNAVAILABLE': '카메라 영상이 오지 않습니다. 카메라 노드와 USB 연결을 확인하세요.',
    'TF_UNAVAILABLE': '카메라의 위치 정보를 받지 못했습니다. 카메라와 로봇 드라이버를 확인하세요.',
    'INVALID_DEPTH': '물건까지의 거리를 재지 못했습니다. 카메라와 물건의 위치를 확인하세요.'}
SOURCES = {'ROBOT': '로봇', 'CAMERA': '카메라 · 인식', 'AI': 'AI', 'ITEM': '물건 · 자리'}
SERVER_GUIDES = {
    'ROBOT': '로봇 제어 노드가 응답하지 않았습니다. 로봇 드라이버와 제어 노드를 확인하세요.',
    'CAMERA': '카메라 인식 노드가 응답하지 않았습니다. AI의 비전 노드와 카메라를 확인하세요.',
    'AI': 'AI 노드가 응답하지 않았습니다. AI 노드가 켜져 있는지, API 키가 맞는지 확인하세요.'}


def guide(state):
    """관리자가 할 일을 반환한다. 같은 서버 오류도 어느 쪽에서 났는지에 따라 다르다. 없으면 빈 문자열이다."""
    code = state['code']
    if is_recovered(state):
        return ''
    if state['phase'] == 'FAILED' and is_blocked(state):
        return ('막은 물건을 치운 뒤 다시 요청하세요. 학생 화면에도 안내했습니다.' if can_clear(state) else
                '원래 있는 물건에 막혔습니다. 책꽂이, 연필꽂이, 매트가 정해진 자리에 있는지 확인하세요.')
    if is_in_place(state):
        return '이미 제자리에 있어 옮기지 않았습니다. 조치할 것은 없습니다.'
    if code in SERVER_CODES:
        return SERVER_GUIDES[error_source(state)]
    if code == 'NOT_FOUND' and state['intent'] in ITEM_INTENTS:
        return '물건을 찾지 못했습니다. 물건이 정해진 자리에 있고 카메라에 보이는지 확인하세요.'
    if code in ROBOT_CODES:
        return GUIDES.get(code, '로봇이 동작을 마치지 못했습니다. 로봇 주변과 그리퍼, 로봇 연결을 직접 '
                                '확인하세요. 다시 요청하거나 취소해도 풀리지 않습니다.')
    return GUIDES.get(code, '')


def task_steps(state, last_phase):
    """작업 단계의 이름과 DONE, ACTIVE, WAITING, STOPPED, SKIPPED 상태 목록을 반환한다."""
    phase = state['phase']
    if state['intent'] in ITEM_INTENTS:
        return [{'name': '요청 접수', 'status': 'DONE'}, *item_statuses(state)]
    names, positions = STEPS.get(state['intent'], (('요청 접수',), {}))
    current = positions.get(last_phase, 0)
    if state['intent'] == 'SOLVE' and last_phase == 'EXECUTING' and not state['check_state']:
        current = 1   # 풀이가 나오기 전의 로봇 동작은 판서가 아니라 촬영 자세 이동이다.
    halted = phase in FINAL_PHASES or phase in ('BLOCKED', 'CANCELING')

    def status(index):
        """마지막으로 진행한 단계와 비교해 단계 하나의 상태를 반환한다."""
        if phase == 'SUCCEEDED' or index < current:
            return 'DONE'
        if phase == 'PREVIEWED':
            return 'SKIPPED'
        if index == current:
            return 'STOPPED' if halted else 'ACTIVE'
        return 'WAITING'
    return [{'name': name, 'status': status(index)} for index, name in enumerate(names)]


def operator_view(service):
    """관리자 앱에 보낼 장비·작업·저장 상태를 반환한다."""
    state, manager = service.state, service.manager
    view = {'mode': manager.mode, 'equipment': manager.equipment, 'db_down': service.db_down,
            'unsaved': service.pending.total(), 'rejected': sorted(service.rejected),
            'manual': service.manual.view(), 'task': None, 'log': service.chat.for_operator()}
    if state:
        phase = state['phase']
        view['task'] = {
            **{key: state[key] for key in (
                'task_id', 'session_id', 'observation_id', 'intent', 'phase', 'code', 'detail',
                'question', 'problem_number', 'problem_text', 'check_state', 'board_lines')},
            'title': TITLES.get(state['intent'], '요청 확인'),
            'request_text': state['request_text'], 'steps': task_steps(state, service.last_phase),
            'stage': state['stage'], 'source': SOURCES.get(error_source(state), ''),
            'waiting': '현장의 안전 확인과 로봇 차단 해제를 기다리고 있습니다' if phase == 'WAITING_USER'
            and state['stage'] == 'WAIT_ROBOT_READY' else WAITING.get(phase, ''),
            'guide': guide(state), 'no_path': is_blocked(state),
            'recovery': recovery_view(state, manager), 'can_cancel': manager.can_cancel}
    return view
