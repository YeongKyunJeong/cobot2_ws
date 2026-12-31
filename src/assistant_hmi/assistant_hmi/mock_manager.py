"""로봇·AI 없이 작업 관리자의 응답과 상태 변화를 흉내 낸다.

입력은 요청·선택·취소, 출력은 팀 문서 v0.9의 TaskState와 같은 이름의 dict다.
실제 로봇, ROS, DB에는 접근하지 않는다. 팀의 작업 관리자와 연결하는 코드는 ros_manager.py다.
"""
import asyncio
import logging
import re
from datetime import datetime, timezone
from uuid import uuid4

from .messages import ITEM_INTENTS
from .records import FINAL_PHASES
from .recovery import HOMING, OPENING, RECOVERED, conditions

SCENARIOS = ('NORMAL', 'ASK', 'PAGE_UNREADABLE', 'CHECK_FAILED', 'ROBOT_STOP',
             'RECOVER_FAIL', 'PATH_BLOCKED', 'GRASP_BLOCKED')

# TaskState의 항목. stamp는 발행할 때 넣는다.
STATE_FIELDS = {
    'session_id': '', 'task_id': '', 'step_id': '', 'intent': '', 'request_text': '',
    'phase': '', 'stage': '', 'current_object_id': '', 'completed_ids': [], 'unresolved_ids': [],
    'observation_id': '', 'prompt_id': '', 'question': '', 'choices': [], 'page': '',
    'problem_number': '', 'problem_text': '', 'explanation': '', 'answer': '', 'check_state': '',
    'board_lines': [], 'grades': [], 'code': 'OK', 'detail': ''}
# 요청의 뜻을 구분하는 단어. 위에서부터 먼저 맞는 것을 쓴다.
KEYWORDS = (('GRADE', ('다 풀었', '채점')), ('HINT', ('힌트',)), ('CLEANUP', ('정리', '끝났')),
            ('PREPARE', ('준비',)), ('SOLVE', ('풀이', '풀어', '번')))
RETURNABLE = ('pen', 'eraser')    # 가져온 기록이 없어도 찾아서 정리할 수 있는 물건
ITEM_WORDS = {'math_book': '책', 'pen': '펜', 'eraser': '지우개'}    # 요청에서 물건을 찾는 단어


def read_intent(text):
    """요청 문장에서 의도와 문항 번호를 찾아 반환한다. 없으면 빈 문자열이다.

    물건 이름이 있으면 가져오기(FETCH)나 그 물건만 정리하기(RETURN)로 본다.
    """
    intent = next((name for name, words in KEYWORDS if any(word in text for word in words)), '')
    if read_items(text):
        intent = {'': 'FETCH', 'CLEANUP': 'RETURN'}.get(intent, intent)
    number = re.search(r'(\d+)\s*번', text)
    return intent, number.group(1) if number else ''


def read_items(text):
    """요청 문장에 나온 물건의 번호를 말한 순서대로 반환한다."""
    return sorted((item for item, word in ITEM_WORDS.items() if word in text),
                  key=lambda item: text.index(ITEM_WORDS[item]))


def _reply(accepted, code='OK', **values):
    """요청을 받았는지와 사유를 담은 서비스 응답 dict를 반환한다."""
    return {'accepted': accepted, 'code': code, **values}


class MockTaskManager:
    """작업을 한 번에 하나씩 진행하고 상태가 바뀔 때마다 publish를 호출한다."""

    mode = 'MOCK'
    can_choose_scenario = True
    connected = recovery_ready = True    # 실제 연결에서는 작업 관리자와 복구 서비스가 켜져 있는지를 뜻한다.

    def __init__(self, config, publish, robot):
        """예시 값, 상태를 받을 함수, 가짜 로봇을 보관한다."""
        self.robot = robot
        self.gate = lambda: ''    # 새 작업을 막을 이유의 코드를 돌려주는 함수. 수동 조작이 연결한다.
        self.config = config
        self.publish = publish
        self.scenario = 'NORMAL'
        self.state = None
        self.requests = {}
        self.student_id = None
        self.session_id = None
        self.runner = None
        self.choice = None
        self.voice = None         # 음성 입력 흉내의 {state, code}. 쓰지 않으면 None이다.
        self.wanted = []          # 이번 작업에서 옮길 물건
        self.cause = {}           # 처음 멈춘 원인. 복구가 실패했다가 끝나도 남긴다.
        self.recovering = False   # 관리자가 요청한 복구를 하는 중인지
        self._forget_page()

    def _forget_page(self):
        """새 세션을 시작할 때 이전 학생의 채점 결과와 힌트를 지운다."""
        self.graded = {}          # 최근 채점 결과. {문항 번호: 힌트가 담긴 GradeResult}
        self.observation_id = ''  # 최근 채점에 쓴 촬영 번호
        self.grade_count = 0
        self.hinted = set()
        self.brought = []         # 이 세션에서 책상으로 가져온 물건

    @property
    def active(self):
        """끝나지 않은 작업이 있는지 반환한다. 보류(BLOCKED)도 진행 중으로 본다."""
        return self.state is not None and self.state['phase'] not in FINAL_PHASES

    @property
    def can_cancel(self):
        """지금 취소를 요청할 수 있는지 반환한다. 보류는 취소가 아니라 관리자의 복구로만 풀린다."""
        return self.active and self.state['phase'] not in ('CANCELING', 'BLOCKED')

    @property
    def robot_at(self):
        """로봇 상태를 마지막으로 받은 시각. 가짜 로봇은 언제나 지금이다."""
        return datetime.now(timezone.utc)

    @property
    def equipment(self):
        """현재 단계에 어울리는 가짜 로봇·AI 상태를 RobotState, AiState의 이름으로 반환한다."""
        state = self.state or {**STATE_FIELDS, 'phase': 'IDLE'}
        phase, writing = state['phase'], state['stage'] == 'WRITING'
        robot = self.robot.snapshot()
        if self.active and self.robot.simulated:
            if phase == 'CANCELING' and not self.robot.inhibited:
                robot['state'] = 'STOPPED'
        elif self.active and phase != 'BLOCKED':    # 보류 중에는 로봇이 알리는 값을 그대로 보인다.
            moving = phase == 'EXECUTING'
            held = ('board_marker' if writing else state['current_object_id']) if moving else ''
            name = ('WRITING' if writing else 'MOVING') if moving else \
                'STOPPED' if phase == 'CANCELING' else 'READY'
            robot.update(state=name, held_object_id=held, can_execute=name == 'READY',
                         gripper_state='HOLDING' if held else 'OPEN')
        reading = 'DETECTING' if state['intent'] in ITEM_INTENTS else 'READING'
        return {
            'robot': robot,
            'ai': {
                'state': 'SPEAKING' if state['stage'] == 'SPEAKING' else {
                    'INTERPRETING': 'INTERPRETING', 'OBSERVING': reading,
                    'GRADING': 'GRADING', 'SOLVING': 'SOLVING', 'VERIFYING': 'CHECKING'}.get(phase, 'READY'),
                'camera_ready': True, 'detector_ready': True, 'solver_ready': True}}

    async def submit(self, request_id, source, text, student_id):
        """요청을 접수하고 작업 번호를 반환한다. 같은 요청은 새 작업을 만들지 않는다."""
        content = (source, text, student_id)
        if request_id in self.requests:
            old_content, reply = self.requests[request_id]
            return {**reply, 'repeated': True} if old_content == content \
                else _reply(False, 'ID_CONFLICT')
        if self.active:
            return _reply(False, 'BUSY')
        if reason := self.gate():
            return _reply(False, reason)
        if self.session_id is None or self.student_id != student_id:
            self.student_id, self.session_id = student_id, f's-{uuid4().hex}'
            self._forget_page()
        task_id = f't-{uuid4().hex}'
        self.state = {**STATE_FIELDS, 'task_id': task_id, 'request_text': text,
                      'session_id': self.session_id, 'phase': 'INTERPRETING'}
        self.wanted = []
        reply = _reply(True, task_id=task_id, session_id=self.session_id)
        self.requests[request_id] = (content, reply)
        self.runner = asyncio.create_task(self._run(
            text, 'ROBOT_STOP' if self.scenario == 'RECOVER_FAIL' else self.scenario))
        return {**reply, 'repeated': False}

    async def answer(self, task_id, prompt_id, choice_id):
        """현재 질문의 선택지일 때만 답을 받고 멈춰 있던 작업을 이어 간다."""
        if (not self.active or task_id != self.state['task_id'] or not prompt_id
                or prompt_id != self.state['prompt_id'] or self.choice.done()):
            return _reply(False, 'STALE_PROMPT')
        if choice_id not in [choice['choice_id'] for choice in self.state['choices']]:
            return _reply(False, 'INVALID_CHOICE')
        self.choice.set_result(choice_id)
        return _reply(True)

    async def cancel(self, task_id):
        """취소를 접수한다. 완료 여부는 이후 CANCELED 상태로 알린다."""
        if not self.active or task_id != self.state['task_id']:
            return _reply(False, 'NOT_ACTIVE')
        if self.state['phase'] == 'BLOCKED':
            return _reply(False, 'NEEDS_CHECK')
        if self.state['phase'] != 'CANCELING':
            self.runner.cancel()
            self._publish('CANCELING')
            self.runner = asyncio.create_task(self._finish_cancel())
        return _reply(True)

    async def recover(self, task_id):
        """보류한 작업의 복구를 접수한다. 끝났는지는 이후 상태로 알리며, 실패해도 다시 하지 않는다."""
        if not self.active or task_id != self.state['task_id'] or self.state['phase'] != 'BLOCKED':
            return _reply(False, 'NOT_BLOCKED')
        if self.recovering:
            return _reply(False, 'RECOVERING')
        if failed := [row for row in conditions(self) if not row['ok']]:
            return _reply(False, 'NOT_READY', detail=f"{failed[0]['name']}: {failed[0]['value']}")
        self.recovering = True
        self.runner = asyncio.create_task(self._recover(self.scenario == 'RECOVER_FAIL'))
        return _reply(True)

    async def _recover(self, fail):
        """그리퍼가 열린 것을 확인한 뒤에만 홈으로 보내고, 작업은 실패로 끝낸다. 세션은 이어진다."""
        cause = self.cause
        try:
            self._publish('BLOCKED', stage=OPENING, **cause)
            if not fail:
                self.robot.grip(True)
            await self.robot.perform({'name': 'OPEN'}, self.config['step_seconds'])
            if self.robot.gripper_state != 'OPEN':
                return self._fail_recovery('그리퍼가 열린 것을 확인하지 못해 홈으로 가지 않음')
            self._publish('BLOCKED', stage=HOMING, **cause)
            await self.robot.perform({'name': 'HOME'}, self.config['step_seconds'])
        except Exception:
            logging.exception('가짜 복구 중 오류')
            return self._fail_recovery('복구 동작 오류')
        self.recovering = False
        self._publish('FAILED', stage=RECOVERED, **cause)

    def _fail_recovery(self, reason):
        """복구를 끝내지 못한 이유를 알리고 보류를 유지한다."""
        self.recovering = False
        self._publish('BLOCKED', code='RECOVERY_FAILED', detail=f'복구 중단: {reason}',
                      current_object_id=self.state['current_object_id'])

    def halt(self):
        """관리자의 긴급 정지로 진행 중인 작업을 보류한다. 멈출 작업이 없으면 False를 반환한다."""
        if self.recovering:
            self.runner.cancel()
            self.robot.lock()
            self._fail_recovery('홈 복귀 중 관리자 긴급 정지' if self.state['stage'] == HOMING
                                else '그리퍼를 여는 중 관리자 긴급 정지')
            return True
        if not self.active or self.state['phase'] in ('BLOCKED', 'CANCELING'):
            return False
        self.runner.cancel()
        self._stop_robot(self.state['current_object_id'], 'OPERATOR_STOP', '관리자 긴급 정지')
        return True

    async def close(self):
        """백엔드가 종료될 때 진행 중인 가짜 작업을 멈춘다."""
        if self.runner:
            self.runner.cancel()
            await asyncio.gather(self.runner, return_exceptions=True)

    def _publish(self, phase, **changes):
        """상태를 바꾸고 발행한다. 질문이 끝난 상태에서는 질문 내용을 지운다."""
        cleared = {'prompt_id': '', 'question': '', 'choices': [], 'stage': '',
                   'current_object_id': '', 'code': 'OK', 'detail': ''}
        self.state = {**self.state, **cleared, **changes, 'phase': phase,
                      'stamp': datetime.now(timezone.utc)}
        if phase in (*FINAL_PHASES, 'BLOCKED'):
            self.state['unresolved_ids'] = [item for item in self.wanted
                                            if item not in self.state['completed_ids']]
        self.publish(self.state)

    async def _step(self, phase, action=None, **changes):
        """새 단계를 발행하고 가짜 로봇의 동작이 끝날 때까지 설정한 시간 이상 기다린다."""
        self._publish(phase, step_id=f'step-{uuid4().hex}', **changes)
        await self.robot.perform(action, self.config['step_seconds'])

    async def _finish_cancel(self):
        """로봇이 멈춘 것을 확인하는 시간을 흉내 낸 뒤 취소 완료를 알린다."""
        await asyncio.sleep(self.config['step_seconds'])
        self._publish('CANCELED')

    async def _run(self, text, scenario):
        """요청 문장의 뜻을 단순한 단어로 구분하고 해당 작업을 끝까지 진행한다."""
        try:
            await self._step('INTERPRETING')
            intent, number = read_intent(text)
            if intent in ITEM_INTENTS:
                await self._move_items(intent, read_items(text), scenario)
            elif intent == 'GRADE':
                await self._grade(scenario)
            elif intent == 'HINT':
                await self._hint(number, scenario)
            elif intent == 'SOLVE':
                await self._solve(number, scenario)
            else:
                self._publish('FAILED', code='UNKNOWN_INTENT', detail='요청의 뜻을 알 수 없음')
        except Exception:
            logging.exception('가짜 작업 진행 중 오류')
            self._publish('FAILED', code='INTERNAL_ERROR', detail='가짜 작업 관리자 오류')

    async def _move_items(self, intent, named, scenario):
        """요청한 물건을 하나씩 옮기는 상태를 발행한다. 정리는 책상에 있는 물건만 한다.

        named는 요청에서 말한 물건이며 FETCH와 RETURN에서만 쓴다.
        """
        stop, bring = scenario == 'ROBOT_STOP', intent in ('PREPARE', 'FETCH')
        self.state['intent'] = intent
        items = {'PREPARE': self.config['items'], 'CLEANUP': self.brought}.get(intent, named)
        if not bring and (not items or any(item not in (*self.brought, *RETURNABLE) for item in items)):
            return self._publish('FAILED', code='NO_RECORD', detail='이 세션에서 가져온 물건이 아님')
        self.wanted = list(items)
        for item in self.wanted:
            move = {'item': item, 'to': 'DESK' if bring else 'STORAGE'}
            await self._step('OBSERVING', {'name': 'LOOK', **move}, stage='LOCATE',
                             current_object_id=item)
            if not bring and item not in self.brought:    # 책상에 없다. 실제 로봇도 지우개만 제자리인 것을 알아본다.
                code, detail = (('PLAN_FAILED', '지우개가 이미 제자리에 있음') if item == 'eraser' else
                                ('NOT_FOUND', '물건을 찾거나 재지 못했습니다.'))
                return self._publish('FAILED', code=code, stage='OBSERVING', current_object_id=item, detail=detail)
            if scenario == 'PATH_BLOCKED':
                return self._publish('FAILED', code='PLAN_FAILED', stage='OBSERVING', current_object_id=item,
                                     detail='가야 할 자리가 새 물건(520, -100)에 막힘. 치워 주세요')
            if scenario == 'GRASP_BLOCKED':
                return self._publish('FAILED', code='PLAN_FAILED', stage='OBSERVING', current_object_id=item,
                                     detail='손가락이 내려올 자리에 높이 62 mm인 물건이 있음. 물건을 옆이 빈 곳으로 옮겨 주세요')
            if not (bring and item in self.brought):    # 이미 책상에 있으면 확인만 한다.
                await self._step('EXECUTING', {'name': 'MOVE', **move, 'half': stop},
                                 stage='TRANSFER', current_object_id=item)
                if stop:
                    return self._stop_robot(item)
            await self._step('VERIFYING', {'name': 'HOME', **move}, stage='VERIFY',
                             current_object_id=item)
            self.state['completed_ids'] = [*self.state['completed_ids'], item]
            self.brought = [one for one in self.brought if one != item] + [item] * bring
        self._publish('SUCCEEDED')
        if intent == 'CLEANUP':
            self.session_id = None
            self._forget_page()

    async def _photograph(self, intent, scenario):
        """촬영 자세로 이동해 페이지를 읽는 상태를 발행한다. 계속할 수 있으면 True다."""
        await self._step('EXECUTING', {'name': 'VIEW'}, intent=intent, stage='VIEW')
        if scenario == 'ROBOT_STOP' and intent == 'GRADE':
            self._stop_robot()
            return False
        observation = f'o-{uuid4().hex}'
        await self._step('OBSERVING', {'name': 'SHOOT'}, observation_id=observation)
        if scenario == 'PAGE_UNREADABLE':
            await self._step('OBSERVING', {'name': 'VIEW'}, stage='RETRYING')
            await self.robot.perform({'name': 'SHOOT'}, 0)
            await self._retreat()
            self._publish('FAILED', code='PAGE_UNREADABLE', detail='두 번 촬영했지만 읽지 못함')
            return False
        self.state['page'] = self.config['page']
        return True

    async def _retreat(self):
        """촬영을 마친 로봇이 물러나 멈출 때까지의 상태를 발행한다."""
        await self._step('EXECUTING', {'name': 'HOME'}, stage='RETREATING')

    async def _grade(self, scenario):
        """페이지를 촬영해 채점 결과를 발행한다. 만들어 둔 힌트는 비워서 보낸다."""
        if not await self._photograph('GRADE', scenario):
            return
        await self._step('GRADING')
        self.graded = {}
        for number, problem in self.config['problems'].items():
            tries = problem['tries']
            found = tries[min(self.grade_count, len(tries) - 1)]
            self.graded[number] = {
                'candidate_id': f'q{number}', 'problem_number': number,
                'problem_text': problem['text'], 'student_answer': found.get('answer', ''),
                'student_work': found.get('work', []), 'grade_state': found['state'],
                'feedback': found['feedback'], 'hint': found.get('hint', ''),
                'concept_ids': problem['concept_ids'],
                'cause_concept_ids': found.get('cause_concept_ids', [])}
        self.grade_count += 1
        self.observation_id = self.state['observation_id']
        await self._step('GRADING', stage='SPEAKING',
                         grades=[{**grade, 'hint': ''} for grade in self.graded.values()])
        await self._retreat()     # 물러나 멈춘 뒤에만 채점을 끝내고 다시 풀게 한다.
        self._publish('SUCCEEDED')

    async def _hint(self, number, scenario):
        """보관한 힌트를 문항마다 한 번 알려 준다. 채점 전이면 먼저 채점할지 묻는다."""
        self.state['intent'] = 'HINT'
        if not self.graded:
            answer = await self._ask('먼저 채점할까요?', {'confirm': '채점할게요', 'cancel': '아니요'})
            return await self._grade(scenario) if answer == 'confirm' else self._publish('CANCELED')
        ready = {key: f'{key}번' for key, grade in self.graded.items() if grade['hint']}
        if ready and number not in self.graded:
            number = await self._ask('몇 번 힌트를 드릴까요?', ready)
        if number not in ready:
            return self._publish('FAILED', code='NO_HINT', detail='힌트가 없는 문항',
                                 problem_number=number)
        repeated = number in self.hinted
        self.hinted.add(number)
        grade = self.graded[number]
        await self._step('GRADING', stage='SPEAKING', page=self.config['page'],
                         observation_id=self.observation_id, problem_number=number,
                         problem_text=grade['problem_text'], grades=[grade],
                         code='HINT_REPEATED' if repeated else 'OK')
        self._publish('SUCCEEDED', code=self.state['code'])

    async def _solve(self, number, scenario):
        """번호와 식을 학생에게 확인받은 뒤 풀이·검산·판서까지의 상태를 발행한다."""
        self.state['intent'] = 'SOLVE'
        problems = self.config['problems']
        if number in self.graded:
            self.state.update(page=self.config['page'], observation_id=self.observation_id)
        elif await self._photograph('SOLVE', scenario):
            await self._retreat()
        else:
            return
        unsure = scenario == 'ASK'
        while True:
            if unsure or number not in problems:
                question = f'{number}번을 찾지 못했어요. 몇 번 문제를 풀어 드릴까요?' \
                    if number and number not in problems else '몇 번 문제를 풀어 드릴까요?'
                number = await self._ask(question, {key: f'{key}번' for key in problems},
                                         problem_number='', problem_text='')
            problem = problems[number]
            answer = await self._ask(f"{number}번, {problem['text']}, 맞나요?",
                                     {'confirm': '맞아요', 'retry': '아니에요'},
                                     problem_number=number, problem_text=problem['text'])
            if answer == 'confirm':
                break
            unsure = True
        await self._step('SOLVING')
        if scenario == 'CHECK_FAILED':
            return self._publish('FAILED', check_state='FAILED', code='CHECK_FAILED',
                                 detail='검산 결과가 원식과 맞지 않음')
        stop = scenario == 'ROBOT_STOP'
        write = {'name': 'WRITE', 'lines': problem['board_lines'], 'half': stop}
        await self._step('EXECUTING', write, stage='WRITING', check_state='PASSED',
                         **{key: problem[key] for key in ('explanation', 'answer', 'board_lines')})
        if stop:
            return self._stop_robot()
        await self._step('VERIFYING', {'name': 'CHECK_BOARD'})
        self._publish('SUCCEEDED')

    async def _ask(self, question, choices, **changes):
        """{선택 번호: 문구}로 질문하고 학생이 고를 때까지 기다린 뒤 고른 번호를 반환한다."""
        self.choice = asyncio.get_running_loop().create_future()
        self._publish('WAITING_USER', prompt_id=f'p-{uuid4().hex}', question=question,
                      choices=[{'choice_id': key, 'label': label}
                               for key, label in choices.items()], **changes)
        return await self.choice

    def _stop_robot(self, item='', code='SAFETY_STOP', detail='모의 보호 정지'):
        """로봇을 잠그고 관리자 확인이 필요한 상태를 발행한다. 자동으로 재개하지 않는다."""
        self.robot.lock('PROTECTIVE_STOP' if code == 'SAFETY_STOP' else 'NORMAL',
                        unsure_grip=self.state['phase'] == 'EXECUTING')
        self.cause = {'code': code, 'detail': detail, 'current_object_id': item}
        self._publish('BLOCKED', **self.cause)
