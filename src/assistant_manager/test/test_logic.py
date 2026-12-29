"""상태 전환 규칙을 검사한다. ROS 네트워크를 사용하지 않고 하위 단계 결과를 직접 넣는다."""
from copy import deepcopy
from pathlib import Path

import pytest
import yaml
from assistant_interfaces.msg import Choice, ProblemCandidate

from assistant_manager.question import read_formula
from assistant_manager.task_logic import TaskLogic
from assistant_manager.worker import MockWorker, Outcome, UnavailableWorker, check_mock

SOLUTION = {'explanation': 'e', 'answer': 'x=4', 'board_lines': ['2x=8', 'x=4'],
            'check_state': 'PASSED'}


class Hand:
    """시작·취소 요청을 기록만 하는 실행기. 시험이 원하는 때에 결과를 넣는다."""

    def __init__(self):
        """빈 기록으로 시작한다."""
        self.started, self.canceled, self.problems = [], [], []

    def describe(self, kind):
        """상태에 표시할 시험용 설명을 반환한다."""
        return '시험'

    def start(self, step_id, kind, state, finish, problem=None):
        """시작한 단계의 ID와 종류, 받은 문항 원본을 기록한다."""
        self.started.append((step_id, kind))
        if problem:
            self.problems.append(problem)

    def cancel(self, step_id):
        """취소한 단계의 ID를 기록한다."""
        self.canceled.append(step_id)


class Bench:
    """작업 규칙 하나와 기록용 실행기를 묶어 시험 순서를 짧게 쓰게 하는 객체."""

    def __init__(self):
        """대기 상태의 작업 규칙을 만든다."""
        self.worker, self.history = Hand(), []
        self.logic = TaskLogic(self.worker, lambda state: self.history.append(deepcopy(state)))

    @property
    def state(self):
        """현재 작업 상태를 반환한다."""
        return self.logic.state

    def submit(self, request_id='r1', text='3번 풀이', source='TEXT'):
        """요청을 제출하고 접수 결과를 반환한다."""
        return self.logic.submit(request_id, source, text)

    def finish(self, **fields):
        """가장 최근 단계에 결과를 넣는다."""
        self.logic.finish(self.worker.started[-1][0], Outcome(**fields))

    def answer(self, choice):
        """현재 질문에 답하고 접수 결과를 반환한다."""
        return self.logic.answer(self.state.task_id, self.state.prompt_id, choice)

    def observed(self, number='3', problems=(('3', '2x+3=11'),)):
        """요청부터 관측 완료까지 진행한다. problems는 (번호, 식) 목록이다."""
        self.submit()
        self.finish(data={'intent': 'SOLVE', 'problem_number': number})
        self.finish(data={'observation_id': 'o1', 'page': '12', 'problems': [
            ProblemCandidate(candidate_id=f'c{i}', problem_number=n, text=t, read_state='READABLE')
            for i, (n, t) in enumerate(problems)]})
        return self


def test_solve_to_preview():
    """확인 전에는 풀이가 시작되지 않고, 전체 순서와 결과가 설계와 같은지 확인한다."""
    bench = Bench()
    assert bench.state.phase == 'IDLE' and not bench.state.task_id
    bench.observed()
    assert bench.state.question == '3번, 2x 더하기 3은 11, 맞나요?'
    assert [kind for _, kind in bench.worker.started] == ['interpret', 'observe']
    assert bench.answer('confirm') == (True, 'OK', '')
    assert not (bench.state.prompt_id or bench.state.question or bench.state.choices)
    assert not bench.state.answer
    bench.finish(data=SOLUTION)
    assert (bench.state.answer, bench.state.check_state) == ('x=4', 'PASSED')
    bench.finish(code='PREVIEW_ONLY')
    assert [s.phase for s in bench.history] == [
        'INTERPRETING', 'OBSERVING', 'WAITING_USER', 'SOLVING', 'EXECUTING', 'PREVIEWED']
    assert bench.state.code == 'PREVIEW_ONLY'
    steps = [step for step, _ in bench.worker.started]
    assert len(set(steps)) == 4 and bench.state.step_id == steps[-1]
    assert len({s.task_id for s in bench.history}) == 1


def test_duplicate_conflict_busy():
    """재전송, 내용 충돌, 작업 중 새 요청을 구분하고 기존 작업을 유지하는지 확인한다."""
    bench = Bench()
    first = bench.submit()
    assert first[0] and first[2] == 'OK'
    assert bench.submit() == first
    assert bench.submit(text='다른 요청')[::2] == (False, 'ID_CONFLICT')
    assert bench.submit(source='VOICE')[::2] == (False, 'ID_CONFLICT')
    assert bench.submit('r2')[:3] == (False, '', 'BUSY')
    assert len(bench.worker.started) == 1 and bench.state.task_id == first[1]
    bench.finish(status='ABORTED', code='API_ERROR')
    assert bench.submit() == first and bench.state.phase == 'FAILED'
    assert bench.submit('r2')[0]  # 거절했던 ID는 작업이 끝난 뒤 다시 낼 수 있다


@pytest.mark.parametrize('request_id,text', [('', '풀이'), ('r', '  ')])
def test_invalid_request(request_id, text):
    """빈 요청은 작업을 만들지 않는지 확인한다."""
    bench = Bench()
    assert bench.logic.submit(request_id, 'TEXT', text)[:3] == (False, '', 'INVALID_REQUEST')
    assert bench.state.phase == 'IDLE'


def test_new_task_clears_previous_result():
    """새 작업이 세션은 유지하고 이전 결과는 비우는지 확인한다."""
    bench = Bench().observed()
    bench.answer('confirm')
    bench.finish(data=SOLUTION)
    bench.finish(code='PREVIEW_ONLY')
    old = deepcopy(bench.state)
    bench.submit('r2', '다음 요청')
    new = bench.state
    assert new.session_id == old.session_id and new.task_id != old.task_id
    assert not (new.answer or new.explanation or new.board_lines or new.problem_text
                or new.problem_number or new.page or new.check_state or new.intent)
    assert new.code == 'OK' and new.request_text == '다음 요청'


@pytest.mark.parametrize('number', ['', '9', '3'])
def test_select_then_confirm(number):
    """번호 없음, 없는 번호, 겹친 번호는 문항을 고른 뒤 새 질문으로 다시 확인하는지 본다."""
    bench = Bench().observed(number, (('2', 'x=1'), ('3', '2x+3=11'), ('3', 'x+1=2')))
    first, labels = bench.state.prompt_id, [c.label for c in bench.state.choices]
    assert bench.state.stage == 'SELECT_PROBLEM'
    assert labels == (['3번 · 2x+3=11', '3번 · x+1=2'] if number == '3'
                      else ['2번', '3번 · 2x+3=11', '3번 · x+1=2'])
    assert bench.answer('c2')[0]
    assert (bench.state.stage, bench.state.problem_text) == ('CONFIRM_PROBLEM', 'x+1=2')
    assert bench.state.prompt_id != first
    assert bench.logic.answer(bench.state.task_id, first, 'c2')[1] == 'STALE_PROMPT'
    assert len(bench.worker.started) == 2


def test_bad_and_duplicate_answers():
    """잘못된 답은 질문을 닫지 않고, 두 번째 답은 반영되지 않는지 확인한다."""
    bench = Bench().observed()
    task, prompt = bench.state.task_id, bench.state.prompt_id
    assert bench.logic.answer('other', prompt, 'confirm')[1] == 'STALE_PROMPT'
    assert bench.logic.answer(task, 'other', 'confirm')[1] == 'STALE_PROMPT'
    assert bench.answer('maybe')[1] == 'INVALID_CHOICE'
    assert bench.state.prompt_id == prompt and bench.state.phase == 'WAITING_USER'
    assert bench.logic.answer(task, prompt, 'confirm')[0]
    assert bench.logic.answer(task, prompt, 'confirm')[1] == 'STALE_PROMPT'
    assert bench.logic.answer(task, '', 'confirm')[1] == 'STALE_PROMPT'
    assert [kind for _, kind in bench.worker.started].count('solve') == 1


def test_retry_observes_again():
    """부정 응답이 풀이 대신 재관측과 새 질문으로 이어지는지 확인한다."""
    bench = Bench().observed()
    prompt = bench.state.prompt_id
    bench.answer('retry')
    assert bench.state.phase == 'OBSERVING'
    assert not bench.state.problem_text and not bench.state.observation_id
    bench.finish(data={'observation_id': 'o2', 'page': '12', 'problems': [
        ProblemCandidate(candidate_id='n', problem_number='3', text='2x+8=11')]})
    assert bench.state.problem_text == '2x+8=11' and bench.state.prompt_id != prompt
    assert 'solve' not in [kind for _, kind in bench.worker.started]


@pytest.mark.parametrize('outcome,code', [
    ({'code': 'CHECK_FAILED', 'data': {**SOLUTION, 'check_state': 'FAILED'}}, 'CHECK_FAILED'),
    ({'data': {**SOLUTION, 'check_state': 'UNKNOWN'}}, 'CHECK_FAILED'),
    ({'status': 'ABORTED', 'code': 'API_ERROR'}, 'API_ERROR')])
def test_solution_not_published_without_check(outcome, code):
    """검산을 통과하지 못하면 답과 판서 줄을 비우고 판서로 넘어가지 않는지 확인한다."""
    bench = Bench().observed()
    bench.answer('confirm')
    bench.finish(**outcome)
    state = bench.state
    assert (state.phase, state.code) == ('FAILED', code)
    assert not (state.answer or state.board_lines or state.explanation)
    assert bench.worker.started[-1][1] == 'solve'


def test_cancel_while_waiting():
    """질문 대기 중 취소하면 질문이 만료되고 다시 진행되지 않는지 확인한다."""
    bench = Bench().observed()
    task, prompt = bench.state.task_id, bench.state.prompt_id
    assert bench.logic.cancel('other')[1] == 'NOT_FOUND'
    assert bench.state.phase == 'WAITING_USER'
    assert bench.logic.cancel(task)[0]
    assert [s.phase for s in bench.history[-2:]] == ['CANCELING', 'CANCELED']
    assert not bench.state.prompt_id
    assert bench.logic.answer(task, prompt, 'confirm')[1] == 'STALE_PROMPT'
    assert bench.logic.cancel(task)[1] == 'ALREADY_FINISHED'
    bench.submit('r2')
    assert bench.logic.cancel(task)[1] == 'ALREADY_FINISHED'
    assert bench.state.phase == 'INTERPRETING'


def test_cancel_running_step_ignores_late_success():
    """멈춤 확인 전에는 CANCELING을 유지하고 늦은 성공이 작업을 되살리지 않는지 확인한다."""
    bench = Bench().observed()
    bench.answer('confirm')
    step = bench.worker.started[-1][0]
    for _ in range(2):
        assert bench.logic.cancel(bench.state.task_id)[0]
    assert bench.worker.canceled == [step] and bench.state.phase == 'CANCELING'
    assert bench.submit('r2')[2] == 'BUSY'
    bench.finish(data=SOLUTION)
    bench.finish(data=SOLUTION)
    assert bench.state.phase == 'CANCELED' and not bench.state.answer
    assert bench.worker.started[-1][0] == step


def test_late_result_of_previous_task():
    """이전 작업의 결과가 새 작업의 상태를 바꾸지 않는지 확인한다."""
    bench = Bench()
    bench.submit()
    old = bench.worker.started[-1][0]
    bench.logic.cancel(bench.state.task_id)
    bench.finish(status='CANCELED')
    bench.submit('r2')
    bench.logic.finish(old, Outcome(data={'intent': 'SOLVE'}))
    assert bench.state.phase == 'INTERPRETING' and len(bench.worker.started) == 2


@pytest.mark.parametrize('cancel,outcome,code', [
    (True, {'status': 'CANCELED', 'code': 'SAFETY_STOP', 'stopped': False}, 'SAFETY_STOP'),
    (False, {'code': 'OK'}, 'MODE_MISMATCH')])
def test_blocked(cancel, outcome, code):
    """정지 미확인과 미리보기의 예상 밖 성공은 보류되고 저절로 풀리지 않는지 확인한다."""
    bench = Bench().observed()
    bench.answer('confirm')
    bench.finish(data=SOLUTION)
    if cancel:
        bench.logic.cancel(bench.state.task_id)
    bench.finish(**outcome)
    assert (bench.state.phase, bench.state.code) == ('BLOCKED', code)
    assert bench.submit('r2')[2] == 'BUSY'
    assert not bench.logic.cancel(bench.state.task_id)[0]
    assert bench.state.phase == 'BLOCKED'


@pytest.mark.parametrize('intent', ['PREPARE', 'GRADE', 'HINT', 'CLEANUP'])
def test_unconnected_intents(intent):
    """연결되지 않은 의도가 성공으로 끝나지 않는지 확인한다."""
    bench = Bench()
    bench.submit()
    bench.finish(data={'intent': intent})
    assert (bench.state.phase, bench.state.code) == ('FAILED', 'NOT_IMPLEMENTED')
    assert bench.state.intent == intent


def test_unknown_intent():
    """모호한 요청은 의도를 묻고, 선택지가 없으면 실패로 안내하는지 확인한다."""
    bench = Bench()
    bench.submit()
    bench.finish(data={'intent': 'UNKNOWN', 'choices': [Choice(choice_id='SOLVE', label='풀이')]})
    assert bench.state.stage == 'SELECT_INTENT'
    bench.answer('SOLVE')
    assert (bench.state.intent, bench.state.phase) == ('SOLVE', 'OBSERVING')
    bench = Bench()
    bench.submit()
    bench.finish(data={'intent': 'UNKNOWN'})
    assert (bench.state.phase, bench.state.code) == ('FAILED', 'NOT_FOUND')


def test_original_problem_is_kept_until_solved():
    """고른 문항 원본이 그대로 풀이에 전달되고 이후 폐기되는지 확인한다."""
    bench = Bench()
    bench.submit()
    bench.finish(data={'intent': 'SOLVE'})
    items = [ProblemCandidate(candidate_id=f'c{i}', problem_number=str(i), text=f'x={i}',
                              read_state='UNCERTAIN') for i in (1, 2)]
    items[1].roi.width = 77
    bench.finish(data={'observation_id': 'o1', 'page': '1', 'problems': items})
    bench.answer('c2')
    bench.answer('confirm')
    assert bench.worker.problems == [items[1]]
    bench.finish(status='ABORTED', code='API_ERROR')
    assert bench.logic.selected is None


@pytest.mark.parametrize('stop', ['retry', 'cancel'])
def test_selection_is_dropped(stop):
    """재관측과 취소 때 이전 선택을 버리는지 확인한다."""
    bench = Bench().observed()
    assert bench.logic.selected
    if stop == 'retry':
        bench.answer('retry')
    else:
        bench.logic.cancel(bench.state.task_id)
    assert bench.logic.selected is None


def test_stale_observation():
    """확인한 문항의 관측 ID가 현재와 다르면 풀이를 요청하지 않는지 확인한다."""
    bench = Bench().observed()
    bench.state.observation_id = 'other'
    bench.answer('confirm')
    assert (bench.state.phase, bench.state.code) == ('FAILED', 'STALE_OBSERVATION')
    assert not bench.worker.problems


def test_unknown_choices_are_filtered():
    """처리할 수 없는 의도 선택지는 보여 주지 않는지 확인한다."""
    bench = Bench()
    bench.submit()
    bench.finish(data={'intent': 'UNKNOWN', 'choices': [
        Choice(choice_id='DANCE', label='춤'), Choice(choice_id='SOLVE', label='풀이')]})
    assert [item.choice_id for item in bench.state.choices] == ['SOLVE']


def test_unavailable_worker():
    """외부 기능이 없으면 접수한 뒤 미구현으로 끝나는지 확인한다."""
    logic = TaskLogic(UnavailableWorker(), lambda state: None)
    assert logic.submit('r1', 'TEXT', '3번 풀이')[0]
    assert (logic.state.phase, logic.state.code) == ('FAILED', 'NOT_IMPLEMENTED')


def test_mock_worker_cancel():
    """모의 실행기가 취소된 결과를 버리고 멈춤 확인만 돌려주는지 확인한다."""
    waiting, results = [], []

    def delay(call):
        """예약을 목록에 넣고 취소 함수를 반환한다."""
        waiting.append(call)
        return lambda: waiting.remove(call)
    worker = MockWorker('12', [], [], delay)
    worker.start('s1', 'write', None, lambda step, outcome: results.append((step, outcome.status)))
    worker.cancel('s1')
    worker.cancel('unknown')
    assert len(waiting) == 1 and not results
    waiting.pop()()
    assert results == [('s1', 'CANCELED')] and not worker.running


def mock_config():
    """패키지에 들어 있는 manager.yaml의 mock 설정을 반환한다."""
    path = Path(__file__).resolve().parents[1] / 'config/manager.yaml'
    return yaml.safe_load(path.read_text())['/**']['ros__parameters']['mock']


def test_mock_config_ok():
    """제공하는 설정이 검사를 통과하는지 확인한다."""
    check_mock(**mock_config())


@pytest.mark.parametrize('path,value,message', [
    (('step_seconds',), 'abc', 'step_seconds: 0 이상'),
    (('step_seconds',), -1, 'step_seconds: 0 이상'),
    (('page',), 12, 'page: 따옴표'),
    (('problems',), {}, 'problems: 항목이 하나 이상'),
    (('problems', 'q3', 'answer'), None, 'problems.q3.answer: 항목이 없습니다'),
    (('problems', 'q3', 'number'), 3, 'problems.q3.number: 문자열이'),
    (('problems', 'q3', 'board_lines'), 'x=4', 'problems.q3.board_lines: 문자열 목록이'),
    (('problems', 'q3', 'board_lines'), [4], 'problems.q3.board_lines: 문자열 목록이'),
    (('problems', 'q3', 'check_state'), 'PASS', 'problems.q3.check_state: PASSED'),
    (('requests', 'solve', 'intent'), None, 'requests.solve.intent: 항목이 없습니다'),
    (('requests', 'fetch_book', 'class_ids'), 'pen', 'fetch_book.class_ids: 문자열 목록이'),
    (('requests', 'fetch_book', 'class_ids'), ['pen', 1], 'fetch_book.class_ids: 문자열 목록이'),
    (('requests', 'solve', 'nubmer'), '3', 'requests.solve.nubmer: 알 수 없는')])
def test_mock_config_errors(path, value, message):
    """잘못된 항목의 위치를 알려 주는지 확인한다. value가 None이면 항목을 지운다."""
    config = target = mock_config()
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    if value is None:
        del target[path[-1]]
    with pytest.raises(ValueError, match=message):
        check_mock(**config)


@pytest.mark.parametrize('formula,expected', [
    ('2x + 3 = 11', '2x 더하기 3은 11'), ('x-4=3', 'x 빼기 4는 3'),
    ('-2x=10', '마이너스 2x는 10'), ('x²=9', 'x 제곱은 9'), ('2x+3', '2x 더하기 3')])
def test_read_formula(formula, expected):
    """식을 조사까지 맞게 읽는지 확인한다."""
    assert read_formula(formula) == expected
