"""현재 작업 상태를 관리자 화면에 필요한 내용으로 바꾼다.

입력은 LearningService의 상태, 출력은 JSON으로 보낼 dict다. 학생 정보와 해설은 관리자 앱에서 쓰지 않으므로 넣지 않는다.
"""
from .records import FINAL_PHASES
from .service import item_statuses

TITLES = {'GRADE': '페이지 채점', 'HINT': '힌트 안내', 'SOLVE': '문제 풀이 판서',
          'PREPARE': '공부 준비', 'CLEANUP': '물건 정리'}
# 작업 종류마다 보여 줄 단계와, 각 phase가 몇 번째 단계인지.
STEPS = {
    'GRADE': (('요청 접수', '촬영 자세', '페이지 촬영', '채점 · 안내', '후퇴 확인'),
              {'EXECUTING': 1, 'OBSERVING': 2, 'GRADING': 3, 'RETREATING': 4}),
    'HINT': (('요청 접수', '힌트 안내'), {'GRADING': 1}),
    'SOLVE': (('요청 접수', '교재 판독 · 확인', '풀이 검산', '판서', '반납 · 확인'),
              {'OBSERVING': 1, 'WAITING_USER': 1, 'SOLVING': 2, 'EXECUTING': 3, 'VERIFYING': 4})}
WAITING = {'WAITING_USER': '학생이 질문에 답하기를 기다리고 있습니다',
           'CANCELING': '로봇이 멈췄다는 확인을 기다리고 있습니다',
           'BLOCKED': '현장 확인을 기다리고 있습니다'}
GUIDES = {
    'SAFETY_STOP': '로봇 주변과 잡고 있는 물건을 확인하세요. 자동으로 다시 움직이지 않습니다. '
                   '작업을 취소한 뒤 ‘로봇 조작’에서 정지를 해제하세요.',
    'OPERATOR_STOP': '관리자가 긴급 정지했습니다. 주변을 확인하고 작업을 취소한 뒤 '
                     '‘로봇 조작’에서 정지를 해제하세요.',
    'PAGE_UNREADABLE': '두 번 촬영했지만 읽지 못했습니다. 책 위치와 조명, 카메라 초점을 확인하세요.',
    'CHECK_FAILED': '풀이 검산에 실패해 판서하지 않았습니다. 판독한 식이 교재와 같은지 확인하세요.',
    'UNKNOWN_INTENT': '요청의 뜻을 알 수 없었습니다. 학생에게 다시 요청하도록 안내하세요.',
    'INTERNAL_ERROR': '프로그램 오류입니다. 백엔드 로그를 확인하세요.',
    'NOT_IMPLEMENTED': '작업 관리자에 아직 없는 기능입니다. 고장이 아닙니다.',
    'NOT_FOUND': '요청이나 문항을 찾지 못했습니다. 학생에게 다시 요청하도록 안내하세요.',
    'MODE_MISMATCH': '미리보기에서 예상하지 못한 결과가 나왔습니다. 로봇 주변을 확인하고 작업 관리자를 '
                     '다시 켜세요. 취소로는 풀리지 않습니다.',
    'MANAGER_LOST': '작업 관리자가 다시 시작돼 결과를 알 수 없습니다. 로봇과 물건의 상태를 확인하세요.',
    **dict.fromkeys(('SERVER_UNAVAILABLE', 'SERVER_LOST', 'GOAL_REJECTED', 'ACTION_FAILED'),
                    'AI 노드가 응답하지 않았습니다. AI 노드가 켜져 있는지, API 키가 맞는지 확인하세요.')}


def task_steps(state, last_phase):
    """작업 단계의 이름과 DONE, ACTIVE, WAITING, STOPPED, SKIPPED 상태 목록을 반환한다."""
    phase = state['phase']
    if state['intent'] in ('PREPARE', 'CLEANUP'):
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
            'manual': service.manual.view(), 'task': None, 'events': list(service.events)}
    if state:
        phase = state['phase']
        view['task'] = {
            **{key: state[key] for key in (
                'task_id', 'session_id', 'observation_id', 'intent', 'phase', 'code', 'detail',
                'question', 'problem_number', 'problem_text', 'check_state', 'board_lines')},
            'title': TITLES.get(state['intent'], '요청 확인'),
            'request_text': state['request_text'], 'steps': task_steps(state, service.last_phase),
            'waiting': WAITING.get(phase, ''), 'guide': GUIDES.get(state['code'], ''),
            'can_cancel': manager.can_cancel}
    return view
