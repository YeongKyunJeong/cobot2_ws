"""“다 풀었어요”의 안내, 촬영, 채점, 결과 말하기를 검사한다. 로봇, 카메라, GPU, 마이크를 사용하지 않는다.

촬영 쪽은 로봇 담당의 실제 신호 코드(scripts/page_scan_wait.py의 Waiter)를 시험용 토픽 이름으로 돌리고,
로봇을 움직이는 scan 함수만 바꿔 넣는다. 신호 형식이 달라지면 이 시험이 실패한다.
"""
import importlib.util
import json
import re
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from assistant_interfaces.msg import GradeResult, RobotState
from assistant_interfaces.srv import CancelTask
from rclpy.task import Future
from std_msgs.msg import String
from support import LATCHED, Client, make_manager, read_parameters, reply, settle, submit
from test_hybrid import FakeAi
from test_logic import Hand

from assistant_manager.grade_flow import STEP_ASIDE, GradeFlow
from assistant_manager.question import GRADE_NOTICE, GRADE_WAIT, ROBOT_STOPPED
from assistant_manager.action_worker import Speaker
from assistant_manager.scan_worker import ScanWorker
from assistant_manager.task_logic import TaskLogic
from assistant_manager.worker import Outcome

SCRIPTS = Path(__file__).resolve().parents[3] / 'scripts'
SCAN = '/assistant/test/robot/page_scan'
SUMMARY = '채점했어요. 두 문제 중 한 문제를 맞았어요. 2번은 틀렸어요.'
RESULTS = [GradeResult(candidate_id=f'c{n}', page='130', problem_number=n, grade_state=state)
           for n, state in (('1', 'CORRECT'), ('2', 'INCORRECT'))]
ENDS = 'SUCCEEDED', 'FAILED', 'CANCELED', 'BLOCKED'


# 순서 규칙. ROS 통신을 쓰지 않는다 ------------------------------------------------


class Desk:
    """채점 순서와 기록용 실행기를 묶은 객체. hazard와 missing은 시험이 바꾼다."""

    def __init__(self, text='왼쪽 페이지 다 풀었어요'):
        """요청을 내고 GRADE로 해석된 직후까지 진행한다."""
        self.hazard = self.missing = None
        self.worker = Hand()
        self.logic = TaskLogic(self.worker, lambda state: None, grading=GradeFlow(
            lambda: self.hazard, lambda: self.missing))
        self.text = text

    @property
    def steps(self):
        """시작한 단계의 이름 목록을 반환한다."""
        return [kind for _, kind in self.worker.started]

    @property
    def state(self):
        """현재 작업 상태를 반환한다."""
        return self.logic.state

    def begin(self):
        """요청을 내고 해석 결과를 넣는다."""
        self.logic.submit('r1', 'VOICE', self.text)
        self.finish(data={'intent': 'GRADE'})
        return self

    def finish(self, **fields):
        """가장 최근 단계에 결과를 넣는다."""
        self.logic.finish(self.worker.started[-1][0], Outcome(**fields))


@pytest.mark.parametrize('text,page', [('왼쪽 페이지 다 풀었어요', 'left'), ('오른쪽 페이지 다 풀었어요', 'right')])
def test_order(text, page):
    """안내, 촬영, 채점을 차례로 하고 결과와 요약 문장을 싣는지 확인한다."""
    desk = Desk(text).begin()
    assert desk.steps == ['interpret', 'say'] and desk.worker.problems == [STEP_ASIDE]
    desk.finish(data={'completed': True})
    assert desk.steps[-1] == 'scan' and desk.worker.problems[-1] == page
    assert (desk.state.phase, desk.state.stage) == ('EXECUTING', 'VIEWING')
    desk.finish(data={'observation_id': f'{page}/20261230_180541'})
    assert desk.steps[-1] == 'grade' and desk.state.phase == 'GRADING'
    assert desk.state.observation_id == f'{page}/20261230_180541'
    desk.finish(detail=SUMMARY, data={'results': RESULTS})
    assert (desk.state.phase, desk.state.code, desk.state.detail) == ('SUCCEEDED', 'OK', SUMMARY)
    assert list(desk.state.grades) == RESULTS and len(desk.steps) == 4 and desk.state.page == '130'


@pytest.mark.parametrize('text', ['다 풀었어요', '왼쪽 오른쪽 다 풀었어요'])
def test_asks_page(text):
    """어느 쪽인지 정할 수 없으면 묻고, 답한 쪽을 찍는지 확인한다."""
    desk = Desk(text).begin()
    assert desk.state.stage == 'SELECT_PAGE' and [c.label for c in desk.state.choices] == ['왼쪽', '오른쪽']
    desk.logic.answer(desk.state.task_id, desk.state.prompt_id, 'right')
    desk.finish()
    assert desk.worker.problems == [STEP_ASIDE, 'right']


def test_no_motion_without_warning():
    """안내를 끝까지 말하지 못하면 촬영을 요청하지 않는지 확인한다."""
    desk = Desk().begin()
    desk.finish(status='ABORTED', code='SPEAK_FAILED')
    assert desk.state.phase == 'FAILED' and 'scan' not in desk.steps


@pytest.mark.parametrize('when', ['before', 'after'])
@pytest.mark.parametrize('kind,phase', [('hazard', 'BLOCKED'), ('missing', 'FAILED')])
def test_not_ready(when, kind, phase):
    """말하기 전이나 말한 뒤에 준비가 안 된 것을 알면 로봇을 움직이지 않는지 확인한다."""
    desk = Desk()
    if when == 'before':
        setattr(desk, kind, ('CODE', '이유'))
    desk.begin()
    assert desk.steps[1:] == ([] if when == 'before' else ['say'])
    if when == 'after':
        setattr(desk, kind, ('CODE', '이유'))
        desk.finish()
    assert (desk.state.phase, desk.state.code) == (phase, 'CODE') and 'scan' not in desk.steps


@pytest.mark.parametrize('stopped,phase', [(True, 'CANCELED'), (False, 'BLOCKED')])
def test_cancel_waits_for_robot(stopped, phase):
    """촬영 중 취소는 로봇이 멈춘 것을 확인한 뒤에 끝나고, 확인하지 못하면 BLOCKED인지 확인한다."""
    desk = Desk().begin()
    desk.finish()
    assert desk.logic.cancel(desk.state.task_id)[0] and desk.state.phase == 'CANCELING'
    desk.finish(stopped=stopped, code='OK' if stopped else 'ROBOT_LOST')
    assert desk.state.phase == phase and 'grade' not in desk.steps


# 실제 통신 ---------------------------------------------------------------------


def load_waiter():
    """로봇 담당의 촬영 대기 프로그램을 시험용 토픽 이름으로 바꿔 불러온다."""
    spec = importlib.util.spec_from_file_location('page_scan_wait_test', SCRIPTS / 'page_scan_wait.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.REQUEST, module.RESULT = SCAN + '_request', SCAN + '_result'
    return module


class Room:
    """작업 관리자, 시험용 AI, 신호만 주고받는 촬영 프로그램을 묶은 객체."""

    def __init__(self, context, scanner=True, kinds=('interpret', 'speak', 'grade'), **changes):
        """changes는 바꿀 작업 관리자 설정이다."""
        self.context, self.count, self.scans = context, 0, []
        self.scan_result, self.photos, self.gate = (True, '다 훑음'), ['a.png'], threading.Event()
        self.gate.set()
        self.ai = FakeAi(context, kinds)
        self.ai.results['interpret'] = {'code': 'OK', 'intent': 'GRADE'}
        self.ai.results['grade'] = {'code': 'OK', 'detail': SUMMARY, 'results': RESULTS}
        self.manager = make_manager(context, **{
            'use_hybrid': False, 'use_speak': True, 'robot_mode': 'sim', **changes})
        self.scanner = None
        self.client = Client(context, self.manager, self.ai.node)
        self.robot = self.client.node.create_publisher(RobotState, '/assistant/test/robot/state', LATCHED)
        workers = self.manager.logic.worker.workers
        ports = {'interpret': workers['interpret'].interpret, 'speak': workers['say'].say, 'grade': workers['grade'].grade}
        self.client.until(lambda: all(ports[name].client.server_is_ready() for name in kinds))
        if scanner:
            self.open_scanner()
            self.client.until(workers['scan'].ready)

    def open_scanner(self):
        """실제 Waiter를 열고 로봇을 움직이는 scan만 신호를 보내는 함수로 바꾼다."""
        import rclpy
        module = load_waiter()
        self.scanner = rclpy.create_node('page_scan_wait', context=self.context)
        self.events = self.scanner.create_publisher(String, SCAN, 10)

        def scan(page, stage):
            """page_scan.py처럼 진행 신호를 보내고 결과를 반환한다. gate가 열릴 때까지 끝내지 않는다."""
            self.scans.append(page)
            body = dict(page=page, column=1, part='', stamp=0.0, scan_id='20261230_180541', test=False)
            self.events.publish(String(data=json.dumps(dict(event='start', **body))))
            self.gate.wait(20)
            if self.scan_result[0]:
                self.events.publish(String(data=json.dumps(dict(event='end', **body, photos=self.photos))))
            return self.scan_result
        module.scan = scan
        self.waiter = module.Waiter(self.scanner, 'scan')
        self.client.executor.add_node(self.scanner)

    def close_scanner(self):
        """촬영 프로그램을 끈다."""
        if self.scanner:
            self.gate.set()
            self.client.executor.remove_node(self.scanner)
            if self.waiter.work:
                self.waiter.work.join()
            self.scanner.destroy_node()
            self.scanner = None

    def send(self, text='왼쪽 페이지 다 풀었어요'):
        """음성 요청을 내고 작업 ID를 반환한다."""
        self.count += 1
        return submit(self.client, f'g{self.count}', text, 'VOICE').task_id

    def end(self, task):
        """작업이 끝난 상태를 반환한다. 늦게 읽는 말까지 기다린다."""
        state = self.client.reach(task, *ENDS)
        settle(self.client)
        return state

    @property
    def spoken(self):
        """음성 노드가 받은 문장 목록을 반환한다."""
        return [goal.text for goal in self.ai.goals['speak']]

    def close(self):
        """노드를 정리하고 다음 시험에 섞이지 않게 사라진 것까지 확인한다."""
        self.close_scanner()
        for name in list(self.ai.servers):
            self.ai.close(name)
        self.client.node.destroy_publisher(self.robot)
        workers = self.manager.logic.worker.workers
        ports = workers['interpret'].interpret, workers['say'].say, workers['grade'].grade
        self.client.until(lambda: not any(port.servers() for port in ports))
        for topic in (SCAN + '_result', '/assistant/test/robot/state'):
            self.client.gone(topic)
        self.client.close()
        self.ai.node.destroy_node()
        self.manager.destroy_node()


@pytest.fixture
def room(context):
    """설정을 바꿔 Room을 만드는 함수를 반환하고 끝나면 정리한다."""
    opened = []

    def run(**options):
        """Room 하나를 연다."""
        opened.append(Room(context, **options))
        return opened[-1]
    yield run
    for item in opened:
        item.close()


def test_speaks_result(room):
    """물러나라는 말, 기다리라는 말, 결과를 차례로 한 번씩 읽고 두 번째 요청도 새로 찍는지 확인한다."""
    test = room()
    state = test.end(test.send())
    assert (state.phase, state.intent, state.observation_id) == ('SUCCEEDED', 'GRADE', 'left/20261230_180541')
    assert test.spoken == [STEP_ASIDE, GRADE_WAIT, SUMMARY] and test.scans == ['left']
    goal = test.ai.goals['grade'][0]
    assert (goal.observation_id, goal.task_id) == (state.observation_id, state.task_id) and goal.session_id
    assert [(g.problem_number, g.grade_state, g.hint) for g in state.grades] == [
        ('1', 'CORRECT', ''), ('2', 'INCORRECT', '')]
    test.end(test.send('오른쪽 페이지 다 풀었어요'))
    assert test.scans == ['left', 'right'] and test.spoken[3:] == [STEP_ASIDE, GRADE_WAIT, SUMMARY]


def test_says_still_grading(room):
    """채점이 길어지면 결과가 나올 때까지 채점 중이라고 되풀이해 말하고, 결과 뒤에는 말하지 않는지 확인한다."""
    test = room(grade_notice_seconds=0.3)
    test.ai.gates['grade'] = Future(executor=test.client.executor)
    task = test.send()
    test.client.until(lambda: test.spoken.count(GRADE_NOTICE) == 2)
    assert test.spoken == [STEP_ASIDE, GRADE_WAIT, GRADE_NOTICE, GRADE_NOTICE]
    test.ai.gates.pop('grade').set_result(None)
    assert test.end(task).phase == 'SUCCEEDED' and test.spoken[-1] == SUMMARY
    count = len(test.spoken)
    settle(test.client, 12)
    assert len(test.spoken) == count


def test_notice_interval(monkeypatch):
    """채점하는 동안에만 정한 간격으로 말하고, 다른 질문이나 결과는 되풀이하지 않는지 확인한다."""
    said, clock = [], [0.0]
    monkeypatch.setattr('assistant_manager.action_worker.ActionCall', lambda port, goal, done: SimpleNamespace(
        cancel=lambda: None, text=said.append((clock[0], goal.text))))
    speaker = Speaker(SimpleNamespace(now=lambda: clock[0]), True, 30.0)
    state = SimpleNamespace(task_id='t1', intent='GRADE', phase='EXECUTING', prompt_id='', question='', code='', detail='')
    for second in range(200):
        clock[0] = float(second)
        state.phase = 'EXECUTING' if second < 60 else 'GRADING' if second < 135 else 'SUCCEEDED'
        state.detail = SUMMARY if second >= 135 else ''
        speaker.follow(state)
    assert said == [(60, GRADE_WAIT), (90, GRADE_NOTICE), (120, GRADE_NOTICE), (135, SUMMARY)]


def test_moves_after_warning(room):
    """물러나라는 말이 끝나기 전에는 촬영 신호를 보내지 않는지 확인한다."""
    test = room()
    test.ai.gates['speak'] = Future(executor=test.client.executor)
    task = test.send()
    test.client.until(lambda: test.spoken == [STEP_ASIDE])
    settle(test.client)
    assert not test.scans and test.client.states[-1].phase == 'EXECUTING'
    test.ai.gates.pop('speak').set_result(None)
    assert test.end(task).phase == 'SUCCEEDED' and test.scans == ['left']


def test_asks_by_voice(room):
    """어느 쪽인지 모르면 음성으로 묻고 답한 쪽을 찍는지 확인한다."""
    test = room()
    asked = test.client.reach(test.send('다 풀었어요'), 'WAITING_USER')
    assert reply(test.client, asked, 'right') == 'OK'
    assert test.end(asked.task_id).phase == 'SUCCEEDED'
    assert test.scans == ['right'] and test.spoken[0] == asked.question


@pytest.mark.parametrize('scan_result,photos,detail', [
    ((False, '중단: 책을 찾지 못함'), ['a.png'], '책을 찾지 못함'), ((True, '다 훑음'), [], '저장한 사진')])
def test_scan_fails(room, scan_result, photos, detail):
    """촬영에 실패하거나 시늉만 했으면 채점하지 않고 이유를 말하는지 확인한다."""
    test = room()
    test.scan_result, test.photos = scan_result, photos
    state = test.end(test.send())
    assert (state.phase, state.code) == ('FAILED', 'SCAN_FAILED') and detail in state.detail
    assert '찍지 못했어요' in test.spoken[-1] and not test.ai.goals['grade']


@pytest.mark.parametrize('order', ['event first', 'result first'])
def test_signal_order(order):
    """사진 목록과 끝났다는 결과가 어느 순서로 와도 촬영을 성공으로 보는지 확인한다."""
    ended, sent, clock = [], [], SimpleNamespace(nanoseconds=0)
    node = SimpleNamespace(
        resolve_topic_name=lambda name: name, count_publishers=lambda name: 1,
        get_clock=lambda: SimpleNamespace(now=lambda: clock), create_subscription=lambda *_: None,
        create_publisher=lambda *_: SimpleNamespace(
            publish=lambda message: sent.append(message.data), get_subscription_count=lambda: 1))
    worker = ScanWorker(node, 'scan', 5.0, 60.0)
    worker.start('s1', 'scan', None, lambda step, outcome: ended.append((step, outcome)), 'left')
    signals = [(worker.on_event, dict(event='end', page='left', scan_id='20261230_180541', photos=['a'])),
               (worker.on_result, dict(page='left', ok=True, message=''))]
    for call, body in signals if order == 'event first' else signals[::-1]:
        assert not ended
        call(String(data=json.dumps(body)))
        worker.tick()
    assert sent == ['left'] and len(ended) == 1 and ended[0][0] == 's1'
    assert ended[0][1].data == {'observation_id': 'left/20261230_180541'}
    for text in ('깨진 글', '[]', '{"page": "left", "ok": true}'):  # 기다리지 않을 때 온 신호는 무시한다
        worker.on_event(String(data=text))
        worker.on_result(String(data=text))
    assert len(ended) == 1


def test_grade_fails(room):
    """채점하지 못하면 결과를 지어내지 않고 이유를 말하는지 확인한다."""
    test = room()
    test.ai.abort.add('grade')
    test.ai.results['grade'] = {'code': 'PAGE_UNREADABLE', 'detail': '사진에서 문제를 찾지 못했습니다.'}
    state = test.end(test.send())
    assert (state.phase, state.code, list(state.grades)) == ('FAILED', 'PAGE_UNREADABLE', [])
    assert '잘 안 보여요' in test.spoken[-1]


@pytest.mark.parametrize('options,code', [
    ({'scanner': False}, 'ROBOT_NOT_READY'), ({'kinds': ('interpret', 'speak')}, 'SERVER_UNAVAILABLE')])
def test_programs_off(room, options, code):
    """촬영이나 채점 프로그램이 꺼져 있으면 물러나라고 말하지도, 로봇을 움직이지도 않는지 확인한다."""
    test = room(**options)
    state = test.end(test.send())
    assert (state.phase, state.code) == ('FAILED', code)
    assert not test.scans and test.spoken == ['채점할 준비가 안 됐어요. 관리자에게 알려 주세요.']


def test_robot_holding(room):
    """로봇이 물건을 들고 있으면 촬영하지 않고 현장 확인으로 두는지 확인한다."""
    test = room()
    test.robot.publish(RobotState(stamp=test.client.node.get_clock().now().to_msg(), held_object_id='pen-1'))
    test.client.until(lambda: test.manager.logic.items.robot.latest)
    state = test.end(test.send())
    assert (state.phase, state.code) == ('BLOCKED', 'GRIP_UNCERTAIN')
    assert not test.scans and test.spoken == [ROBOT_STOPPED]


@pytest.mark.parametrize('how', ['lost', 'silent'])
def test_scanner_vanishes(room, how):
    """촬영 도중 프로그램이 꺼지거나 결과가 오지 않으면 다음 동작을 막는지 확인한다."""
    test = room(scan_limit_seconds=1.0 if how == 'silent' else 60.0)
    test.gate.clear()
    task = test.send()
    test.client.until(lambda: test.scans)
    if how == 'lost':
        test.scan_result = False, '꺼짐'
        test.waiter.reply = lambda *_: None  # 결과를 보내지 못하고 꺼진다
        test.close_scanner()
    state = test.end(task)
    assert (state.phase, state.code) == ('BLOCKED', 'ROBOT_LOST') and test.spoken[-1] == ROBOT_STOPPED


def test_cancel_during_scan(room):
    """촬영 중 취소하면 촬영이 끝난 뒤 CANCELED가 되고 채점하거나 결과를 말하지 않는지 확인한다."""
    test = room()
    test.gate.clear()
    task = test.send()
    test.client.until(lambda: test.scans)
    assert test.client.call(CancelTask, task_id=task).accepted
    settle(test.client)
    assert test.client.states[-1].phase == 'CANCELING'
    test.gate.set()
    assert test.end(task).phase == 'CANCELED'
    assert test.spoken == [STEP_ASIDE] and not test.ai.goals['grade']


def test_needs_voice(room, context):
    """음성을 끄면 물러나라고 말할 수 없으므로 채점을 연결하지 않는지 확인한다."""
    manager = make_manager(context, use_hybrid=False, robot_mode='sim')
    assert manager.grading is None and 'scan' not in manager.logic.worker.workers
    manager.destroy_node()


@pytest.mark.parametrize('changes,message', [
    ({'robot.sim.scan_topic': 'robot/page_scan'}, 'test/'), ({'scan_limit_seconds': -1.0}, 'scan_limit_seconds'),
    ({'grade_notice_seconds': 0.0}, 'grade_notice_seconds')])
def test_bad_settings(context, changes, message):
    """모의 실행이 실제 촬영 토픽에 연결되는 것을 시작할 때 막는지 확인한다."""
    with pytest.raises(ValueError, match=message):
        make_manager(context, **{'use_hybrid': False, 'use_speak': True, 'robot_mode': 'sim', **changes})


def test_names_match_scanner():
    """설정한 토픽 이름이 로봇 담당의 촬영 프로그램에 적힌 이름과 같은지 확인한다."""
    values = {p.name: p.value for p in read_parameters('manager.yaml')}
    topic = '/assistant/' + values['robot.real.scan_topic']
    names = {name: re.search(rf"^{name} = '(.+)'", (SCRIPTS / file).read_text(), re.M)[1] for name, file in (
        ('TOPIC', 'page_scan.py'), ('REQUEST', 'page_scan_wait.py'), ('RESULT', 'page_scan_wait.py'))}
    assert names == {'TOPIC': topic, 'REQUEST': topic + '_request', 'RESULT': topic + '_result'}
    assert values['robot.sim.scan_topic'] == 'test/' + values['robot.real.scan_topic']
