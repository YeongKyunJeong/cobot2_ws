"""작업 관리자의 상태를 화면에 알리고 학습 기록에 순서대로 저장한다.

입력은 학생 요청과 TaskState(팀 문서 v0.6), 출력은 학생용 상태 dict다. DB 저장이 실패하면 저장만
다시 시도하며, 작업을 다시 실행하지 않는다.
"""
import asyncio
import logging
from collections import Counter
from datetime import datetime, timezone
from functools import partial
from uuid import NAMESPACE_OID, uuid4, uuid5

from neo4j.exceptions import Neo4jError, ServiceUnavailable, SessionExpired

from .chat import ChatLog
from .devices import Devices
from .messages import ITEM_NAMES, is_filming, is_retreating, item_statuses, student_message
from .path_block import can_clear, kind_of, sample_photo, take_photo
from .records import FINAL_PHASES
from .textbook import page_of, save_grades, save_hint

GATE_NOTICES = {'MANUAL': '장비 점검 중이에요. 끝나면 다시 시작할 수 있어요.',
                'ROBOT_LOCKED': '로봇이 멈춰 있어요. 관리자를 불러 주세요.',
                'MANAGER_OFFLINE': '로봇 선생님과 연결하고 있어요. 계속 보이면 관리자를 불러 주세요.'}


def _iso(value):
    """시각을 브라우저가 읽을 수 있는 문자열로 바꾼다. 없으면 None이다."""
    return value.isoformat() if value else None


def _can_retry(error):
    """DB가 잠시 꺼진 것처럼 다시 시도하면 해결될 오류인지 반환한다."""
    return isinstance(error, (ServiceUnavailable, SessionExpired)) or (
        isinstance(error, Neo4jError) and error.is_retryable())


class LearningService:
    """현재 작업, 접속한 화면, 저장 대기열을 관리한다."""

    def __init__(self, store, retry_seconds, concept_prefix, retry_days):
        """저장소와 설정을 보관한다. manager, manual, operator_view는 만든 뒤 연결한다.

        retry_seconds는 저장 재시도 간격(초), concept_prefix는 DB의 개념 ID 앞에 붙는 말,
        retry_days는 도움 받은 문제를 다시 세기까지의 날수다.
        """
        self.store = store
        self.retry_seconds = retry_seconds
        self.concept_prefix = concept_prefix
        self.retry_days = retry_days
        self.manager = None
        self.state = None
        self.owner = None
        self.desk_student = None    # 지금 학생 웹에 접속한 학생. 음성 요청의 주인으로 본다.
        self.on_student = lambda student_id: None   # 접속한 학생이 바뀌면 부를 함수
        self.task_id = None
        self.grades = []            # 이번 세션의 최근 채점 결과와 지금까지 알려 준 힌트
        self.pages = []             # 이번 세션에서 채점한 결과 전부. 앞에서 채점한 쪽의 힌트를 찾을 때 쓴다.
        self.session_id = None      # DB에 저장하는 세션 번호. 정리를 마치면 비운다.
        self.task_session = None    # 현재 작업을 저장한 세션 번호
        self.session_times = {'started_at': None, 'ended_at': None}
        self.saved = set()          # 현재 작업에서 이미 저장한 채점·힌트·풀이
        self.expected = {}          # 접수됐지만 첫 상태가 오지 않은 요청. {작업 번호: _begin의 인자}
        self.seen = set()           # 이미 기록을 시작했거나 무시하기로 한 작업 번호
        self.holding, self.held = 0, []   # 주인을 확인하는 동안 미뤄 둔 상태
        self.last_phase = 'INTERPRETING'
        self.left = ''              # 로그아웃하기 전에 끝난 작업. 다시 로그인한 화면에는 보이지 않는다.
        self.started = 0.           # 현재 작업을 처음 안 시각(초). 이보다 오래된 사진은 쓰지 않는다.
        self.block = None           # 길이 막혀 끝난 작업의 {task_id, kind, item, photo(JPEG 또는 None)}
        self.finding = None         # 막은 물건의 사진을 찾는 작업
        self.chat = ChatLog()       # 이번 세션의 대화와 진행
        self.screens = {}
        self.operator_screens = set()
        self.operator_view = None
        self.manual = None          # 관리자의 수동 조작. 만든 뒤 연결한다.
        self.devices = Devices(None, None, self.notify)      # 로봇과 카메라의 연결. 모의 실행에서는 켤 수 없다.
        self.queue = asyncio.Queue()
        self.pending = Counter()
        self.rejected = set()
        self.db_down = False
        self.saver = None

    def start(self):
        """백엔드가 켜질 때 저장 담당을 시작한다."""
        self.saver = asyncio.create_task(self._save_loop())

    async def close(self):
        """작업을 멈추고, DB가 켜져 있으면 남은 기록을 저장한 뒤 종료한다."""
        await self.manual.close()
        await self.manager.close()
        while self.pending and not self.db_down:
            await asyncio.sleep(0.05)
        if self.pending:
            logging.error('DB가 꺼져 있어 저장하지 못한 기록이 %d건 있습니다', self.pending.total())
        self.saver.cancel()
        await asyncio.gather(self.saver, return_exceptions=True)

    def seat(self, student_id):
        """지금 접속한 학생을 바꾼다. None이면 아무도 없다. 실제로 바뀌었을 때만 알린다."""
        if student_id != self.desk_student:
            self.desk_student = student_id
            self.on_student(student_id)

    def start_fresh(self, student_id):
        """새로 로그인한 학생의 화면을 처음부터 시작한다. 진행 중인 작업과 채점 기록은 그대로 둔다."""
        if self.state and self.owner == student_id and not self.manager.active:
            self.left = self.state['task_id']
            self.chat.clear()

    async def submit(self, student_id, request_id, text):
        """학생의 요청을 작업 관리자에게 보내고 접수 결과를 반환한다. 기록은 첫 상태를 받을 때 시작한다.

        작업의 첫 상태가 접수 응답보다 먼저 올 수 있다. 음성 요청으로 잘못 기록하지 않도록 응답을
        받을 때까지 상태 처리를 미룬다.
        """
        self.holding += 1
        try:
            reply = await self.manager.submit(request_id, 'TEXT', text, student_id)
            if reply['accepted'] and not reply['repeated'] and reply['task_id'] not in self.seen:
                self.expected[reply['task_id']] = student_id, request_id, text, 'TEXT'
        finally:
            self._release()
        return reply

    async def answer(self, task_id, prompt_id, choice_id):
        """학생이 고른 답을 보내고 대화에 남긴다. 접수되지 않으면 남긴 말을 지운다."""
        state = self.state
        label = next((choice['label'] for choice in state['choices']
                      if choice['choice_id'] == choice_id), '') if state['prompt_id'] == prompt_id else ''
        # 다음 상태가 응답보다 먼저 올 수 있어 보내기 전에 적는다.
        line = self.chat.add('STUDENT', datetime.now(timezone.utc), task_id, label) if label else None
        reply = await self.manager.answer(task_id, prompt_id, choice_id)
        if line and not reply['accepted']:
            self.chat.remove(line)
        self.notify()
        return reply

    def _release(self):
        """기다리는 응답이 더 없으면 미뤄 둔 상태를 온 순서대로 처리한다."""
        self.holding -= 1
        while self.held and not self.holding:
            self.on_state(self.held.pop(0))

    def resume(self, state):
        """백엔드가 켜지기 전에 시작된 작업을 받았을 때 부른다. 이어서 쓸 기록을 찾는 작업을 반환한다.

        찾는 동안 온 다음 상태가 먼저 처리되지 않게, 반환하기 전부터 상태 처리를 미룬다.
        """
        self.holding += 1
        self.held.insert(0, state)
        return self._resume(state)

    async def _resume(self, state):
        """저장된 기록이 있으면 이어서 쓴다. 기록이 없는 끝난 작업은 누구의 것인지 알 수 없어 무시한다."""
        owner, task_id = None, state['task_id']
        try:
            owner = await asyncio.to_thread(self.store.get_owner, task_id)
        except Exception:
            logging.exception('이전 작업의 주인을 찾지 못했습니다: %s', task_id)
        if owner:
            self.owner, self.task_id = owner['student_id'], task_id
            self.session_id = self.task_session = owner['session_id']
            self.session_times = {'started_at': owner['started_at'], 'ended_at': None}
        if owner or state['phase'] in FINAL_PHASES:
            self.seen.add(task_id)
        self._release()

    def _begin(self, task_id, session_id, student_id, request_id, text, source):
        """새 작업의 주인을 정하고 세션과 요청 기록을 저장 대기열에 넣는다.

        작업 관리자는 학생을 모르므로 다른 학생이 로그인해도 같은 세션 번호를 보낼 수 있다.
        그래서 저장할 번호는 받은 번호와 로그인한 학생으로 계산한다. 학생이 다르면 늘 다른
        세션이고, 백엔드를 다시 켜도 같은 학생이면 같은 세션이다.
        """
        now = datetime.now(timezone.utc)
        session_id = self.task_session = f"s-{uuid5(NAMESPACE_OID, f'{session_id}/{student_id}').hex}"
        if self.session_id and self.session_id != session_id:
            self._save(task_id, self.store.end_session, self.session_id, now)
        if self.session_id != session_id:
            self.session_times = {'started_at': now, 'ended_at': None}
            self.grades, self.pages = [], []
            self.chat.clear()
        self.owner, self.task_id, self.session_id = student_id, task_id, session_id
        self.seen.add(task_id)
        self.last_phase, self.saved = 'INTERPRETING', set()
        self.started, self.block = now.timestamp(), None
        self.chat.add('STUDENT', now, task_id, text)
        if student_id:
            self._save(task_id, self.store.start_session, session_id, student_id, 'math', now)
        else:
            logging.warning('학생을 고르지 않아 채점 결과를 남길 수 없는 요청입니다: %s', task_id)
        self._save(task_id, self.store.save_request, task_id, request_id, session_id, text,
                   source, self.manager.mode, now)

    def owns(self, student_id, task_id):
        """현재 작업이 이 학생의 작업인지 반환한다. 답변과 취소 전에 확인한다."""
        return bool(self.state) and self.owner == student_id and self.state['task_id'] == task_id

    def on_state(self, state):
        """작업 관리자가 상태를 발행할 때마다 저장을 예약하고 모든 화면을 갱신한다."""
        if self.holding:
            self.held.append(state)
            return
        task_id = state['task_id']
        if task_id != self.task_id:
            if task_id in self.seen:
                return    # 이미 지나간 작업의 늦은 상태다.
            # 음성 요청은 이 서버를 거치지 않고 작업 관리자에게 바로 가므로 여기서 처음 안다.
            request = self.expected.pop(
                task_id, (self.desk_student, task_id, state['request_text'], 'VOICE'))
            self._begin(task_id, state['session_id'], *request)
        state = {**state, 'session_id': self.task_session}
        self.state = state
        if state['phase'] in ('INTERPRETING', 'OBSERVING', 'WAITING_USER', 'GRADING', 'SOLVING',
                              'EXECUTING', 'VERIFYING'):
            if not is_retreating(state):
                self.last_phase = 'OBSERVING' if is_filming(state) else state['phase']
            elif state['grades'] or state['check_state']:    # 촬영하러 가기 전에 비켜서는 것은 세지 않는다.
                self.last_phase = 'RETREATING'
        self.chat.follow(state)
        self._save(task_id, self.store.save_state, state)
        self._keep_results(state)
        if can_clear(state) and not self.block:
            self.block = {'task_id': task_id, 'kind': kind_of(state), 'item': state['current_object_id'], 'photo': None}
            self.finding = asyncio.create_task(self._find_photo(self.block, state['detail']))
        if state['intent'] == 'CLEANUP' and state['phase'] == 'SUCCEEDED':
            self._save(task_id, self.store.end_session, self.session_id, state['stamp'])
            self.session_id = None
            self.session_times['ended_at'] = state['stamp']
        self.notify()

    async def _find_photo(self, block, detail):
        """길을 막은 물건의 사진을 찾아 화면에 알린다. 다음 작업이 사진을 덮어쓰기 전에 가져 둔다."""
        try:
            block['photo'] = await (asyncio.to_thread(sample_photo) if self.manager.mode == 'MOCK'
                                    else asyncio.to_thread(take_photo, detail, self.started, item=block['item']))
        except Exception:
            logging.exception('길을 막은 물건의 사진을 만들지 못했습니다')
        self.notify()

    def _keep_results(self, state):
        """상태에 담긴 채점·힌트·풀이를 작업마다 한 번씩 저장하고 화면용으로 기억한다."""
        task_id, grades = state['task_id'], state['grades']
        if state['intent'] == 'GRADE' and grades and self._first('GRADE'):
            # 힌트는 요청하기 전에 화면으로 나가지 않도록 여기서도 한 번 더 비운다.
            self.grades = [{**grade, 'hint': '', 'page': page_of(grade, state)}
                           for grade in grades]
            self.pages.append(self.grades)
            if self.owner:
                self._save(task_id, save_grades, self.store, state, self.concept_prefix,
                           self.retry_days)
        if state['intent'] == 'HINT' and grades and grades[0]['hint'] and self._first('HINT'):
            hinted = grades[0]
            at = next((index for index, rows in enumerate(self.pages) if hinted['candidate_id'] in [
                row['candidate_id'] for row in rows]), None)
            if at is not None:
                self.grades = self.pages.pop(at)    # 힌트를 준 쪽을 화면에 보인다.
            self.grades = [{**grade, 'hint': hinted['hint']}
                           if grade['candidate_id'] == hinted['candidate_id'] else grade
                           for grade in self.grades]
            self.pages.append(self.grades)
            if self.owner and state['code'] != 'HINT_REPEATED':
                self._save(task_id, save_hint, self.store, state)
        if self.owner and state['intent'] == 'SOLVE' and state['check_state'] \
                and self._first(state['check_state']):
            self._save(task_id, self.store.save_result, task_id, **{key: state[key] for key in (
                'check_state', 'page', 'problem_number', 'problem_text', 'explanation', 'answer',
                'board_lines')})

    def _first(self, kind):
        """현재 작업에서 이 종류의 결과를 처음 받았으면 True를 반환하고 기억한다."""
        new = kind not in self.saved
        self.saved.add(kind)
        return new

    def current_session(self, student_id):
        """시험용 문제의 답을 저장할 때, 이 학생의 진행 중인 세션이 있으면 번호를 반환한다."""
        return self.session_id if self.owner == student_id else None

    def view(self, student_id):
        """학생 화면에 필요한 현재 상태를 반환한다. 다른 학생이 쓰는 중이면 사용 중이라고만 알린다."""
        state = self.state
        active, notice = self.manager.active, GATE_NOTICES.get(self.manual.gate(), '')
        busy = active or bool(notice)
        if not state or self.owner != student_id or state['task_id'] == self.left and not active:
            return {'task_id': None, 'phase': 'IDLE', 'desk_busy': busy, 'devices': self.devices.view(),
                    'mode': self.manager.mode, 'notice': notice, 'voice': self._voice(student_id),
                    'scenarios': self.manager.can_choose_scenario, 'message':
                    notice or '다른 학생이 학습대를 사용하고 있어요' if busy else '무엇을 도와드릴까요?'}
        checked = state['intent'] == 'SOLVE' and state['check_state'] == 'PASSED'
        task_id = state['task_id']
        return {
            'devices': self.devices.view(), 'task_id': task_id, 'phase': state['phase'], 'intent': state['intent'],
            'session_id': state['session_id'], 'request_text': state['request_text'],
            'session_started_at': _iso(self.session_times['started_at']),
            'session_ended_at': _iso(self.session_times['ended_at']),
            'message': student_message(state), 'desk_busy': busy, 'mode': self.manager.mode,
            'notice': notice, 'can_cancel': self.manager.can_cancel,
            'scenarios': self.manager.can_choose_scenario,
            'finished': state['phase'] in FINAL_PHASES, 'retreating': is_retreating(state),
            'filming': is_filming(state),
            'prompt': {key: state[key] for key in ('prompt_id', 'question', 'choices')}
            if state['prompt_id'] else None,
            'page': state['page'], 'grades': [{key: grade[key] for key in (
                'page', 'problem_number', 'problem_text', 'student_answer', 'grade_state', 'feedback',
                'hint')} for grade in self.grades],
            'problem_number': state['problem_number'], 'problem_text': state['problem_text'],
            'check_state': state['check_state'],
            'explanation': state['explanation'] if checked else '',
            'answer': state['answer'] if checked else '',
            'board_lines': state['board_lines'] if checked else [],
            'blocked': self.block and {
                'kind': self.block['kind'], 'item': ITEM_NAMES.get(self.block['item'], '물건'), 'photo': bool(self.block['photo'])},
            'items': item_statuses(state), 'has_book': 'math_book' in state['completed_ids'],
            'chat': self.chat.for_student(), 'voice': self._voice(student_id),
            'storage': self._storage(task_id)}

    def _voice(self, student_id):
        """음성 입력의 상태를 지금 학습대에 앉은 학생에게만 알려 준다."""
        return self.manager.voice if student_id == self.desk_student else None

    async def speak(self, student_id, text):
        """음성 노드가 듣고, 받아쓰고, 보내는 과정을 흉내 낸 뒤 작업 관리자에게 바로 요청한다."""
        request = f'voice-{uuid4().hex}', 'VOICE', text, student_id
        if not self.manager.can_choose_scenario:    # 실제 작업 관리자에게는 요청만 보낸다.
            return await self.manager.submit(*request)
        try:
            for state in ('LISTENING', 'TRANSCRIBING', 'SUBMITTING'):
                self.manager.voice = {'state': state, 'code': 'OK'}
                self.notify()
                await asyncio.sleep(self.manager.config['step_seconds'])
            return await self.manager.submit(*request)
        finally:
            self.manager.voice = None
            self.notify()

    def connect_screen(self, token, student_id):
        """화면이 실시간 연결될 때 호출한다. 상태가 차례로 들어올 대기열을 반환한다."""
        screen = asyncio.Queue()
        self.screens[screen] = (token, student_id)
        screen.put_nowait(self.view(student_id))
        return screen

    def disconnect_token(self, token):
        """학생을 바꾸거나 로그아웃할 때 이전 학생의 실시간 연결을 끊는다."""
        for screen, (owner_token, _) in list(self.screens.items()):
            if owner_token == token:
                screen.put_nowait(None)

    def notify(self):
        """연결된 모든 화면에 각 학생이 볼 수 있는 상태를 보낸다."""
        for screen, (_, student_id) in self.screens.items():
            screen.put_nowait(self.view(student_id))
        self.notify_operators()

    def notify_operators(self):
        """관리자 앱에만 새 상태를 보낸다. 수동 조작 중 위치처럼 자주 바뀌는 값에 쓴다."""
        for screen in self.operator_screens:
            screen.put_nowait(self.operator_view(self))

    def connect_operator(self):
        """관리자 앱이 연결될 때 호출한다. 상태가 차례로 들어올 대기열을 반환한다."""
        screen = asyncio.Queue()
        self.operator_screens.add(screen)
        screen.put_nowait(self.operator_view(self))
        return screen

    def _storage(self, task_id):
        """작업 기록이 저장됐는지 SAVED, SAVING, UNSAVED로 반환한다."""
        if task_id in self.rejected or (self.pending[task_id] and self.db_down):
            return 'UNSAVED'
        return 'SAVING' if self.pending[task_id] else 'SAVED'

    def _save(self, task_id, function, *args, **values):
        """DB 저장을 대기열 끝에 넣는다. 화면과 작업은 저장을 기다리지 않는다."""
        self.pending[task_id] += 1
        self.queue.put_nowait((task_id, partial(function, *args, **values)))

    async def _save_loop(self):
        """대기열을 순서대로 저장하고, DB가 꺼져 있으면 켜질 때까지 다시 시도한다."""
        while True:
            task_id, work = await self.queue.get()
            while True:
                try:
                    await asyncio.to_thread(work)
                    self.db_down = False
                    break
                except Exception as error:
                    if not _can_retry(error):
                        logging.exception('기록을 저장할 수 없습니다: %s', task_id)
                        self.rejected.add(task_id)
                        break
                    if not self.db_down:
                        logging.warning('DB에 연결할 수 없어 저장을 다시 시도합니다')
                        self.db_down = True
                        self.notify()
                    await asyncio.sleep(self.retry_seconds)
            self.pending[task_id] -= 1
            if not self.pending[task_id]:
                del self.pending[task_id]
                self.notify()
