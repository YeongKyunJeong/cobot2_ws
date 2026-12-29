"""혼합 모드에서 AI 액션 호출, 실패, 취소, 음성 질문을 검사한다.

시험용 액션 서버로 지연·거절·종료를 재현한다. 마이크, GPU, 로봇, API를 사용하지 않는다.
"""
from collections import defaultdict
from pathlib import Path

import pytest
import rclpy
import yaml
from action_msgs.msg import GoalStatusArray
from assistant_interfaces.action import InterpretRequest, SolveProblem, Speak
from assistant_interfaces.srv import AnswerPrompt, CancelTask
from rclpy.action import ActionServer, CancelResponse, GoalResponse
from rclpy.parameter import Parameter
from rclpy.task import Future
from support import LATCHED, Client, launched, launched_manager, submit

from assistant_manager.manager_node import TaskManager

KINDS = {'interpret': InterpretRequest, 'solve': SolveProblem, 'speak': Speak}
SOLUTION = {'code': 'OK', 'answer': 'x=42', 'explanation': '시험 풀이', 'check_state': 'PASSED',
            'board_lines': ['x=40+2', 'x=42']}


def make_manager(context, **changes):
    """manager.yaml을 읽어 짧은 대기 시간으로 바꾼 작업 관리자를 만든다. changes는 바꿀 설정이다."""
    path = Path(__file__).resolve().parents[1] / 'config/manager.yaml'
    values = {}

    def flatten(prefix, table):
        """중첩된 설정을 '이름.항목' 형태로 편다."""
        for key, value in table.items():
            if isinstance(value, dict):
                flatten(prefix + key + '.', value)
            else:
                values[prefix + key] = value
    flatten('', yaml.safe_load(path.read_text())['/**']['ros__parameters'])
    values.update({'use_mock': False, 'use_hybrid': True, 'use_speak': False,
                   'state_period_seconds': 0.05, 'mock.step_seconds': 0.02,
                   'server_wait_seconds': 0.5, 'server_lost_seconds': 0.4, **changes})
    return TaskManager(namespace='assistant', context=context, parameter_overrides=[
        Parameter(key, value=value) for key, value in values.items()])


class FakeAi:
    """시험용 AI 서버. 받은 목표를 기록하고 정해진 결과를 돌려준다.

    gates에 Future를 넣은 액션은 그 Future가 끝나거나 취소될 때까지 결과를 미룬다.
    """

    def __init__(self, context, kinds):
        """kinds에 적힌 액션 서버만 연다."""
        self.node = rclpy.create_node('fake_ai', namespace='assistant', context=context)
        self.goals = defaultdict(list)
        self.canceled = []
        self.gates, self.accept_gates = {}, {}
        self.reject, self.abort, self.no_cancel = set(), set(), set()
        self.results = {
            'interpret': {'code': 'OK', 'intent': 'SOLVE', 'problem_number': '3'},
            'solve': dict(SOLUTION), 'speak': {'code': 'OK', 'completed': True}}
        self.servers = {}
        for name in kinds:
            self.open(name)

    def open(self, name):
        """액션 서버 하나를 연다."""
        async def on_goal(goal):
            """목표를 기록하고 수락하거나 거절한다."""
            self.goals[name].append(goal)
            if name in self.accept_gates:
                await self.accept_gates[name]
            return GoalResponse.REJECT if name in self.reject else GoalResponse.ACCEPT

        def on_cancel(handle):
            """취소를 기록하고 받아들이거나 거절한다."""
            self.canceled.append(name)
            if name in self.no_cancel:
                return CancelResponse.REJECT
            if name in self.gates and not self.gates[name].done():
                self.gates[name].set_result(None)
            return CancelResponse.ACCEPT

        async def execute(handle):
            """문이 열리면 정해진 결과로 끝낸다."""
            if name in self.gates:
                await self.gates[name]
            if handle.is_cancel_requested:
                handle.canceled()
            elif name in self.abort:
                handle.abort()
            else:
                handle.succeed()
            return KINDS[name].Result(**self.results[name])
        self.servers[name] = ActionServer(self.node, KINDS[name], 'ai/' + name, execute,
                                          goal_callback=on_goal, cancel_callback=on_cancel)

    def close(self, name):
        """액션 서버 하나를 종료한다."""
        self.servers.pop(name).destroy()


@pytest.fixture
def start(context):
    """작업 관리자, 시험용 AI, 요청용 노드를 묶어 띄우는 함수를 반환한다."""
    opened = []

    def run(*kinds, **changes):
        """kinds의 서버만 열고 (요청용 노드, 시험용 AI)를 반환한다."""
        ai = FakeAi(context, kinds)
        manager = make_manager(context, **changes)
        client = Client(context, manager, ai.node)
        opened.append((client, manager, ai))
        worker = manager.watched[0]
        ready = worker.interpret, worker.solve
        client.until(lambda: all(
            port.client.server_is_ready() for port in ready if port.name.split('/')[-1] in kinds))
        return client, ai
    yield run
    for client, manager, ai in opened:
        for name in list(ai.servers):
            ai.close(name)
        worker = manager.watched[0]
        # 다음 시험에 이전 서버가 섞이지 않도록 사라진 것까지 확인한다.
        client.until(lambda: not worker.interpret.servers() | worker.solve.servers())
        client.close()
        ai.node.destroy_node()
        manager.destroy_node()


def reply(client, state, choice):
    """state의 질문에 답하고 응답 코드를 반환한다."""
    return client.call(AnswerPrompt, task_id=state.task_id, prompt_id=state.prompt_id,
                       choice_id=choice).code


def confirmed(client, request_id='r1'):
    """요청을 내고 확인 질문에 동의해 풀이를 시작시킨 뒤 작업 ID를 반환한다."""
    task = submit(client, request_id).task_id
    assert reply(client, client.reach(task, 'WAITING_USER'), 'confirm') == 'OK'
    return task


def settle(client, ticks=6):
    """늦은 결과가 반영될 시간을 주려고 상태가 ticks번 더 발행될 때까지 기다린다."""
    count = len(client.states)
    client.until(lambda: len(client.states) >= count + ticks)


def test_real_ai_node(context):
    """별도 프로세스의 실제 AI 노드와 launch로 띄운 작업 관리자를 연결해 검사한다."""
    with launched_manager(context, 'hybrid:=true') as client:
        with launched('assistant_ai', 'ai.launch.py', 'voice:=false'):
            check_real_ai(client)
        for name in ('interpret', 'solve'):
            client.gone(f'/assistant/ai/{name}/_action/status')


def check_real_ai(client):
    """실제 AI 노드의 액션 호출 횟수와 결과, 미구현 요청의 실패를 확인한다."""
    calls = defaultdict(set)

    def count(name):
        """액션 상태 토픽에서 목표 ID를 모아 호출 횟수를 센다."""
        client.node.create_subscription(
            GoalStatusArray, f'/assistant/ai/{name}/_action/status',
            lambda message: calls[name].update(
                bytes(item.goal_info.goal_id.uuid) for item in message.status_list), LATCHED)
    count('interpret')
    count('solve')
    task = submit(client, 'r1', '3번 풀어 주세요').task_id
    asked = client.reach(task, 'WAITING_USER')
    assert asked.question == '3번, 2x 더하기 3은 11, 맞나요?'
    client.until(lambda: calls['interpret'])
    assert len(calls['interpret']) == 1 and not calls['solve']
    assert reply(client, asked, 'confirm') == 'OK'
    done = client.reach(task, 'PREVIEWED')
    client.until(lambda: calls['solve'])
    assert len(calls['solve']) == 1
    assert (done.answer, done.check_state, done.code) == ('x=4', 'PASSED', 'PREVIEW_ONLY')
    assert list(done.board_lines) == ['2x+3=11', '2x=8', 'x=4']
    assert 'SVG는 생성되지 않았습니다' in done.detail

    # 고정 예제가 아닌 4번은 미구현이고, 연결하지 않은 의도도 성공이 아니다.
    task = submit(client, 'r2', '4번 풀어 주세요').task_id
    assert reply(client, client.reach(task, 'WAITING_USER'), 'confirm') == 'OK'
    failed = client.reach(task, 'FAILED')
    assert (failed.code, failed.stage, failed.answer) == ('NOT_IMPLEMENTED', 'SOLVE', '')
    task = submit(client, 'r3', '다 풀었어요').task_id
    failed = client.reach(task, 'FAILED')
    assert (failed.intent, failed.code) == ('GRADE', 'NOT_IMPLEMENTED')


def test_server_values_are_used(start):
    """YAML과 다른 풀이가 그대로 상태에 실리고 문항 원본이 전달되는지 확인한다."""
    client, ai = start('interpret', 'solve')
    task = submit(client, 'r1', 'YAML에 없는 문장').task_id
    asked = client.reach(task, 'WAITING_USER')
    assert not ai.goals['solve']
    assert reply(client, asked, 'confirm') == 'OK'
    assert reply(client, asked, 'confirm') == 'STALE_PROMPT'
    done = client.reach(task, 'PREVIEWED')
    assert (done.answer, list(done.board_lines)) == ('x=42', ['x=40+2', 'x=42'])
    interpret, = ai.goals['interpret']
    solve, = ai.goals['solve']
    assert (interpret.task_id, interpret.text) == (task, 'YAML에 없는 문장')
    assert interpret.step_id and interpret.step_id != solve.step_id
    assert (solve.task_id, solve.observation_id) == (task, asked.observation_id)
    problem = solve.problem
    assert problem.candidate_id and problem.read_state == 'READABLE'
    assert (problem.problem_number, problem.text) == ('3', '2x+3=11')


def test_select_retry_confirm(start):
    """문항 선택과 재관측을 거치면 마지막 관측의 후보만 풀이에 전달되는지 확인한다."""
    client, ai = start('interpret', 'solve')
    ai.results['interpret'] = {'code': 'OK', 'intent': 'SOLVE'}
    task = submit(client, 'r1', '이 문제 풀어 줘').task_id
    select = client.reach(task, 'WAITING_USER')
    choice = next(item.choice_id for item in select.choices if item.label == '3번')
    assert reply(client, select, choice) == 'OK'
    client.until(lambda: client.states[-1].stage == 'CONFIRM_PROBLEM')
    first = client.states[-1]
    assert reply(client, first, 'retry') == 'OK'
    client.until(lambda: client.states[-1].prompt_id not in ('', first.prompt_id))
    second = client.states[-1]
    assert reply(client, first, 'confirm') == 'STALE_PROMPT' and not ai.goals['solve']
    assert reply(client, second, 'confirm') == 'OK'
    client.reach(task, 'PREVIEWED')
    goal, = ai.goals['solve']
    assert goal.observation_id == second.observation_id != first.observation_id
    assert goal.problem.candidate_id != choice


@pytest.mark.parametrize('change,code', [
    ({'reject': {'solve'}}, 'GOAL_REJECTED'),
    ({'abort': {'solve'}}, 'ACTION_FAILED'),
    ({'abort': {'solve'}, 'result': {'code': 'API_ERROR'}}, 'API_ERROR'),
    ({'result': {'code': ''}}, 'ACTION_FAILED'),
    ({'result': {'code': 'NOT_IMPLEMENTED'}}, 'NOT_IMPLEMENTED'),
    ({'result': {'check_state': 'FAILED'}}, 'CHECK_FAILED'),
    ({'result': {'board_lines': []}}, 'EMPTY_BOARD_LINES')])
def test_solve_failures(start, change, code):
    """풀이가 실패하면 사유를 보존하고 판서 단계로 넘어가지 않는지 확인한다."""
    client, ai = start('interpret', 'solve')
    ai.reject, ai.abort = change.get('reject', set()), change.get('abort', set())
    ai.results['solve'].update(change.get('result', {}))
    failed = client.reach(confirmed(client), 'FAILED')
    assert failed.code == code and failed.detail
    assert 'EXECUTING' not in [state.phase for state in client.states]


def test_waits_for_server(start):
    """서버가 없으면 정한 시간만 기다리고, 그 안에 켜지면 이어서 진행하는지 확인한다."""
    client, ai = start('solve')
    task = submit(client, 'r1').task_id
    settle(client, 3)
    assert client.states[-1].phase == 'INTERPRETING'
    failed = client.reach(task, 'FAILED')
    assert failed.code == 'SERVER_UNAVAILABLE' and 'ai/interpret' in failed.detail
    task = submit(client, 'r2').task_id
    ai.open('interpret')
    client.reach(task, 'WAITING_USER')
    assert len(ai.goals['interpret']) == 1

    # 풀이 서버가 없을 때 모의 풀이로 대신하지 않고, 기다리는 중에도 취소된다.
    ai.close('solve')
    settle(client, 3)
    assert reply(client, client.states[-1], 'confirm') == 'OK'
    client.reach(task, 'SOLVING')
    assert client.call(CancelTask, task_id=task).accepted
    client.reach(task, 'CANCELED')
    failed = client.reach(confirmed(client, 'r3'), 'FAILED')
    assert failed.code == 'SERVER_UNAVAILABLE' and not failed.answer and not ai.goals['solve']


@pytest.mark.parametrize('restart', [False, True])
def test_server_lost(start, restart):
    """처리 중 서버가 꺼지면 다시 켜져도 실패로 끝내고 요청을 다시 보내지 않는지 확인한다."""
    client, ai = start('interpret', 'solve')
    ai.gates['solve'] = Future()
    task = confirmed(client)
    client.until(lambda: ai.goals['solve'])
    settle(client, 12)  # 살아 있는 서버의 늦은 응답은 실패가 아니다
    assert client.states[-1].phase == 'SOLVING'
    ai.close('solve')
    if restart:
        ai.open('solve')
    assert client.reach(task, 'FAILED').code == 'SERVER_LOST'
    assert len(ai.goals['solve']) == 1


def test_server_lost_while_canceling(start):
    """취소 확인을 기다리다 AI 서버가 꺼지면 BLOCKED가 아니라 CANCELED로 끝나는지 확인한다."""
    client, ai = start('interpret', 'solve')
    ai.gates['solve'], ai.no_cancel = Future(), {'solve'}
    task = confirmed(client)
    client.until(lambda: ai.goals['solve'])
    client.call(CancelTask, task_id=task)
    settle(client)
    assert client.states[-1].phase == 'CANCELING'
    ai.close('solve')
    client.reach(task, 'CANCELED')
    assert submit(client, 'r2').accepted


def test_cancel_before_accept(start):
    """목표 수락 전에 취소해도 수락 뒤 취소가 전달되고 다음 단계로 가지 않는지 확인한다."""
    client, ai = start('interpret', 'solve')
    ai.accept_gates['solve'], ai.gates['solve'] = Future(), Future()
    task = confirmed(client)
    client.until(lambda: ai.goals['solve'])
    assert client.call(CancelTask, task_id=task).accepted
    settle(client)
    assert client.states[-1].phase == 'CANCELING' and not ai.canceled
    ai.accept_gates['solve'].set_result(None)
    client.reach(task, 'CANCELED')
    assert ai.canceled == ['solve']


@pytest.mark.parametrize('refuse', [False, True])
def test_cancel_running_goal(start, refuse):
    """취소가 거절되면 최종 결과까지 기다리고, 늦은 성공이 작업을 이어 가지 않는지 확인한다."""
    client, ai = start('interpret', 'solve')
    ai.gates['solve'], ai.no_cancel = Future(), {'solve'} if refuse else set()
    task = confirmed(client)
    client.until(lambda: ai.goals['solve'])
    for _ in range(2):
        assert client.call(CancelTask, task_id=task).accepted
    if refuse:
        settle(client)
        assert client.states[-1].phase == 'CANCELING'
        ai.gates['solve'].set_result(None)
    client.reach(task, 'CANCELED')
    settle(client)
    last = client.states[-1]
    assert (last.phase, last.answer, ai.canceled) == ('CANCELED', '', ['solve'])
    assert 'EXECUTING' not in [state.phase for state in client.states]


def test_speaks_each_question_once(start):
    """질문마다 한 번만 읽고, 재생 중 답하면 중단하며, 재생 결과가 작업을 바꾸지 않는지 확인한다."""
    client, ai = start('interpret', 'solve', 'speak', use_speak=True)
    ai.gates['speak'] = Future()
    task = submit(client, 'r1').task_id
    first = client.reach(task, 'WAITING_USER')
    client.until(lambda: ai.goals['speak'])
    settle(client, 10)
    goal, = ai.goals['speak']
    assert (goal.task_id, goal.text) == (task, first.question)
    assert goal.step_id not in ('', first.step_id)

    assert reply(client, first, 'retry') == 'OK'
    client.until(lambda: ai.canceled == ['speak'])
    ai.gates.pop('speak')
    client.until(lambda: len(ai.goals['speak']) == 2)
    settle(client)
    second = client.states[-1]
    assert second.phase == 'WAITING_USER' and second.prompt_id != first.prompt_id
    assert not ai.goals['solve']  # 재생 완료는 동의가 아니다
    assert reply(client, second, 'confirm') == 'OK'
    assert reply(client, second, 'confirm') == 'STALE_PROMPT'
    client.reach(task, 'PREVIEWED')
    assert (len(ai.goals['speak']), len(ai.goals['solve'])) == (2, 1)


@pytest.mark.parametrize('kinds', [('interpret', 'solve'), ('interpret', 'solve', 'speak')])
def test_answers_without_voice(start, kinds):
    """음성 서버가 없거나 재생에 실패해도 텍스트 답변으로 끝까지 진행하는지 확인한다."""
    client, ai = start(*kinds, use_speak=True)
    ai.abort = {'speak'}
    ai.results['speak'] = {'code': 'AUDIO_ERROR'}
    task = submit(client, 'r1').task_id
    asked = client.reach(task, 'WAITING_USER')
    settle(client, 14)
    assert client.states[-1].prompt_id == asked.prompt_id
    assert reply(client, asked, 'confirm') == 'OK'
    client.reach(task, 'PREVIEWED')
    assert len(ai.goals['speak']) == len(kinds) - 2


@pytest.mark.parametrize('changes,message', [
    ({'use_mock': True}, 'mock과 hybrid'),
    ({'use_hybrid': False, 'use_speak': True}, 'speak는 hybrid'),
    ({'server_wait_seconds': 'abc'}, 'server_wait_seconds'),
    ({'server_lost_seconds': -1.0}, 'server_lost_seconds')])
def test_bad_modes(context, changes, message):
    """충돌하는 실행 인자와 잘못된 대기 시간을 시작할 때 알리는지 확인한다."""
    with pytest.raises(ValueError, match=message):
        make_manager(context, **changes)
