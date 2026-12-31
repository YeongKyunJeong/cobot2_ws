"""음성·로봇 연동을 모의 로봇 서버와 연결해 검사한다. 장비, 카메라, 마이크를 사용하지 않는다."""
import threading
import time
from types import SimpleNamespace

import pytest
from assistant_interfaces.srv import CancelTask, RecoverTask
from assistant_robot.robot_runner import Result
from assistant_robot.robot_server import RobotServer
from rclpy.executors import MultiThreadedExecutor
from rclpy.parameter import Parameter
from support import Client, launched, make_manager, read_parameters, settle, submit
from test_hybrid import FakeAi

ENDS = 'SUCCEEDED', 'FAILED', 'CANCELED', 'BLOCKED'
TOPIC = '/assistant/test/robot/state'
FETCH_BOOK = 'math_book', 'bookshelf', 'desk_book'
FETCH_PEN = 'pen', 'pencil_cup', 'desk_pen'
FETCH_ERASER = 'eraser', 'eraser_tray', 'desk_eraser'
RETURN_PEN, RETURN_ERASER = (
    (name, desk, home) for name, home, desk in (FETCH_PEN, FETCH_ERASER))


class Room:
    """작업 관리자, 시험용 AI, 모의 로봇 서버를 묶은 객체. 로봇 서버는 별도 스레드에서 돈다."""

    def __init__(self, context, control='vision', speak=False, robot=True, **changes):
        """control은 제어 방식, changes는 바꿀 작업 관리자 설정이다."""
        self.context, self.control, self.count = context, control, 0
        self.server = None
        self.ai = FakeAi(context, ['interpret', *(['speak'] if speak else [])])
        self.manager = make_manager(context, **{
            'use_hybrid': False, 'use_speak': speak, 'robot_mode': 'sim', **changes})
        self.client = Client(context, self.manager, self.ai.node)
        ports = [self.manager.watched[0].interpret] + (
            [self.manager.speaker.port] if speak else [])
        self.client.until(lambda: all(port.client.server_is_ready() for port in ports))
        if robot:
            self.open()

    def open(self):
        """모의 로봇 서버를 열고 작업 관리자가 상태를 받을 때까지 기다린다."""
        path = '../../assistant_robot/config/robot_server.yaml'
        self.server = RobotServer(
            namespace='assistant', context=self.context,
            parameter_overrides=read_parameters(path, **{
                'control_mode': self.control, 'publish_seconds': 0.05,
                'sim.step_seconds': 0.02}) + [Parameter('robot_mode', value='sim')])
        self.executor = MultiThreadedExecutor(4, context=self.context)
        self.executor.add_node(self.server)
        self.thread = threading.Thread(target=self.executor.spin, daemon=True)
        self.thread.start()
        worker = self.worker
        self.client.until(lambda: worker.execute.client.server_is_ready() and worker.robot.latest)

    @property
    def worker(self):
        """작업 관리자의 로봇 동작 실행기를 반환한다."""
        return self.manager.logic.worker.workers['move']

    @property
    def jobs(self):
        """모의 실행부가 실제로 시작한 (품목, 출발, 도착) 목록을 반환한다."""
        return [(job.class_id, job.source, job.destination) for job in self.server.runner.jobs]

    @property
    def places(self):
        """세션에 기록된 품목별 마지막 위치를 반환한다."""
        return {r.item: r.place for r in self.manager.items.records.values()}

    def sim(self, **settings):
        """모의 실행부의 설정을 바꾼다."""
        self.server.runner.settings.update(settings)

    def send(self, intent, *items, text=''):
        """해석 결과를 정해 음성 요청을 내고 작업 ID를 반환한다."""
        self.count += 1
        self.ai.results['interpret'] = {'code': 'OK', 'intent': intent, 'class_ids': list(items)}
        return submit(self.client, f'v{self.count}', text or f'요청 {self.count}', 'VOICE').task_id

    def ask(self, intent, *items, phase='SUCCEEDED', code=None, text=''):
        """요청이 끝날 때까지 기다려 종료 상태를 확인하고 반환한다."""
        state = self.client.reach(self.send(intent, *items, text=text), *ENDS)
        assert state.phase == phase, state
        assert code is None or state.code == code, state
        return state

    def cancel_at(self, stage, intent, *items):
        """요청이 stage에 들어갔을 때 취소하고 종료 상태를 반환한다."""
        task = self.send(intent, *items)
        self.client.until(lambda: self.client.states[-1].stage == stage)
        assert self.client.call(CancelTask, task_id=task).accepted
        return self.client.reach(task, *ENDS)

    def stop_server(self):
        """모의 로봇 서버를 끈다. 이미 껐으면 넘어간다."""
        if self.server:
            self.executor.shutdown()
            self.thread.join()
            self.server.server.destroy()
            self.server.destroy_node()
            self.server = None

    def close(self):
        """노드를 정리하고 다음 시험에 섞이지 않게 사라진 것까지 확인한다."""
        self.stop_server()
        for name in list(self.ai.servers):
            self.ai.close(name)
        ports = [self.manager.watched[0].interpret]
        if self.manager.items:
            ports.append(self.worker.execute)
        self.client.until(lambda: not any(port.servers() for port in ports))
        self.client.gone(TOPIC)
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


@pytest.mark.parametrize('control', ['vision', 'grasp'])
def test_fetch_and_return(room, control):
    """두 방식 모두 같은 목표를 품목마다 한 번 받고, 선택 반납과 전체 정리가 이어지는지 확인한다."""
    test = room(control=control)
    goals = []
    refuse = test.server.refuse
    test.server.refuse = lambda goal: goals.append(goal) or refuse(goal)
    first = test.ask('FETCH', 'pen', 'eraser')
    assert list(first.completed_ids) == ['pen', 'eraser'] and not first.current_object_id
    assert test.jobs == [FETCH_PEN, FETCH_ERASER] and test.server.runner.mode == control
    assert [goal.operation for goal in goals] == ['FETCH_ITEM'] * 2
    assert all(goal.task_id == first.task_id and goal.object_id and not goal.observation_id
               and not goal.board_lines and not goal.grasp_pose.header.frame_id for goal in goals)
    assert len({goal.step_id for goal in goals}) == 2
    shown = [s.stage for s in test.client.states if s.current_object_id == 'pen']
    stages = ['OBSERVING', 'GRASPING', 'MOVING', 'PLACING', 'VERIFYING', 'RETREATING']
    assert [name for name in dict.fromkeys(shown) if name in stages] == stages

    again = test.ask('FETCH', 'pen')
    assert '이미 가져왔습니다' in again.detail and list(again.completed_ids) == ['pen']
    back = test.ask('RETURN', 'pen')
    assert back.session_id == first.session_id and list(back.completed_ids) == ['pen']
    assert goals[2].operation == 'RETURN_ITEM' and goals[2].object_id == goals[0].object_id
    assert '이미 정리했습니다' in test.ask('RETURN', 'pen').detail  # 다시 보러 가지만 책상에 없다
    last = test.ask('CLEANUP')
    assert last.session_id == first.session_id and list(last.completed_ids) == ['pen', 'eraser']
    assert '찾지 못' not in last.detail  # 로봇이 돌려놓은 펜이 책상에 없으면 제자리에 있는 것이다
    assert test.jobs == [FETCH_PEN, FETCH_ERASER, RETURN_PEN, RETURN_PEN, RETURN_PEN, RETURN_ERASER]
    assert not test.places


def put(test, **places):
    """사람이 손으로 물건을 옮긴 것처럼 모의 로봇이 보는 자리만 바꾼다. 작업 관리자의 기록은 그대로다."""
    test.server.runner.places.update(places)


@pytest.mark.parametrize('control', ['vision', 'grasp'])
def test_return_without_record(room, control):
    """사람이 꺼낸 물건도 하나씩, 또는 한꺼번에 찾아 돌려놓고 책은 전처럼 거절하는지 확인한다."""
    test = room(control=control)
    put(test, pen='desk_pen', eraser='desk_eraser')
    assert list(test.ask('RETURN', 'pen').completed_ids) == ['pen']
    assert test.places == {'pen': 'pencil_cup'}
    state = test.ask('CLEANUP')
    assert list(state.completed_ids) == ['pen', 'eraser'] and not state.unresolved_ids and not test.places
    assert test.jobs == [RETURN_PEN, RETURN_PEN, RETURN_ERASER]
    test.ask('RETURN', 'math_book', phase='FAILED', code='NO_RECORD')
    assert len(test.jobs) == 3


def test_return_again_by_hand(room):
    """로봇이 돌려놓은 펜을 사람이 다시 꺼내면, 이름을 말한 정리는 다시 찾아 돌려놓는지 확인한다."""
    test = room()
    test.ask('FETCH', 'pen')
    test.ask('RETURN', 'pen')
    put(test, pen='desk_pen')
    state = test.ask('RETURN', 'pen')
    assert '이미' not in state.detail and test.jobs == [FETCH_PEN, RETURN_PEN, RETURN_PEN]


def test_cleanup_ignores_records(room):
    """로봇이 이미 돌려놓은 물건을 사람이 다시 꺼내도 전체 정리가 찾아 놓고, 모두 제자리면 옮기지 않는지 본다."""
    test = room()
    test.ask('FETCH', 'pen', 'eraser')
    test.ask('RETURN', 'pen', 'eraser')
    put(test, pen='desk_pen', eraser='desk_eraser')
    state = test.ask('CLEANUP')
    assert list(state.completed_ids) == ['pen', 'eraser'] and '이미' not in state.detail
    assert test.jobs[4:] == [RETURN_PEN, RETURN_ERASER]
    places = test.server.runner.places
    assert (places['pen'], places['eraser']) == ('pencil_cup', 'eraser_tray')
    test.ask('FETCH', 'pen', 'eraser')
    test.ask('RETURN', 'pen', 'eraser')
    assert test.ask('CLEANUP').detail == '이미 정리했습니다.'


def test_nothing_on_desk(room):
    """책상에 없는 물건을 하나만 말하면 실패, 이미 제자리면 완료, 전체 정리면 넘어가고 알리는지 확인한다."""
    test = room()
    state = test.ask('RETURN', 'pen', phase='FAILED', code='NOT_FOUND')
    assert list(state.unresolved_ids) == ['pen'] and not test.places
    state = test.ask('RETURN', 'eraser')
    assert (state.detail, list(state.completed_ids)) == ('이미 정리했습니다.', ['eraser'])
    assert not test.places  # 로봇이 옮기지 않은 물건은 기록하지 않는다
    state = test.ask('CLEANUP')
    assert state.detail == '펜은 찾지 못해 넘어갔습니다.'
    assert (list(state.completed_ids), list(state.unresolved_ids)) == (['eraser'], [])
    test.sim(fault='not_found')
    state = test.ask('CLEANUP')
    assert state.detail == '정리할 물건을 찾지 못했습니다.'
    assert not state.completed_ids and not state.unresolved_ids


def test_cleanup_skips_only_missing(room):
    """가져다준 펜을 사람이 꽂아 두었으면 넘어가 지우개를 정리하고, 다른 실패와 보류는 넘어가지 않는지 본다."""
    test = room()
    test.ask('FETCH', 'pen', 'eraser')
    put(test, pen='pencil_cup')
    state = test.ask('CLEANUP')
    assert list(state.completed_ids) == ['eraser'] and '펜은 찾지 못해' in state.detail
    for fault, phase, code in (('dropped', 'FAILED', 'PLAN_FAILED'), ('stop_unknown', 'BLOCKED', 'STOP_UNCONFIRMED')):
        put(test, pen='desk_pen', eraser='desk_eraser')
        test.sim(fault=fault)
        count = len(test.jobs)
        state = test.ask('CLEANUP', phase=phase, code=code)
        assert len(test.jobs) == count + 1 and not state.completed_ids


def test_cancel_before_skip(room):
    """못 찾은 물건을 보는 중에 취소하면 다음 물건으로 넘어가지 않고 취소로 끝나는지 확인한다."""
    test = room()
    act = test.server.runner.act

    def missing(job, on_stage, canceled):
        """취소가 들어온 뒤에도 못 찾았다고 끝낸다."""
        result = act(job, on_stage, lambda: False)
        return result
    test.server.runner.act = missing
    test.sim(step_seconds=0.3)
    state = test.cancel_at('OBSERVING', 'CLEANUP')
    assert state.phase == 'CANCELED' and test.jobs == [RETURN_PEN], state


def test_fetch_again(room):
    """이미 가져온 펜을 다시 달라고 하면 기록과 상관없이 가지러 가고, 책상에 남아 있으면 완료로 두는지 본다."""
    test = room()
    test.ask('FETCH', 'pen', 'eraser')
    put(test, pen='pencil_cup')
    assert test.ask('FETCH', 'pen').detail == '이미 가져왔습니다.' and len(test.jobs) == 2
    state = test.ask('FETCH', 'pen', text='펜 다시 가져다줘')
    assert test.jobs[2:] == [FETCH_PEN] and '이미' not in state.detail
    state = test.ask('FETCH', 'eraser', text='지우개 또 주세요')
    assert test.jobs[3:] == [FETCH_ERASER] and state.detail == '이미 가져왔습니다.'
    assert test.places == {'pen': 'desk_pen', 'eraser': 'desk_eraser'}


def test_book_return_is_left(room):
    """책 반납은 로봇에 보내지 않고, 전체 정리는 책을 빼고 필기구만 돌려놓은 뒤 세션을 닫는지 확인한다."""
    test = room()
    session = test.ask('FETCH', 'math_book').session_id
    assert test.jobs == [FETCH_BOOK]
    state = test.ask('RETURN', 'math_book', phase='FAILED', code='NOT_IMPLEMENTED')
    assert '수학책 반납은 아직 지원하지 않습니다' in state.detail
    assert list(state.unresolved_ids) == ['math_book'] and test.jobs == [FETCH_BOOK]
    test.ask('FETCH', 'pen', 'eraser')
    state = test.ask('RETURN', 'math_book', 'pen', phase='FAILED', code='NOT_IMPLEMENTED')
    assert (list(state.completed_ids), list(state.unresolved_ids)) == (['pen'], ['math_book'])
    assert test.places['math_book'] == 'desk_book'
    state = test.ask('CLEANUP')
    assert (list(state.completed_ids), list(state.unresolved_ids)) == (['pen', 'eraser'], [])
    assert state.session_id == session and not test.places
    assert test.jobs[1:] == [FETCH_PEN, FETCH_ERASER, RETURN_PEN, RETURN_PEN, RETURN_ERASER]
    assert test.ask('FETCH', 'pen').session_id != session


@pytest.mark.parametrize('fetched', [(), ('eraser', 'pen'), ('eraser',), ('math_book', 'eraser', 'pen')])
def test_cleanup_order(room, fetched):
    """전체 정리는 가져온 순서나 책을 가져왔는지와 상관없이 펜, 지우개 순서로 하는지 확인한다."""
    test = room()
    for name in fetched:
        test.ask('FETCH', name)
    put(test, **{name: place for name, place in (('pen', 'desk_pen'), ('eraser', 'desk_eraser')) if name not in fetched})
    count = len(test.jobs)
    assert list(test.ask('CLEANUP').completed_ids) == ['pen', 'eraser']
    assert test.jobs[count:] == [RETURN_PEN, RETURN_ERASER]


def test_no_motion_for_bad_requests(room):
    """빈 품목, 모르는 품목, 기록 없는 책 정리, 연결되지 않은 의도는 로봇을 움직이지 않는지 확인한다."""
    test = room()
    test.ask('FETCH', phase='FAILED', code='INVALID_ITEMS')
    test.ask('FETCH', 'pen', 'board_eraser', phase='FAILED', code='INVALID_ITEMS')
    test.ask('RETURN', 'pen', 'math_book', phase='FAILED', code='NO_RECORD')
    test.ask('SOLVE', phase='FAILED', code='NOT_IMPLEMENTED')
    test.ask('UNKNOWN', phase='FAILED', code='NOT_FOUND')
    assert not test.jobs


@pytest.mark.parametrize('fault,phase,code,place', [
    ('not_found', 'FAILED', 'NOT_FOUND', None), ('dropped', 'FAILED', 'PLAN_FAILED', ''),
    ('verify', 'FAILED', 'VERIFY_FAILED', ''),
    ('grip_unknown', 'BLOCKED', 'GRIP_UNCERTAIN', ''),
    ('stop_unknown', 'BLOCKED', 'STOP_UNCONFIRMED', ''),
    ('protective_stop', 'BLOCKED', 'SAFETY_STOP', ''),
    ('disconnect', 'BLOCKED', 'DRIVER_LOST', '')])
def test_faults(room, fault, phase, code, place):
    """두 번째 품목의 문제마다 종료 상태, 남은 품목, 위치 기록이 맞고 뒤 품목을 시작하지 않는지 본다."""
    test = room()
    test.sim(fault=fault, fault_class='eraser')
    state = test.ask('FETCH', 'pen', 'eraser', 'math_book', phase=phase, code=code)
    assert list(state.completed_ids) == ['pen']
    assert list(state.unresolved_ids) == ['eraser', 'math_book']
    assert test.jobs == [FETCH_PEN, FETCH_ERASER] and test.places.get('eraser') == place
    if phase == 'BLOCKED':
        assert submit(test.client, 'next', '펜 주세요').code == 'BUSY'
    elif place == '':  # 책상에 내려놓은 물건은 기록이 미확인이어도 정리할 수 있다
        test.sim(fault='none')
        assert list(test.ask('CLEANUP').completed_ids) == ['pen', 'eraser']
        assert test.jobs[2:] == [RETURN_PEN, RETURN_ERASER]


@pytest.mark.parametrize('stage,place', [('OBSERVING', None), ('MOVING', '')])
def test_cancel(room, stage, place):
    """집기 전 취소는 기록을 남기지 않고, 집은 뒤 취소는 위치 미확인으로 남겨 정리하게 하는지 본다."""
    test = room()
    test.sim(step_seconds=0.15)
    state = test.cancel_at(stage, 'FETCH', 'pen', 'eraser')
    assert state.phase == 'CANCELED' and list(state.unresolved_ids) == ['pen', 'eraser']
    assert test.jobs == [FETCH_PEN] and test.places.get('pen') == place
    if place == '':
        assert list(test.ask('CLEANUP').completed_ids) == ['pen', 'eraser']  # 지우개는 이미 제자리다


def test_cancel_refused(room):
    """취소를 거절한 로봇이 끝까지 옮기면 작업은 CANCELED여도 옮긴 위치를 기록하는지 확인한다."""
    test = room()
    test.sim(fault='refuse_cancel', step_seconds=0.1)
    state = test.cancel_at('GRASPING', 'FETCH', 'pen', 'eraser')
    assert state.phase == 'CANCELED' and list(state.completed_ids) == ['pen']
    assert test.jobs == [FETCH_PEN] and test.places == {'pen': 'desk_pen'}


def test_state_stops(room):
    """발행자는 남았는데 상태가 멈추면 동작 중에는 BLOCKED, 시작 전에는 보내지 않는지 확인한다."""
    test = room()
    test.sim(step_seconds=0.5)
    publish, test.server.publish = test.server.publish, lambda: None
    for timer in test.server.timers:
        timer.cancel()
    time.sleep(0.6)
    settle(test.client)
    test.ask('FETCH', 'pen', phase='FAILED', code='ROBOT_NOT_READY')
    assert not test.jobs
    publish()
    task = test.send('FETCH', 'pen')
    state = test.client.reach(task, *ENDS)
    assert (state.phase, state.code) == ('BLOCKED', 'ROBOT_LOST')
    test.client.until(lambda: not test.server.busy)
    settle(test.client)
    assert test.client.states[-1].phase == 'BLOCKED'  # 늦은 성공이 상태를 바꾸지 않는다


WRONG_ENDS = [
    {'task_id': 'other'}, {'driver_connected': False, 'state': 'OFFLINE', 'can_execute': False},
    {'motion_inhibited': True, 'state': 'ERROR', 'can_execute': False}]


def change_last_state(test, change):
    """서버의 결과는 그대로 두고 동작이 끝난 뒤 나가는 상태 토픽만 change(message, send)로 바꾼다."""
    send = test.server.publisher.publish

    def publish(message):
        """동작 중에는 그대로, 끝난 뒤에는 바꾼 상태를 보낸다."""
        if test.server.busy or not test.jobs:
            send(message)
        else:
            change(message, send)
    test.server.publisher = SimpleNamespace(publish=publish)


@pytest.mark.parametrize('wrong', WRONG_ENDS)
def test_false_success_is_blocked(room, wrong):
    """서버가 잘못된 성공을 보내도 최종 상태가 다르면 완료로 두지 않고 다음 품목도 보내지 않는지 본다."""
    test = room()

    def change(message, send):
        """최종 상태의 일부만 다른 값으로 바꾼다."""
        for name, value in wrong.items():
            setattr(message, name, value)
        send(message)
    change_last_state(test, change)
    state = test.ask('FETCH', 'pen', 'eraser', phase='BLOCKED', code='STOP_UNCONFIRMED')
    assert not state.completed_ids and list(state.unresolved_ids) == ['pen', 'eraser']
    assert test.jobs == [FETCH_PEN] and test.places == {'pen': ''}


@pytest.mark.parametrize('wrong,phase,code', [
    ({'driver_connected': False}, 'BLOCKED', 'DRIVER_LOST'),
    ({'motion_inhibited': True, 'detail': '차단 시험'}, 'FAILED', 'MOTION_INHIBITED')])
def test_device_changes_at_the_end(room, wrong, phase, code):
    """이송 직후 장비 상태가 나빠지면 서버와 관리자 모두 성공으로 두지 않는지 확인한다."""
    test = room()
    run = test.server.runner.run

    def change_after(*args):
        """모의 이송을 마치고 최종 상태를 읽기 직전에 장비 상태를 바꾼다."""
        result = run(*args)
        test.server.runner.set(**wrong)
        return result
    test.server.runner.run = change_after
    state = test.ask('FETCH', 'pen', 'eraser', phase=phase, code=code)
    assert not state.completed_ids and test.jobs == [FETCH_PEN]
    assert wrong.get('detail', '') in state.detail


def test_state_after_result(room):
    """최종 상태가 결과보다 늦게 와도 정해진 시간 안이면 정상으로 끝나는지 확인한다."""
    test = room()
    change_last_state(test, lambda message, send: threading.Timer(0.2, send, [message]).start())
    assert list(test.ask('FETCH', 'pen', 'eraser').completed_ids) == ['pen', 'eraser']


def test_server_lost_and_restarted(room):
    """동작 중 서버가 사라지면 BLOCKED가 되고, 다시 켜도 이전 목표를 실행하지 않는지 확인한다."""
    test = room()
    test.sim(step_seconds=0.3)
    task = test.send('FETCH', 'pen')
    test.client.until(lambda: test.client.states[-1].stage == 'GRASPING')
    test.stop_server()
    assert test.client.reach(task, *ENDS).phase == 'BLOCKED'
    test.open()
    settle(test.client)
    assert not test.jobs


def test_no_server(room):
    """로봇 서버가 없으면 기다린 뒤 실패로 끝내는지 확인한다."""
    test = room(robot=False)
    test.ask('FETCH', 'pen', phase='FAILED', code='SERVER_UNAVAILABLE')


def test_off(room):
    """off는 해석까지만 하고 물품 요청을 NOT_IMPLEMENTED로 끝내는지 확인한다."""
    test = room(robot=False, robot_mode='off')
    state = test.ask('FETCH', 'pen', phase='FAILED', code='NOT_IMPLEMENTED')
    assert state.intent == 'FETCH' and test.manager.items is None


def test_speaks_failure_once(room):
    """물품 작업의 실패와 보류, 옮기지 않고 끝난 이유만 한 번씩 읽고, 옮긴 성공은 읽지 않는지 확인한다."""
    test = room(speak=True)
    test.ask('FETCH', 'math_book')
    test.ask('RETURN', 'math_book', phase='FAILED')
    settle(test.client)
    spoken = test.ai.goals['speak']
    assert [goal.text for goal in spoken] == ['수학책 반납은 아직 지원하지 않습니다.']
    for intent, items, word in (('FETCH', ['math_book'], '이미 가져왔어요'), ('RETURN', ['eraser'], '이미 제자리')):
        test.ask(intent, *items)
        settle(test.client)
        assert word in spoken.pop().text and len(spoken) == 1
    test.sim(fault='protective_stop')
    test.ask('FETCH', 'pen', phase='BLOCKED')
    settle(test.client)
    assert len(spoken) == 2 and '관리자' in spoken[1].text


@pytest.mark.parametrize('changes,message', [
    ({'robot_mode': 'fast'}, 'robot_mode는'), ({'use_mock': True}, '함께 켤 수 없'),
    ({'use_book_test': True}, '함께 켤 수 없'),
    ({'robot.sim.execute_action': 'robot/execute'}, 'test/'),
    ({'robot_mode': 'real', 'robot.real.state_topic': 'test/robot/state'}, 'test/'),
    ({'return_items': ['ruler']}, 'ruler')])
def test_bad_settings(context, changes, message):
    """충돌하는 모드와 섞인 접속 이름을 시작할 때 막는지 확인한다."""
    with pytest.raises(ValueError, match=message):
        make_manager(context, **{'use_hybrid': False, 'robot_mode': 'sim', **changes})


def test_names_match_server():
    """작업 관리자와 로봇 서버 설정의 접속 이름, 구역, 반납 품목이 같은지 확인한다."""
    ours = {p.name: p.value for p in read_parameters('manager.yaml')}
    theirs = {p.name: p.value for p in read_parameters(
        '../../assistant_robot/config/robot_server.yaml')}
    for mode in ('sim', 'real'):
        for name in ('execute_action', 'state_topic'):
            assert ours[f'robot.{mode}.{name}'] == theirs[f'names.{mode}.{name}']
    for item in ('math_book', 'pen', 'eraser'):
        assert ours[f'items.{item}.robot_id'] == item
        assert ours[f'items.{item}.search_zone'] == theirs[f'items.{item}.home']
        assert ours[f'items.{item}.destination'] == theirs[f'items.{item}.desk']
    assert all(ours['return_items'] == theirs[f'sim.{mode}.return'] for mode in ('vision', 'grasp'))


@pytest.mark.parametrize('control', ['vision', 'grasp'])
def test_launched_sim(context, control):
    """설치된 launch로 실제 AI 해석과 모의 로봇을 이어 문장대로 움직이는지 확인한다."""
    with launched('assistant_manager', 'voice_robot.launch.py', 'robot_mode:=sim',
                  f'control_mode:={control}'):
        client = Client(context)
        for text, phase, done, left in (
                ('수학책 주세요', 'SUCCEEDED', ['math_book'], []),
                ('펜과 지우개 주세요', 'SUCCEEDED', ['pen', 'eraser'], []),
                ('펜 정리해 주세요', 'SUCCEEDED', ['pen'], []),
                ('다 정리해 주세요', 'SUCCEEDED', ['pen', 'eraser'], [])):
            state = client.reach(submit(client, text, text, 'VOICE').task_id, *ENDS)
            assert (state.phase, list(state.completed_ids), list(state.unresolved_ids)) == (
                phase, done, left), state
    finish(client)


def test_launched_real_is_not_ready(context):
    """Enter를 받을 수 없는 launch의 real은 장비에 접근하지 않고 준비되지 않은 이유를 알리는지 확인한다."""
    with launched('assistant_manager', 'voice_robot.launch.py', 'robot_mode:=real',
                  'control_mode:=vision'):
        client = Client(context)
        state = client.reach(submit(client, 'a', '펜 주세요', 'VOICE').task_id, *ENDS)
        assert (state.phase, state.code) == ('FAILED', 'ROBOT_NOT_READY')
        assert '실행할 파일이 없습니다' in state.detail or '터미널이 없습니다' in state.detail
    finish(client)


def finish(client):
    """launch로 띄운 노드가 통신에서 사라질 때까지 기다린 뒤 정리한다."""
    for topic in ('/assistant/task/state', TOPIC, '/assistant/robot/state',
                  '/assistant/ai/interpret/_action/status', '/assistant/ai/solve/_action/status'):
        client.gone(topic)
    client.close()


@pytest.mark.parametrize('arguments,changes', [
    (['control_mode:=vision'], {'ROS_DOMAIN_ID': '50'}),
    (['control_mode:=vision'], {'ROS_AUTOMATIC_DISCOVERY_RANGE': 'SUBNET'}),
    ([], {}), (['control_mode:=both'], {}), (['robot_mode:=fast', 'control_mode:=vision'], {})])
def test_launch_refuses(context, monkeypatch, capfd, arguments, changes):
    """팀 도메인의 sim, 빠지거나 틀린 모드에서는 어떤 노드도 띄우지 않고 끝나는지 확인한다."""
    for name, value in changes.items():
        monkeypatch.setenv(name, value)
    with launched('assistant_manager', 'voice_robot.launch.py', *arguments) as process:
        assert process.wait(20)
    output = ''.join(capfd.readouterr())
    assert 'process started' not in output and ('control_mode' in output or 'robot_mode' in output
                                                or 'sim은' in output)


def recover(test, task):
    """관리자 화면처럼 복구를 요청하고 응답을 반환한다."""
    return test.client.call(RecoverTask, task_id=task)


def test_recover(room):
    """보류한 작업만 한 번 복구하고, 원인과 세션을 남긴 채 끝낸 뒤 새 요청을 받는지 확인한다."""
    test = room()
    assert recover(test, '').code == 'NOT_BLOCKED'
    test.sim(fault='grip_unknown')
    blocked = test.ask('FETCH', 'pen', 'eraser', phase='BLOCKED', code='GRIP_UNCERTAIN')
    cause, session = blocked.detail, blocked.session_id
    assert recover(test, 'other').code == 'NOT_BLOCKED'
    test.sim(step_seconds=0.3)
    count = len(test.client.states)
    assert recover(test, blocked.task_id).accepted
    assert recover(test, blocked.task_id).code == 'RECOVERING'
    assert not test.client.call(CancelTask, task_id=blocked.task_id).accepted
    state = test.client.reach(blocked.task_id, 'FAILED')
    assert (state.stage, state.code, state.detail) == ('RECOVERED', 'GRIP_UNCERTAIN', cause)
    assert list(state.unresolved_ids) == ['pen', 'eraser'] and state.session_id == session
    seen = [item for item in test.client.states[count:-1] if item.phase == 'BLOCKED']
    assert list(dict.fromkeys(item.stage for item in seen if item.stage)) == [
        'RECOVER_OPEN', 'RECOVER_HOME']
    assert [job.operation for job in test.server.runner.jobs] == ['FETCH_ITEM', 'RECOVER']
    assert recover(test, blocked.task_id).code == 'NOT_BLOCKED'
    test.sim(fault='none', step_seconds=0.02)
    assert test.ask('FETCH', 'pen').session_id == session


def test_recover_fails(room, monkeypatch):
    """복구하지 못하면 이유를 알리고 보류를 지키며, 스스로 다시 하지 않는지 확인한다."""
    test = room()
    test.sim(fault='grip_unknown')
    blocked = test.ask('FETCH', 'pen', phase='BLOCKED')
    runner = test.server.runner
    act, calls = runner.act, []

    def broken(job, *_):
        """그리퍼를 열지 못한 것을 흉내 낸다."""
        calls.append(job.operation)
        return Result('GRIP_UNCERTAIN', '열리지 않음')
    monkeypatch.setattr(runner, 'act', broken)
    assert recover(test, blocked.task_id).accepted
    test.client.until(lambda: test.client.states[-1].code == 'RECOVERY_FAILED')
    settle(test.client)
    state = test.client.states[-1]
    assert (state.phase, state.stage) == ('BLOCKED', '') and '열리지 않음' in state.detail
    assert calls == ['RECOVER'] and list(state.unresolved_ids) == ['pen']
    monkeypatch.setattr(runner, 'act', act)
    assert recover(test, blocked.task_id).accepted  # 관리자가 다시 누르면 처음 원인으로 끝난다
    assert test.client.reach(blocked.task_id, 'FAILED').code == 'GRIP_UNCERTAIN'


@pytest.mark.parametrize('fault', ['protective_stop', 'disconnect', 'stop_unknown'])
def test_recover_refused(room, fault):
    """안전 정지, 연결 끊김, 정지 미확인이면 로봇에 복구를 보내지 않는지 확인한다."""
    test = room()
    test.sim(fault=fault)
    blocked = test.ask('FETCH', 'pen', phase='BLOCKED')
    settle(test.client)
    answer = recover(test, blocked.task_id)
    assert (answer.accepted, answer.code) == (False, 'NOT_READY') and answer.detail
    assert len(test.server.runner.jobs) == 1
