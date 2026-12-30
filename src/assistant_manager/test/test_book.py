"""물품 준비·가져오기·정리를 모의 비전·로봇 서버와 연결해 검사한다. 장비를 사용하지 않는다."""
from collections import Counter

import pytest
from assistant_interfaces.msg import RobotState
from assistant_interfaces.srv import CancelTask
from rclpy.action import GoalResponse
from rclpy.parameter import Parameter
from rclpy.task import Future
from support import (Client, launched, launched_manager, make_manager, read_parameters, reply,
                     settle, submit)
from test_hybrid import FakeAi

from assistant_manager.book_test_node import BookTest
from assistant_manager.robot_worker import RobotMonitor

BOOK, TIDY = '수학책 주세요', '정리해 주세요'
SAFE = 'SUCCEEDED', 'FAILED', 'CANCELED', 'BLOCKED'


class Table:
    """작업 관리자, 모의 책상, 요청용 노드를 묶어 시험 순서를 짧게 쓰게 하는 객체."""

    def __init__(self, context, server=True, fetches=None, ai=False, **changes):
        """fetches는 {요청문: 모의 FETCH 결과 항목}, changes는 바꿀 작업 관리자 설정이다.

        ai가 True면 모의 해석 대신 시험용 해석 액션 서버(self.ai)에 연결한다.
        """
        requests = {f'mock.requests.x{i}.{key}': value
                    for i, (text, fields) in enumerate((fetches or {}).items())
                    for key, value in {'text': text, 'intent': 'FETCH', **fields}.items()}
        self.context, self.count = context, 0
        self.manager = make_manager(context, use_mock=not ai, use_hybrid=ai,
                                    use_book_test=True, **requests, **changes)
        self.world = None
        self.ai = FakeAi(context, ['interpret']) if ai else None
        self.client = Client(context, self.manager, *([self.ai.node] if ai else []))
        if ai:
            port = self.manager.watched[0].interpret
            self.client.until(port.client.server_is_ready)
        if server:
            self.open()

    def open(self):
        """모의 책상을 열고 연결될 때까지 기다린다."""
        self.world = BookTest(
            namespace='assistant', context=self.context,
            parameter_overrides=read_parameters('manager.yaml') + read_parameters(
                'book_test.yaml', publish_seconds=0.05, step_seconds=0.01, release_seconds=0.0))
        self.client.executor.add_node(self.world)
        worker = self.worker
        self.client.until(lambda: worker.observe.client.server_is_ready()
                          and worker.execute.client.server_is_ready() and worker.robot.latest)

    @property
    def worker(self):
        """작업 관리자의 물품 실행기를 반환한다."""
        return self.manager.logic.worker.workers['move']

    @property
    def records(self):
        """작업 관리자가 기억한 물체별 원래 칸을 반환한다."""
        return {key: item.origin for key, item in self.manager.items.records.items()}

    @property
    def zones(self):
        """모의 책상의 물체별 현재 칸을 반환한다."""
        return {key: item['zone'] for key, item in self.world.objects.items()}

    def moves(self, start=0):
        """받은 이송 목표를 (물체, 출발, 도착) 목록으로 반환한다."""
        return [(goal.object_id, goal.zone_id, goal.destination_id)
                for goal in self.world.goals[start:] if goal.operation == 'TRANSFER']

    def send(self, text):
        """새 요청을 내고 작업 ID를 반환한다."""
        self.count += 1
        return submit(self.client, f'r{self.count}', text).task_id

    def finish(self, text, phase='SUCCEEDED', code=None):
        """요청이 끝날 때까지 기다려 종료 상태를 확인하고 반환한다."""
        state = self.client.reach(self.send(text), *SAFE)
        assert state.phase == phase, state
        assert code is None or state.code == code, state
        return state

    def cancel(self, task_id):
        """취소를 요청하고 접수 여부를 반환한다."""
        return self.client.call(CancelTask, task_id=task_id).accepted

    def stop(self, name):
        """모의 액션 서버 하나를 종료한다. 이미 종료했으면 넘어간다."""
        server = getattr(self.world, name)
        if server:
            server.destroy()
            setattr(self.world, name, None)

    def close(self):
        """노드를 정리하고 다음 시험에 섞이지 않게 사라진 것까지 확인한다."""
        if self.world:
            self.client.executor.remove_node(self.world)
            for name in ('observe', 'execute'):
                self.stop(name)
            self.world.destroy_node()
        if self.ai:
            self.ai.close('interpret')
            self.client.until(lambda: not self.manager.watched[0].interpret.servers())
            self.client.executor.remove_node(self.ai.node)
            self.ai.node.destroy_node()
        self.client.until(lambda: not self.worker.observe.servers()
                          | self.worker.execute.servers())
        self.client.close()
        self.manager.destroy_node()


@pytest.fixture
def table(context):
    """설정을 바꿔 Table을 만드는 함수를 반환하고 끝나면 정리한다."""
    opened = []

    def run(**options):
        """Table 하나를 연다."""
        opened.append(Table(context, **options))
        return opened[-1]
    yield run
    for item in opened:
        item.close()


@pytest.mark.parametrize('text,intent', [('수학 공부 준비해 줘', 'PREPARE'), (BOOK, 'FETCH')])
def test_round_trip(table, text, intent):
    """두 의도가 같은 순서로 책을 옮기고, 정리가 실제 원래 칸으로 되돌린 뒤 세션을 닫는지 확인한다."""
    desk = table()
    desk.world.objects['book_7']['zone'] = 'shelf_02'
    desk.world.unknown.update({'desk_book', 'shelf_02'})
    first = desk.finish(text)
    assert (first.intent, list(first.completed_ids), list(first.unresolved_ids)) == (
        intent, ['math_book'], [])
    assert not first.current_object_id
    assert [goal.operation + ' ' + goal.zone_id for goal in desk.world.goals] == [
        'VIEW bookshelf', 'TRANSFER shelf_02', 'VIEW desk', 'RETREAT standby']
    assert [(goal.purpose, goal.zone_id, goal.expected_object_id) for goal in desk.world.looks] == [
        ('LOCATE', 'bookshelf', ''), ('VERIFY', 'desk_book', 'book_7')]
    assert desk.records == {'book_7': 'shelf_02'}
    shown = [state for state in desk.client.states if state.task_id == first.task_id]
    assert ('EXECUTING', 'RETREATING') in {(state.phase, state.stage) for state in shown}
    assert {state.current_object_id for state in shown} == {'', 'math_book'}

    last = desk.finish(TIDY)
    assert [(goal.purpose, goal.zone_id) for goal in desk.world.looks[2:]] == [
        ('INVENTORY', 'desk'), ('VERIFY', 'shelf_02'), ('INVENTORY', 'desk')]
    assert desk.moves() == [('book_7', 'shelf_02', 'desk_book'),
                            ('book_7', 'desk_book', 'shelf_02')]
    assert last.session_id == first.session_id and last.task_id != first.task_id
    assert list(last.completed_ids) == ['math_book'] and not desk.records
    assert not desk.world.problems
    ids = [goal.step_id for goal in desk.world.goals + desk.world.looks]
    assert len(ids) == len(set(ids))
    after = desk.finish(TIDY, 'FAILED', 'NO_RECORD')
    assert after.session_id != first.session_id


def test_several_items(table):
    """준비 목록은 설정 순서로, 가져오기는 말한 순서로 한 번씩 옮기고 함께 정리하는지 확인한다."""
    mixed = {'class_ids': [' pen', 'eraser ', 'pen'], 'detail': 'math_book'}
    desk = table(fetches={'섞은 요청': mixed},
                 **{'subjects.math': ['eraser', 'math_book']})
    state = desk.finish('수학 공부 준비해 줘')
    assert list(state.completed_ids) == ['eraser', 'math_book']
    state = desk.finish('섞은 요청')
    assert list(state.completed_ids) == ['pen', 'eraser']
    assert [move[0] for move in desk.moves()] == ['eraser_1', 'book_7', 'pen_1']
    # 풀이를 요청해도 기록이 남는다.
    task = desk.send('3번 문제 풀이를 써 줘')
    assert reply(desk.client, desk.client.reach(task, 'WAITING_USER'), 'confirm') == 'OK'
    desk.client.reach(task, 'PREVIEWED')
    state = desk.finish(TIDY)
    assert sorted(state.completed_ids) == ['eraser', 'math_book', 'pen']
    assert desk.zones == {'book_7': 'shelf_03', 'pen_1': 'pencil_cup', 'eraser_1': 'eraser_tray'}
    assert len(desk.moves()) == 6 and not desk.world.problems


@pytest.mark.parametrize('fields', [
    {'detail': 'math_book'}, {'class_ids': ['pen', '', 'eraser']}, {'class_ids': ['pen,eraser']},
    {'class_ids': ['pen', 'mechanical_pencil']}])
def test_bad_items_do_not_move(table, fields):
    """잘못된 품목이 하나라도 있으면 관측과 동작을 한 번도 요청하지 않는지 확인한다."""
    desk = table(fetches={'잘못된 요청': fields})
    state = desk.finish('잘못된 요청', 'FAILED', 'INVALID_ITEMS')
    assert not state.completed_ids and not state.unresolved_ids
    desk.finish('모르는 문장', 'FAILED', 'NOT_IMPLEMENTED')
    desk.finish(TIDY, 'FAILED', 'NO_RECORD')
    assert not desk.world.goals and not desk.world.looks


def test_items_from_action(table):
    """해석 액션의 배열만 순서대로 옮기고, 세 물품을 한 번의 정리로 되돌리는지 확인한다."""
    desk = table(ai=True)

    def reply_with(**fields):
        """다음 해석 결과를 정한다."""
        desk.ai.results['interpret'] = {'code': 'OK', **fields}
    reply_with(intent='FETCH', class_ids=['math_book'])
    assert list(desk.finish('첫 요청').completed_ids) == ['math_book']
    reply_with(intent='FETCH', class_ids=['pen', 'eraser'], detail='math_book')
    state = desk.finish('두 번째 요청')
    assert (state.intent, list(state.completed_ids)) == ('FETCH', ['pen', 'eraser'])
    reply_with(intent='CLEANUP')
    state = desk.finish('세 번째 요청')
    assert list(state.completed_ids) == ['math_book', 'pen', 'eraser']
    assert [move[0] for move in desk.moves()] == ['book_7', 'pen_1', 'eraser_1'] * 2
    assert desk.zones == {'book_7': 'shelf_03', 'pen_1': 'pencil_cup', 'eraser_1': 'eraser_tray'}
    assert not desk.world.problems


def test_return_one(table):
    """말한 물품만 정리하고 세션과 나머지를 남기며, 다시 가져오기와 전체 정리가 이어지는지 확인한다."""
    desk = table(ai=True)

    def ask(text, intent, items=(), phase='SUCCEEDED', code=None):
        """해석 결과를 정해 요청하고 끝난 상태를 반환한다."""
        desk.ai.results['interpret'] = {'code': 'OK', 'intent': intent, 'class_ids': list(items)}
        return desk.finish(text, phase, code)
    session = ask('1', 'FETCH', ['math_book', 'pen']).session_id
    desk_zone = desk.zones['book_7']
    moved = len(desk.moves())
    ask('2', 'RETURN', ['pen', 'eraser'], 'FAILED', 'NO_RECORD')
    ask('3', 'RETURN', [], 'FAILED', 'INVALID_ITEMS')
    assert len(desk.moves()) == moved
    state = ask('4', 'RETURN', ['pen'])
    assert list(state.completed_ids) == ['pen'] and state.session_id == session
    assert [move[0] for move in desk.moves()[moved:]] == ['pen_1']
    assert desk.zones['pen_1'] == 'pencil_cup' and desk.zones['book_7'] == desk_zone
    ask('5', 'FETCH', ['pen'])
    assert desk.zones['pen_1'] != 'pencil_cup'
    ask('6', 'RETURN', ['pen'])
    assert list(ask('7', 'CLEANUP').completed_ids) == ['math_book', 'pen']
    assert desk.zones['book_7'] == 'shelf_03' and desk.zones['pen_1'] == 'pencil_cup'
    assert not desk.records and not desk.world.problems


def test_action_without_items(table):
    """빈 배열과 실패한 해석은 설명이나 이전 품목으로 대신하지 않고 끝나는지 확인한다."""
    desk = table(ai=True)
    desk.ai.results['interpret'] = {'code': 'OK', 'intent': 'FETCH', 'class_ids': ['math_book']}
    desk.finish('첫 요청')
    count = len(desk.world.goals), len(desk.world.looks)
    desk.ai.results['interpret'] = {'code': 'OK', 'intent': 'FETCH', 'detail': 'math_book'}
    desk.finish('두 번째 요청', 'FAILED', 'INVALID_ITEMS')
    desk.ai.results['interpret'] = {'code': 'API_ERROR', 'intent': 'FETCH', 'detail': '해석 오류',
                                    'class_ids': ['pen']}
    assert desk.finish('세 번째 요청', 'FAILED', 'API_ERROR').detail == '해석 오류'
    desk.ai.abort.add('interpret')
    assert desk.finish('네 번째 요청', 'FAILED', 'API_ERROR').detail == '해석 오류'
    assert (len(desk.world.goals), len(desk.world.looks)) == count


def test_choose_book(table):
    """여러 권이면 고르게 하고, 고른 책을 다시 관측한 뒤 그 책만 옮기는지 확인한다."""
    desk = table()
    desk.world.objects['book_8'] = {**desk.world.objects['book_7'], 'zone': 'shelf_01'}
    asked = desk.client.reach(desk.send(BOOK), 'WAITING_USER')
    assert asked.stage == 'SELECT_ITEM' and not desk.moves()
    assert {c.choice_id: c.label for c in asked.choices} == {
        'book_7': '수학책 shelf_03', 'book_8': '수학책 shelf_01'}
    assert reply(desk.client, asked, 'book_8') == 'OK'
    assert reply(desk.client, asked, 'book_7') == 'STALE_PROMPT'
    desk.client.reach(asked.task_id, 'SUCCEEDED')
    assert desk.moves() == [('book_8', 'shelf_01', 'desk_book')]
    assert desk.records == {'book_8': 'shelf_01'}


def test_selected_book_disappears(table):
    """고른 책이 다시 보이지 않으면 다른 책으로 바꾸지 않고 실패하는지 확인한다."""
    desk = table()
    desk.world.objects['book_8'] = {**desk.world.objects['book_7'], 'zone': 'shelf_01'}
    asked = desk.client.reach(desk.send(BOOK), 'WAITING_USER')
    del desk.world.objects['book_8']
    reply(desk.client, asked, 'book_8')
    assert desk.client.reach(asked.task_id, *SAFE).code == 'NOT_FOUND' and not desk.moves()


def test_close_book_before_tidy(table):
    """펼친 책은 답변만으로 옮기지 않고, 차단 해제 뒤 닫힌 책을 다시 봐야 옮기는지 확인한다."""
    desk = table()
    desk.finish(BOOK)
    desk.world.book_state = 'OPEN'
    count = len(desk.world.goals)
    asked = desk.client.reach(desk.send(TIDY), 'WAITING_USER')
    assert asked.stage == 'CLOSE_BOOK' and desk.world.state.motion_inhibited
    assert desk.world.goals[-1].operation == 'RETREAT'
    assert reply(desk.client, asked, 'CONFIRM') == 'OK'
    settle(desk.client)
    waiting = desk.client.states[-1]
    assert (waiting.phase, waiting.stage) == ('WAITING_USER', 'WAIT_ROBOT_READY')
    assert not (waiting.prompt_id or waiting.question or waiting.choices)
    assert not desk.moves(count)
    # 차단만 풀고 책은 그대로면 다시 묻는다.
    desk.world.state.motion_inhibited = False
    desk.client.until(lambda: desk.client.states[-1].prompt_id)
    again = desk.client.states[-1]
    assert again.prompt_id != asked.prompt_id and not desk.moves(count)
    reply(desk.client, again, 'CONFIRM')
    desk.world.release()
    desk.client.reach(asked.task_id, 'SUCCEEDED')
    assert desk.moves(count) == [('book_7', 'desk_book', 'shelf_03')] and not desk.world.problems


def test_book_closes_by_setting(table):
    """설정된 시간 뒤 책이 닫히고 차단이 풀리면 답변 후 정리를 마치는지 확인한다."""
    desk = table()
    desk.world.set_parameters([Parameter('release_seconds', value=0.2)])
    desk.world.book_state = 'OPEN'
    desk.finish(BOOK)
    asked = desk.client.reach(desk.send(TIDY), 'WAITING_USER')
    reply(desk.client, asked, 'CONFIRM')
    desk.client.reach(asked.task_id, 'SUCCEEDED')
    assert len(desk.moves()) == 2 and not desk.world.problems


@pytest.mark.parametrize('ending', ['cancel', 'lost', 'emergency'])
def test_stop_while_waiting_for_robot(table, ending):
    """차단 해제를 기다리는 중 취소는 CANCELED, 상태 단절과 비상정지는 BLOCKED인지 확인한다."""
    desk = table()
    desk.finish(BOOK)
    desk.world.book_state = 'OPEN'
    asked = desk.client.reach(desk.send(TIDY), 'WAITING_USER')
    reply(desk.client, asked, 'CONFIRM')
    desk.client.until(lambda: desk.client.states[-1].stage == 'WAIT_ROBOT_READY')
    if ending == 'cancel':
        assert desk.cancel(asked.task_id)
    elif ending == 'lost':
        desk.world.destroy_timer(desk.world.timer)
        desk.world.destroy_publisher(desk.world.publisher)
    else:
        desk.world.state.safety_state = 'EMERGENCY_STOP'
    state = desk.client.reach(asked.task_id, *SAFE)
    assert (state.phase, state.code) == {
        'cancel': ('CANCELED', 'OK'), 'lost': ('BLOCKED', 'ROBOT_LOST'),
        'emergency': ('BLOCKED', 'SAFETY_STOP')}[ending]
    assert list(state.unresolved_ids) == ['math_book'] and desk.records == {'book_7': 'shelf_03'}


def test_unknown_book_state(table):
    """책이 닫혔는지 모르면 옮기지 않는지 확인한다."""
    desk = table()
    desk.finish(BOOK)
    desk.world.book_state = 'UNKNOWN'
    desk.finish(TIDY, 'FAILED', 'BOOK_STATE_UNKNOWN')
    assert len(desk.moves()) == 1 and desk.records == {'book_7': 'shelf_03'}


@pytest.mark.parametrize('zone,phase', [('shelf_03', 'SUCCEEDED'), ('shelf_01', 'FAILED')])
def test_book_already_away(table, zone, phase):
    """원래 칸에서 확인되면 이송을 생략하고, 책상에 없기만 하면 성공으로 보지 않는지 확인한다."""
    desk = table()
    desk.finish(BOOK)
    desk.world.objects['book_7']['zone'] = zone
    desk.finish(TIDY, phase)
    assert len(desk.moves()) == 1 and bool(desk.records) == (phase == 'FAILED')


def test_fetch_again(table):
    """이미 책상에 있는 책은 다시 옮기지 않고 기억한 원래 칸도 바꾸지 않는지 확인한다."""
    desk = table()
    desk.finish(BOOK)
    assert list(desk.finish('수학 공부 준비해 줘').completed_ids) == ['math_book']
    assert len(desk.moves()) == 1 and desk.records == {'book_7': 'shelf_03'}


@pytest.mark.parametrize('change,code', [
    ({'point': [0.0, 0.0, 0.0]}, 'INVALID_DEPTH'),
    ({'point': [float('nan'), 0.0, 0.5]}, 'INVALID_DEPTH'),
    ({'valid': False}, 'INVALID_DEPTH'),
    ({'zone': 'bookshelf'}, 'ZONE_UNKNOWN'),
    ({'class_id': 'pen'}, 'NOT_FOUND'),
    ('old', 'STALE_OBSERVATION')])
def test_no_transfer(table, change, code):
    """좌표, 출발 칸, 관측 시각이 잘못되면 이송을 한 번도 요청하지 않는지 확인한다."""
    desk = table()
    if change == 'old':
        make = desk.world.make_scene

        def old_scene(goal):
            """요청보다 먼저 촬영한 관측으로 바꾼다."""
            scene = make(goal)
            scene.header.stamp.sec -= 1
            return scene
        desk.world.make_scene = old_scene
    else:
        desk.world.objects['book_7'].update(change)
        if 'zone' in change:
            desk.world.areas['bookshelf'] = ['bookshelf']
    state = desk.finish(BOOK, 'FAILED', code)
    assert not desk.moves() and list(state.unresolved_ids) == ['math_book']


@pytest.mark.parametrize('fault,phase,code,record', [
    ('reject', 'FAILED', 'GOAL_REJECTED', False),
    ('before_grasp', 'FAILED', 'PLAN_FAILED', True),
    ('holding', 'FAILED', 'PLAN_FAILED', True),
    ('retreat', 'FAILED', 'PLAN_FAILED', True),
    ('mismatch', 'FAILED', 'VERIFY_FAILED', True),
    ('unknown', 'FAILED', 'VERIFY_FAILED', True),
    ('drop_failed', 'BLOCKED', 'GRIP_UNCERTAIN', True),
    ('emergency', 'BLOCKED', 'SAFETY_STOP', True)])
def test_faults(table, fault, phase, code, record):
    """실패별 종료 상태를 확인하고, 실패한 뒤 후퇴를 포함한 다른 동작을 요청하지 않는지 본다."""
    desk = table()
    desk.world.fault = fault
    state = desk.finish(BOOK, phase, code)
    count = len(desk.world.goals)
    settle(desk.client)
    assert len(desk.world.goals) == count and len(desk.moves()) <= 1
    assert (desk.world.goals[-1].operation == 'RETREAT' if count else False) == (
        fault == 'retreat')
    done = ['math_book'] if fault == 'retreat' else []
    assert (list(state.completed_ids), list(state.unresolved_ids)) == (
        done, [] if done else ['math_book'])
    assert desk.records == ({'book_7': 'shelf_03'} if record else {})
    if phase == 'BLOCKED':
        assert not desk.cancel(state.task_id)
        assert submit(desk.client, 'next', TIDY).code == 'BUSY'
    elif record:
        desk.world.fault = 'none'
        desk.finish(TIDY)
        assert desk.zones['book_7'] == 'shelf_03' and not desk.world.problems


def test_robot_rejects_transfer(table):
    """작업 관리자는 목적지를 미리 촬영하지 않고 이송을 요청하며 모의 로봇의 거절을 반영한다."""
    desk = table()
    desk.world.occupied.add('desk_book')
    state = desk.finish(BOOK, 'FAILED', 'INVALID_GOAL')
    assert desk.moves() == [('book_7', 'shelf_03', 'desk_book')]
    assert [goal.purpose for goal in desk.world.looks] == ['LOCATE']
    assert desk.zones['book_7'] == 'shelf_03' and not state.completed_ids


def test_partial_failure(table):
    """두 번째 품목이 실패하면 첫 품목만 완료로 두고, 다시 요청할 때 첫 품목을 또 옮기지 않는지 본다."""
    desk = table()
    desk.world.objects['eraser_1']['valid'] = False
    state = desk.finish('펜과 지우개 주세요', 'FAILED', 'INVALID_DEPTH')
    assert (list(state.completed_ids), list(state.unresolved_ids)) == (['pen'], ['eraser'])
    assert desk.records == {'pen_1': 'pencil_cup'}  # 옮기지 않은 품목은 정리 대상이 아니다
    desk.world.objects['eraser_1']['valid'] = True
    desk.finish('펜과 지우개 주세요')
    assert [move[0] for move in desk.moves()] == ['pen_1', 'eraser_1']


@pytest.mark.parametrize('stage,zone', [('MOVING', 'shelf_03'), ('HOLDING', 'desk_book')])
def test_cancel_transfer(table, stage, zone):
    """잡기 전 취소는 그대로 멈추고, 든 뒤 취소는 같은 목표 안에서 내려놓은 뒤 끝나는지 확인한다."""
    desk = table()
    desk.world.hold_at = 'TRANSFER ' + stage
    task = desk.send(BOOK)
    desk.client.until(desk.moves)
    settle(desk.client)
    assert desk.cancel(task)
    state = desk.client.reach(task, *SAFE)
    assert state.phase == 'CANCELED' and list(state.unresolved_ids) == ['math_book']
    assert desk.zones['book_7'] == zone and desk.records == {'book_7': 'shelf_03'}
    assert desk.world.goals[-1].operation == 'TRANSFER' and len(desk.moves()) == 1
    desk.world.hold_at = ''
    desk.finish(TIDY)
    assert desk.zones['book_7'] == 'shelf_03' and not desk.world.problems


@pytest.mark.parametrize('accepted', [True, False])
def test_cancel_before_accept(table, accepted):
    """로봇이 목표를 수락하기 전에 취소하면 응답을 끝까지 확인하고 다음 동작을 막는지 본다."""
    desk, gate, asked = table(), Future(), []

    async def on_goal(goal):
        """문이 열린 뒤에 수락하거나 거절한다."""
        asked.append(goal)
        await gate
        return GoalResponse.ACCEPT if accepted else GoalResponse.REJECT
    desk.world.execute.register_goal_callback(on_goal)
    task = desk.send(BOOK)
    desk.client.until(lambda: asked)
    assert desk.cancel(task)
    settle(desk.client)
    assert desk.client.states[-1].phase == 'CANCELING'
    gate.set_result(None)
    state = desk.client.reach(task, *SAFE)
    assert state.phase == ('CANCELED' if accepted else 'FAILED')
    settle(desk.client)
    assert len(asked) == 1 and not desk.moves()


@pytest.mark.parametrize('fault,phase', [('none', 'CANCELED'), ('drop_failed', 'BLOCKED'),
                                         ('holding', 'FAILED')])
def test_cancel_refused(table, fault, phase):
    """취소가 거절되면 끝날 때까지 기다리고, 실제 실패와 보유 불명을 CANCELED로 덮지 않는지 본다."""
    desk = table()
    desk.world.refuse_cancel, desk.world.hold_at, desk.world.fault = True, 'TRANSFER HOLDING', fault
    task = desk.send(BOOK)
    desk.client.until(lambda: desk.world.state.held_object_id)
    assert desk.cancel(task)
    settle(desk.client)
    assert desk.client.states[-1].phase == 'CANCELING'
    desk.world.hold_at = ''
    state = desk.client.reach(task, *SAFE)
    assert state.phase == phase and len(desk.moves()) == 1
    assert list(state.unresolved_ids) == ['math_book']


@pytest.mark.parametrize('canceling', [False, True])
def test_robot_lost(table, canceling):
    """이송 중 로봇이 사라지면 취소 중이어도 BLOCKED이고 다시 보내지 않는지 확인한다."""
    desk = table()
    desk.world.hold_at, desk.world.refuse_cancel = 'TRANSFER HOLDING', True
    task = desk.send(BOOK)
    desk.client.until(lambda: desk.world.state.held_object_id)
    if canceling:
        desk.cancel(task)
    desk.stop('execute')
    state = desk.client.reach(task, *SAFE)
    assert (state.phase, state.code) == ('BLOCKED', 'ROBOT_LOST')
    settle(desk.client)
    assert len(desk.moves()) == 1 and desk.records == {'book_7': 'shelf_03'}


def test_robot_state_lost_then_late_success(table):
    """이송 중 로봇 상태가 끊기면 BLOCKED이고, 뒤늦은 성공으로 풀리지 않는지 확인한다."""
    desk = table()
    desk.world.hold_at = 'TRANSFER HOLDING'
    task = desk.send(BOOK)
    desk.client.until(lambda: desk.world.state.held_object_id)
    desk.world.destroy_timer(desk.world.timer)
    desk.world.destroy_publisher(desk.world.publisher)
    desk.world.publish = lambda: None
    assert desk.client.reach(task, *SAFE).code == 'ROBOT_LOST'
    desk.world.hold_at = ''
    desk.client.until(lambda: desk.zones['book_7'] == 'desk_book')
    settle(desk.client)
    state = desk.client.states[-1]
    assert state.phase == 'BLOCKED' and list(state.unresolved_ids) == ['math_book']
    assert desk.world.goals[-1].operation == 'TRANSFER'


@pytest.mark.parametrize('canceling', [False, True])
def test_vision_lost(table, canceling):
    """관측 서버가 사라지면 취소 중이어도 사유를 남겨 실패로 끝나는지 확인한다."""
    desk = table()
    desk.world.hold_at, desk.world.refuse_cancel = 'LOCATE OBSERVING', True
    task = desk.send(BOOK)
    desk.client.until(lambda: desk.world.looks)
    if canceling:
        desk.cancel(task)
    desk.stop('observe')
    state = desk.client.reach(task, *SAFE)
    assert (state.phase, state.code) == ('FAILED', 'SERVER_LOST') and not desk.moves()


def test_no_server_then_ready(table):
    """서버가 없으면 기다린 뒤 실패하고, 나중에 켜져도 이전 요청을 다시 보내지 않는지 확인한다."""
    desk = table(server=False)
    desk.finish(BOOK, 'FAILED', 'SERVER_UNAVAILABLE')
    desk.open()
    settle(desk.client)
    assert not desk.world.goals
    desk.finish(BOOK)


def test_robot_not_ready(table):
    """로봇이 준비되지 않으면 기다렸다가 실패하고, 비상정지면 바로 BLOCKED인지 확인한다."""
    desk = table()
    desk.world.state.motion_inhibited = True
    settle(desk.client)
    desk.finish(BOOK, 'FAILED', 'ROBOT_NOT_READY')
    desk.world.state.motion_inhibited = False
    desk.world.state.safety_state = 'PROTECTIVE_STOP'
    settle(desk.client)
    desk.finish(BOOK, 'BLOCKED', 'SAFETY_STOP')
    assert not desk.world.goals


def test_cancel_before_send(table):
    """로봇 준비를 기다리는 중의 취소는 목표를 보내지 않고 끝나는지 확인한다."""
    desk = table(server_wait_seconds=30.0)
    desk.world.state.motion_inhibited = True
    settle(desk.client)
    task = desk.send(BOOK)
    desk.client.until(lambda: desk.client.states[-1].stage == 'VIEW')
    assert desk.cancel(task)
    desk.client.reach(task, 'CANCELED')
    desk.world.state.motion_inhibited = False
    settle(desk.client)
    assert not desk.world.goals


def test_old_robot_state_is_ignored():
    """기준 시각보다 먼저 발행된 상태를 준비 완료로 인정하지 않는지 확인한다."""
    robot = RobotMonitor.__new__(RobotMonitor)
    robot.lost_since, robot.sent_at = None, 0
    robot.latest = message = ready_state()
    assert robot.not_ready(True, 5 * 10**9) == ''
    assert robot.not_ready(True, 5 * 10**9 + 1)
    robot.sent_at = 6 * 10**9
    assert robot.not_ready(False)
    robot.sent_at, message.gripper_connected = 0, False
    assert robot.not_ready(True) and not robot.not_ready(False)


def ready_state():
    """5초에 발행한 준비 완료 상태를 만든다."""
    state = RobotState(safety_state='NORMAL', driver_connected=True, gripper_connected=True,
                       can_execute=True)
    state.stamp.sec = 5
    return state


@pytest.mark.parametrize('changes,message', [
    ({'use_mock': False}, 'book_test는'),
    ({'book_test.execute_action': 'robot/execute'}, 'test/')])
def test_bad_book_modes(context, changes, message):
    """단독 실행과 실제 장비 이름 연결을 시작할 때 막는지 확인한다."""
    with pytest.raises(ValueError, match=message):
        make_manager(context, **{'use_mock': True, 'use_hybrid': False, 'use_book_test': True,
                                 **changes})


@pytest.mark.parametrize('mode', ['mock', 'hybrid'])
def test_launched_book_test(context, mode):
    """설치된 launch로 왕복한다. hybrid는 실제 AI 노드가 해석한 문장으로 확인한다."""
    with launched_manager(context, f'{mode}:=true', 'book_test:=true') as client:
        if mode == 'mock':
            check_launched(client, [('수학 공부 준비해 줘', 'PREPARE', ['math_book']),
                                    ('공부 끝났어. 정리해 줘', 'CLEANUP', ['math_book'])])
        else:
            with launched('assistant_ai', 'ai.launch.py', 'voice:=false'):
                for text in ('수학 공부 준비해 줘', '공부 끝났어. 정리해 줘'):
                    asked = client.reach(submit(client, text, text).task_id, 'WAITING_USER')
                    assert asked.stage == 'SELECT_INTENT' and not asked.intent
                    assert client.call(CancelTask, task_id=asked.task_id).accepted
                check_launched(client, [
                    (BOOK, 'FETCH', ['math_book']),
                    ('펜과 지우개 주세요', 'FETCH', ['pen', 'eraser']),
                    (TIDY, 'CLEANUP', ['math_book', 'pen', 'eraser'])])
            for name in ('interpret', 'solve'):
                client.gone(f'/assistant/ai/{name}/_action/status')
    counts = Counter(state.phase for state in client.states)
    assert not counts['FAILED'] and not counts['BLOCKED']


def check_launched(client, requests):
    """(요청문, 의도, 완료 품목) 순서대로 요청해 모두 성공하는지 확인한다."""
    for number, (text, intent, done) in enumerate(requests):
        state = client.reach(submit(client, f'b{number}', text).task_id, *SAFE)
        assert (state.phase, state.intent, list(state.completed_ids)) == (
            'SUCCEEDED', intent, done), state
