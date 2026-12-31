"""작업 하나의 접수부터 종료까지 상태 전환 규칙을 정한다.

입력은 요청·답변·취소와 하위 단계 결과이고, 출력은 접수 결과와 TaskState다.
메시지 형식만 쓰고 ROS 통신, 타이머, 장비는 사용하지 않는다. 한 스레드에서만 호출한다.
"""
import uuid

from assistant_interfaces.msg import Choice, TaskState

from .question import confirm_question, problem_labels

FINISHED = ('SUCCEEDED', 'PREVIEWED', 'CANCELED', 'FAILED')
# 하위 단계별 (phase, stage)
STEPS = {'interpret': ('INTERPRETING', 'INTERPRET'), 'observe': ('OBSERVING', 'READ_PAGE'),
         'solve': ('SOLVING', 'SOLVE'), 'write': ('EXECUTING', 'WRITE')}
ITEM_STEPS = ('look', 'move')  # 물품 관측과 로봇 동작. (phase, stage)는 item_flow가 정한다
RECOVER_OPEN, RECOVERED = 'RECOVER_OPEN', 'RECOVERED'  # 복구를 시작한 stage와 마친 stage. HMI와 같은 이름이다
KEEP_FAILURE = (*ITEM_STEPS, 'write')  # 취소하는 중이어도 실패를 취소로 덮지 않을 단계


def new_id():
    """재시작해도 겹치지 않는 새 식별자를 반환한다."""
    return str(uuid.uuid4())


class TaskLogic:
    """작업 관리자의 판단을 맡는 객체. 현재 상태는 state에 있고 바뀔 때마다 on_change를 부른다."""

    def __init__(self, worker, on_change, items=None, grading=None, writes=False):
        """worker는 하위 단계 실행기, on_change는 상태 발행 함수다. IDLE 상태로 시작한다.

        items는 물품 준비·정리를 맡는 ItemFlow, grading은 채점과 힌트를 맡는 GradeFlow다.
        없으면 해당 의도를 NOT_IMPLEMENTED로 끝낸다. writes는 판서가 실제 로봇에 연결됐는지다.
        """
        self.items, self.grading, self.writes = items, grading, writes
        for flow in (items, grading):
            if flow:
                flow.logic = self
        self.worker, self.on_change = worker, on_change
        self.state = TaskState(phase='IDLE', code='OK', detail=worker.describe(''))
        self.session_id = ''
        self.requests = {}  # 접수한 요청. request_id: (source, text, task_id)
        self.running = self.kind = None  # 진행 중인 하위 단계의 step_id와 종류
        self.subject, self.class_ids = '', []  # 해석 결과의 과목과 가져올 종류 ID
        self.page = ''  # 해석 결과의 교재 쪽수. 학생이 말하지 않았으면 비어 있다
        self.on_answer = None  # 현재 질문의 답을 받을 함수
        self.cause = 'OK', ''  # 보류한 원인 (코드, 설명). 복구가 실패했다가 끝나도 남긴다
        self.selected = None  # 확인 중인 (관측 ID, ProblemCandidate 원본)
        self.intents = {'PREPARE': self.start_items, 'FETCH': self.start_items, 'RETURN': self.start_items,
                        'CLEANUP': self.start_items, 'GRADE': self.start_grade,
                        'HINT': self.start_hint, 'SOLVE': self.start_solve}

    # 서비스 요청 ------------------------------------------------------------

    def submit(self, request_id, source, text):
        """task/submit에서 호출한다. (접수 여부, 작업 ID, 코드, 설명)을 반환한다.

        접수한 요청의 재전송은 처음 결과를 돌려준다. 거절한 요청은 기록하지 않아 같은 ID로 다시 낼 수 있다.
        """
        if not request_id.strip() or not text.strip():
            return False, '', 'INVALID_REQUEST', 'request_id와 요청문이 필요합니다.'
        if request_id in self.requests:
            *content, task_id = self.requests[request_id]
            if content != [source, text]:
                return False, '', 'ID_CONFLICT', '같은 request_id로 다른 요청을 보냈습니다.'
            return True, task_id, 'OK', ''
        if self.state.phase not in ('IDLE', *FINISHED):
            return False, '', 'BUSY', '진행 중인 작업이 있습니다.'
        self.session_id = self.session_id or new_id()
        task_id = new_id()
        self.requests[request_id] = source, text, task_id
        self.subject, self.class_ids, self.page = '', [], ''
        self.state = TaskState(session_id=self.session_id, task_id=task_id,
                               request_text=text.strip(), code='OK')
        self.run('interpret', self.after_interpret)
        return True, task_id, 'OK', ''

    def answer(self, task_id, prompt_id, choice_id):
        """task/answer에서 호출한다. (접수 여부, 코드, 설명)을 반환한다. 질문마다 한 번만 받는다."""
        state = self.state
        current = state.task_id, state.prompt_id
        if (state.phase != 'WAITING_USER' or not prompt_id
                or (task_id, prompt_id) != current):
            return False, 'STALE_PROMPT', '이미 끝났거나 현재 질문이 아닙니다.'
        if choice_id not in [item.choice_id for item in state.choices]:
            return False, 'INVALID_CHOICE', '현재 질문의 선택지가 아닙니다.'
        on_answer = self.on_answer
        self.close_question()
        on_answer(choice_id)
        return True, 'OK', ''

    def cancel(self, task_id):
        """task/cancel에서 호출한다. (접수 여부, 코드, 설명)을 반환한다.

        진행 중인 단계가 있으면 멈춤을 확인한 뒤에 CANCELED가 된다.
        """
        if task_id not in [item[-1] for item in self.requests.values()]:
            return False, 'NOT_FOUND', '해당 작업이 없습니다.'
        if task_id != self.state.task_id or self.state.phase in FINISHED:
            return False, 'ALREADY_FINISHED', '이미 끝난 작업입니다.'
        if self.state.phase == 'BLOCKED':
            return False, 'BUSY', '현장 확인이 필요한 작업이라 취소로 해제할 수 없습니다.'
        if self.state.phase != 'CANCELING':
            self.close_question()
            self.selected = None
            self.change(phase='CANCELING')
            if self.running:
                self.worker.cancel(self.running)
            else:
                self.finish_cancel()
        return True, 'OK', ''

    def recover(self, task_id):
        """task/recover에서 호출한다. (접수 여부, 코드, 설명)을 반환한다.

        보류한 작업이면 로봇에 그리퍼 열기와 홈 복귀를 한 번 요청한다. 결과는 상태로 알린다.
        """
        if not task_id or task_id != self.state.task_id or self.state.phase != 'BLOCKED':
            return False, 'NOT_BLOCKED', '보류 중인 작업이 아닙니다.'
        if self.running:
            return False, 'RECOVERING', '이미 복구하고 있습니다.'
        if not self.items:
            return False, 'NOT_IMPLEMENTED', '이 실행 구성에는 로봇이 연결되지 않았습니다.'
        if reason := self.items.robot.not_recoverable():
            return False, 'NOT_READY', reason
        self.run('recover', self.after_recover, {'operation': 'RECOVER'},
                 ('BLOCKED', RECOVER_OPEN))
        return True, 'OK', ''

    def after_recover(self, outcome):
        """복구가 끝나면 호출한다. 홈 도착까지 확인했으면 작업을 FAILED로 끝내고, 아니면 보류를 유지한다."""
        if outcome.status == 'SUCCEEDED' and outcome.stopped:
            code, detail = self.cause
            self.change(phase='FAILED', stage=RECOVERED, code=code, detail=detail)
        else:
            self.change(stage='', code='RECOVERY_FAILED',
                        detail=f'복구 중단: {outcome.detail or outcome.code}')

    # 하위 단계 --------------------------------------------------------------

    def run(self, kind, after, request=None, shown=None):
        """하위 단계를 새 step_id로 시작한다. 성공하면 결과를 after(outcome)로 넘긴다.

        request는 실행기에 전달할 문항 원본이나 목표 필드, shown은 표시할 (phase, stage)다.
        """
        phase, stage = shown or STEPS[kind]
        self.running, self.kind, self.after = new_id(), kind, after
        self.change(phase=phase, stage=stage, step_id=self.running,
                    detail=self.worker.describe(kind))
        self.worker.start(self.running, kind, self.state, self.finish, request)

    def progress(self, step_id, detail, stage=''):
        """실행기가 진행 상황을 알릴 때 호출한다. 현재 단계의 설명과, 있으면 stage를 바꾼다."""
        stage = stage or self.state.stage
        if step_id == self.running and (detail, stage) != (self.state.detail, self.state.stage):
            self.change(detail=detail, stage=stage)

    def finish(self, step_id, outcome):
        """실행기가 단계를 끝냈을 때 호출한다. 지난 단계의 결과는 무시한다."""
        if step_id != self.running:
            return
        self.running = None
        if self.kind == 'recover':
            return self.after_recover(outcome)
        if self.kind == 'move':
            self.items.ended(outcome)
        passed = self.kind == 'move' and self.items.passes(outcome)  # 실패로 끝내지 않고 이어 갈 결과
        failed = self.kind in KEEP_FAILURE and outcome.status == 'ABORTED' and not passed
        if not outcome.stopped:
            self.block(outcome.code, outcome.detail or '정지 여부를 확인하지 못했습니다.')
        elif self.state.phase == 'CANCELING' and not failed:
            self.finish_cancel()
        elif outcome.status != 'SUCCEEDED' and not passed:
            self.fail(outcome.code, outcome.detail)
        else:
            self.after(outcome)

    def after_interpret(self, outcome):
        """해석 결과를 받아 의도별 처리로 넘긴다. 의도가 모호하면 선택지로 묻는다."""
        if outcome.code != 'OK':
            return self.fail(outcome.code, outcome.detail)
        intent = outcome.data['intent']
        choices = [item for item in outcome.data.get('choices', [])
                   if item.choice_id in self.intents]
        self.state.problem_number = outcome.data.get('problem_number', '')
        self.subject, self.page = outcome.data.get('subject', ''), outcome.data.get('page', '').strip()
        if intent in ('FETCH', 'RETURN'):
            self.class_ids = list(outcome.data.get('class_ids', []))
        if intent in self.intents:
            self.start_intent(intent)
        elif choices:
            self.ask('SELECT_INTENT', '어떤 도움이 필요하세요?', choices, self.start_intent)
        else:
            self.fail('NOT_FOUND', '요청을 이해하지 못했습니다. 다시 요청해 주세요.')

    def start_intent(self, intent):
        """의도가 정해지면 호출한다. 해당 처리를 시작하고, 모르는 의도는 실패로 끝낸다."""
        self.state.intent = intent
        self.intents.get(intent, self.not_implemented)()

    def not_implemented(self):
        """아직 연결하지 않은 의도의 작업을 성공으로 기록하지 않고 끝낸다."""
        self.fail('NOT_IMPLEMENTED', f'{self.state.intent} 기능은 아직 연결되지 않았습니다.')

    def start_items(self):
        """준비·가져오기·정리 진입점. 물품 순서를 맡은 ItemFlow로 넘긴다."""
        if self.items:
            self.items.begin(self.state.intent, self.subject, self.class_ids)
        else:
            self.not_implemented()

    def start_grade(self):
        """채점 진입점. 안내, 촬영, 채점의 순서를 맡은 GradeFlow로 넘긴다."""
        if self.grading:
            self.grading.begin()
        else:
            self.not_implemented()

    def start_hint(self):
        """힌트 진입점. 채점할 때 받아 둔 힌트를 맡은 HintFlow로 넘긴다."""
        if self.grading:
            self.grading.hints.begin()
        else:
            self.not_implemented()

    # 풀이 ------------------------------------------------------------------

    def start_solve(self):
        """풀이 진입점이자 재관측 지점. 채점을 하는 구성이면 채점한 문제를 쓰고, 아니면 페이지를 새로 읽는다."""
        if self.grading:
            return self.grading.solves.begin()
        self.selected = None
        self.state.observation_id = self.state.page = self.state.problem_text = ''
        self.run('observe', self.after_observe)

    def after_observe(self, outcome):
        """판독 결과를 받아 문항이 하나면 확인을, 아니면 문항 선택을 요청한다."""
        if outcome.code != 'OK':
            return self.fail(outcome.code, outcome.detail)
        self.state.observation_id = outcome.data['observation_id']
        self.state.page = outcome.data['page']
        problems = [item for item in outcome.data['problems'] if item.read_state != 'UNREADABLE']
        matched = [item for item in problems if item.problem_number == self.state.problem_number]
        candidates = matched or problems
        if not candidates:
            return self.fail('NOT_FOUND', '읽을 수 있는 문항을 찾지 못했습니다.')
        if len(matched) == 1 or (len(problems) == 1 and not self.state.problem_number):
            return self.confirm(candidates[0])
        by_id = {item.candidate_id: item for item in candidates}
        self.ask('SELECT_PROBLEM', '몇 번 문제를 풀어 드릴까요?',
                 [Choice(choice_id=key, label=label)
                  for key, label in zip(by_id, problem_labels(candidates))],
                 lambda choice: self.confirm(by_id[choice]))

    def confirm(self, problem):
        """문항이 정해지면 호출한다. 번호와 식을 보여 주고 풀이 전 동의를 묻는다."""
        self.selected = self.state.observation_id, problem
        self.state.problem_number, self.state.problem_text = problem.problem_number, problem.text
        self.ask('CONFIRM_PROBLEM', confirm_question(problem.problem_number, problem.text),
                 [Choice(choice_id='confirm', label='맞아요'),
                  Choice(choice_id='retry', label='아니에요')],
                 lambda choice: self.solve() if choice == 'confirm' else self.start_solve())

    def solve(self):
        """학생이 동의하면 호출한다. 현재 관측에서 고른 문항 원본으로 풀이를 한 번 요청한다."""
        observation_id, problem = self.selected
        if observation_id != self.state.observation_id:
            return self.fail('STALE_OBSERVATION', '확인한 문항이 현재 관측과 다릅니다.')
        self.run('solve', self.after_solve, problem)

    def after_solve(self, outcome):
        """풀이 결과를 받는다. 검산을 통과한 풀이만 공개하고 판서로 넘어간다."""
        data = outcome.data
        self.state.check_state = data.get('check_state', 'UNKNOWN')
        if outcome.code != 'OK' or self.state.check_state != 'PASSED':
            return self.fail('CHECK_FAILED' if outcome.code == 'OK' else outcome.code,
                             outcome.detail or '풀이 검산을 통과하지 못했습니다.')
        self.state.explanation, self.state.answer = data['explanation'], data['answer']
        self.state.board_lines = data['board_lines']
        if self.state.board_lines:
            return self.run('write', self.after_write, {
                'operation': 'WRITE', 'board_lines': list(self.state.board_lines)})
        if not self.grading:
            return self.fail('EMPTY_BOARD_LINES', '판서할 줄이 없습니다.')
        self.run('say', self.after_say, data['explanation'], ('SOLVING', 'SPEAKING'))

    def after_say(self, outcome):
        """쓸 수식이 없는 문제의 해설을 끝까지 말하면 호출한다. 로봇을 움직이지 않고 마친다."""
        self.change(phase='SUCCEEDED', code='OK', detail='판서할 수식이 없는 문제라 말로만 풀이했습니다.')

    def after_write(self, outcome):
        """판서 단계 결과를 받는다. 실제 로봇은 OK, 모의는 PREVIEW_ONLY만 정상 종료로 본다."""
        phase, code = ('SUCCEEDED', 'OK') if self.writes else ('PREVIEWED', 'PREVIEW_ONLY')
        if outcome.code == code:
            self.change(phase=phase, code=code, detail=outcome.detail)
        else:
            self.block('MODE_MISMATCH', f'{"실제 판서" if self.writes else "미리보기"}에서 예상하지 못한 결과 '
                       f'{outcome.code}을(를) 받았습니다.')

    # 상태 ------------------------------------------------------------------

    def ask(self, stage, question, choices, on_answer):
        """학생에게 물을 때 호출한다. 새 prompt_id로 질문을 열고 답을 기다린다."""
        self.on_answer = on_answer
        self.change(phase='WAITING_USER', stage=stage, prompt_id=new_id(),
                    question=question, choices=choices)

    def close_question(self):
        """답을 받거나 취소할 때 호출한다. 질문 필드를 비워 같은 질문에 다시 답할 수 없게 한다."""
        self.on_answer = None
        self.state.prompt_id, self.state.question, self.state.choices = '', '', []

    def fail(self, code, detail):
        """작업을 계속할 수 없을 때 호출한다. 사유를 담아 FAILED로 끝낸다."""
        if not self.block_if_unsafe():
            self.change(phase='FAILED', code=code, detail=detail)

    def finish_cancel(self):
        """진행 중인 단계가 끝난 뒤 호출한다. 작업을 CANCELED로 끝낸다."""
        if not self.block_if_unsafe():
            self.change(phase='CANCELED', detail=self.worker.describe(self.kind))

    def succeed(self):
        """물품 작업의 모든 확인이 끝나면 호출한다. 정리까지 마쳤으면 학습 세션을 닫는다."""
        self.state.current_object_id = ''
        self.change(phase='SUCCEEDED', code='OK',
                    detail=self.items.notice or self.worker.describe(self.kind))
        if self.state.intent == 'CLEANUP':
            self.session_id = ''
            self.items.forget()

    def block(self, code, detail):
        """현장 확인이 필요할 때 호출한다. 다음 동작을 막고 BLOCKED로 둔다."""
        self.close_question()
        self.cause = code, detail
        self.change(phase='BLOCKED', code=code, detail=detail)

    def block_if_unsafe(self):
        """물품 작업을 끝내기 전에 로봇이 위험한 상태면 BLOCKED로 두고 True를 반환한다."""
        hazard = self.items and self.items.script and self.items.robot.hazard()
        if hazard:
            self.block(*hazard)
        return bool(hazard)

    def change(self, **fields):
        """상태 필드를 바꾸고 발행 함수를 부른다."""
        for name, value in fields.items():
            setattr(self.state, name, value)
        if self.state.phase in (*FINISHED, 'BLOCKED'):
            self.selected = None
            if self.items and self.kind != 'recover':  # 복구하는 동안에는 처음 남긴 미확인 품목을 지킨다
                self.state.unresolved_ids = self.items.close()
        self.on_change(self.state)
