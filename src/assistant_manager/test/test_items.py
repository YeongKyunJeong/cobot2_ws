"""품목 목록 변환, 관측 검사, 동작 결과 판정을 검사한다. ROS 네트워크를 사용하지 않는다."""
from copy import deepcopy
from math import inf, nan
from types import SimpleNamespace

import pytest
from assistant_interfaces.msg import Choice, ObjectCandidate, Scene
from support import read_parameters
from test_logic import Bench, Hand

from assistant_manager.item_flow import ItemFlow
from assistant_manager.items import (Failure, check_grasp, check_items, check_scene, choice_labels,
                                     find_objects, read_items)
from assistant_manager.robot_worker import judge_motion
from assistant_manager.task_logic import TaskLogic
from assistant_manager.worker import Outcome

ITEM = {'label': '책', 'ai_ids': ['book'], 'robot_id': 'book', 'has_cover': True,
        'search_zone': 'shelf', 'destination': 'desk'}
CONFIG = {'default_subject': 'math', 'subjects': {'math': ['pen', 'book'], 'art': []}, 'items': {
    'book': ITEM, 'pen': {**ITEM, 'ai_ids': ['pen', 'ballpen']}, 'eraser': {
        **ITEM, 'ai_ids': ['eraser']},
    'cup': {key: ITEM[key] for key in ('label', 'robot_id', 'has_cover')} | {'ai_ids': ['cup']}}}


@pytest.mark.parametrize('intent,subject,class_ids,expected', [
    ('PREPARE', '', ['eraser'], ['pen', 'book']),
    ('PREPARE', 'math', [], ['pen', 'book']),
    ('FETCH', '', [' pen', 'eraser ', 'pen'], ['pen', 'eraser']),
    ('FETCH', '', ['eraser', 'pen', 'eraser'], ['eraser', 'pen']),
    ('FETCH', 'math', ['eraser'], ['eraser']),
    ('FETCH', '', ['ballpen', 'pen'], ['pen']),
])
def test_read_items(intent, subject, class_ids, expected):
    """의도별로 정해진 곳에서만 품목을 읽고 순서와 중복을 지키는지 확인한다."""
    assert read_items(intent, subject, class_ids, CONFIG) == expected


@pytest.mark.parametrize('intent,subject,class_ids', [
    ('FETCH', '', []), ('FETCH', 'math', ['pen', ' ', 'eraser']), ('FETCH', '', ['pen,eraser']),
    ('FETCH', '', ['pen', 'mechanical_pencil']), ('FETCH', '', ['pen', 'cup']),
    ('PREPARE', 'english', []), ('PREPARE', 'art', ['pen'])])
def test_read_items_errors(intent, subject, class_ids):
    """하나라도 처리할 수 없는 품목이 있으면 전체를 거절하는지 확인한다."""
    with pytest.raises(Failure) as error:
        read_items(intent, subject, class_ids, CONFIG)
    assert error.value.code == 'INVALID_ITEMS'


def test_check_items():
    """기본 설정은 통과하고 누락·자료형·중복 ID·없는 기본 과목은 모두 알리는지 확인한다."""
    rows = {}
    for item in read_parameters('manager.yaml'):
        if item.name.startswith('items.'):
            _, name, key = item.name.split('.')
            rows.setdefault(name, {})[key] = item.value
    check_items(rows, {'math': ['math_book']}, 'math')
    bad = deepcopy(CONFIG['items'])
    del bad['book']['robot_id']
    bad['pen']['has_cover'] = 'yes'
    bad['eraser']['ai_ids'] = ['pen']
    with pytest.raises(ValueError) as error:
        check_items(bad, {}, 'math')
    for text in ('book.robot_id', 'pen.has_cover', 'eraser.ai_ids', 'default_subject'):
        assert text in str(error.value)


def make_scene(**fields):
    """검사를 통과하는 관측 결과를 만든다. fields는 바꿀 값이다."""
    scene = Scene(**{'task_id': 't', 'step_id': 's', 'zone_id': 'shelf', 'observation_id': 'o',
                     **fields})
    scene.header.frame_id, scene.header.stamp.sec = 'camera', 5
    return scene


@pytest.mark.parametrize('fields,not_before,seen', [
    ({'task_id': 'x'}, 0, ()), ({'step_id': 'x'}, 0, ()), ({'zone_id': 'x'}, 0, ()),
    ({'observation_id': ''}, 0, ()), ({}, 0, ('o',)), ({}, 5 * 10**9 + 1, ())])
def test_check_scene(fields, not_before, seen):
    """다른 요청, 누락·재사용된 관측 ID, 이전 촬영을 거절하고 정상 관측은 통과시키는지 확인한다."""
    check_scene(make_scene(), 't', 's', 'shelf', 5 * 10**9, set())
    with pytest.raises(Failure) as error:
        check_scene(make_scene(**fields), 't', 's', 'shelf', not_before, set(seen))
    assert error.value.code == 'STALE_OBSERVATION'


def candidate(x=0.0, y=0.0, z=0.5, valid=True, **fields):
    """파지 기준점이 있는 후보를 만든다."""
    item = ObjectCandidate(**{'object_id': 'book_7', 'class_id': 'book', 'grasp_valid': valid,
                              **fields})
    point = item.grasp_pose.position
    point.x, point.y, point.z = x, y, z
    return item


@pytest.mark.parametrize('fields', [
    {'x': nan}, {'y': inf}, {'z': 0.0}, {'z': -0.1}, {'z': nan}, {'valid': False}])
def test_check_grasp(fields):
    """잘못된 깊이와 좌표는 거절하고, X와 Y가 0인 점과 영 회전은 허용하는지 확인한다."""
    good = candidate()
    good.grasp_pose.orientation.w = 0.0
    check_grasp(make_scene(), good)
    with pytest.raises(Failure) as error:
        check_grasp(make_scene(), candidate(**fields))
    assert error.value.code == 'INVALID_DEPTH'
    scene = make_scene()
    scene.header.frame_id = ''
    with pytest.raises(Failure):
        check_grasp(scene, good)


def test_find_objects():
    """종류로 거르고, 개별 ID가 없거나 겹치면 거절하는지 확인한다."""
    found = find_objects(Scene(objects=[candidate(), candidate(class_id='pen')]), ITEM)
    assert [item.object_id for item in found] == ['book_7']
    for ids in (('',), ('a', 'a')):
        with pytest.raises(Failure):
            find_objects(Scene(objects=[candidate(object_id=key) for key in ids]), ITEM)


def test_choice_labels():
    """이름이 겹칠 때만 칸을, 칸까지 겹칠 때만 개별 ID를 덧붙이는지 확인한다."""
    rows = [('수학', 's1', 'a'), ('국어', 's1', 'b'), ('수학', 's2', 'c'), ('', 's3', 'd'),
            ('', 's3', 'e')]
    assert choice_labels([candidate(label=label, zone_id=zone, object_id=key)
                          for label, zone, key in rows], ITEM) == [
        '수학 s1', '국어', '수학 s2', '책 s3 d', '책 s3 e']


SAFE = {'motion_stopped': True, 'held_object_id': '', 'gripper_state': 'OPEN'}


@pytest.mark.parametrize('operation,outcome,data,grasped,expected', [
    ('TRANSFER', ('SUCCEEDED', 'OK'), {}, True, ('SUCCEEDED', True)),
    ('TRANSFER', ('SUCCEEDED', 'OK'), {'gripper_state': 'CLOSED'}, False, ('ABORTED', False)),
    ('TRANSFER', ('SUCCEEDED', 'OK'), {'held_object_id': 'a'}, True, ('ABORTED', False)),
    ('TRANSFER', ('SUCCEEDED', 'OK'), {'motion_stopped': False}, True, ('ABORTED', False)),
    ('TRANSFER', ('SUCCEEDED', 'PLAN_FAILED'), {}, False, ('ABORTED', True)),
    ('TRANSFER', ('CANCELED', 'X'), {'gripper_state': 'CLOSED'}, False, ('CANCELED', True)),
    ('TRANSFER', ('CANCELED', 'X'), {'gripper_state': 'CLOSED'}, True, ('ABORTED', False)),
    ('TRANSFER', ('CANCELED', 'X'), {'motion_stopped': False}, False, ('ABORTED', False)),
    ('TRANSFER', ('ABORTED', 'PLAN_FAILED'), {'gripper_state': ''}, False, ('ABORTED', False)),
    ('TRANSFER', ('CANCELED', 'GRIP_UNCERTAIN'), {}, True, ('ABORTED', False)),
    ('VIEW', ('SUCCEEDED', 'OK'), {'gripper_state': 'CLOSED'}, False, ('SUCCEEDED', True)),
    ('RETREAT', ('ABORTED', 'SAFETY_STOP'), {}, False, ('ABORTED', False)),
])
def test_judge_motion(operation, outcome, data, grasped, expected):
    """정지·미보유·그리퍼 열림을 따로 확인하고 불확실하면 stopped=False로 알리는지 확인한다."""
    result = judge_motion(operation, Outcome(*outcome, data={**SAFE, **data}), grasped)
    assert (result.status, result.stopped) == expected


def test_chosen_fetch_has_no_items():
    """품목 없이 가져오기만 고르거나 해석이 실패하면 이전 품목과 설명을 쓰지 않는지 확인한다."""
    robot = SimpleNamespace(hazard=lambda: None)
    bench = Bench()
    bench.logic = TaskLogic(Hand(), lambda state: None, ItemFlow(
        {**CONFIG, 'desk_zone': 'desk', 'retreat_zone': 'r', 'area_zones': []}, robot))
    bench.worker = bench.logic.worker
    bench.submit('r1')
    bench.finish(detail='eraser', data={'intent': 'FETCH', 'class_ids': ['pen']})
    assert bench.state.current_object_id == 'pen'
    assert bench.worker.started[-1][1] == 'move'
    bench.finish(status='ABORTED', code='PLAN_FAILED')
    bench.submit('r2')
    bench.finish(detail='pen', data={
        'intent': 'UNKNOWN', 'class_ids': ['pen'],
        'choices': [Choice(choice_id='FETCH', label='가져오기')]})
    assert bench.answer('FETCH')[0]
    assert (bench.state.phase, bench.state.code) == ('FAILED', 'INVALID_ITEMS')
    bench.submit('r3')
    bench.finish(status='ABORTED', code='API_ERROR', detail='pen',
                 data={'intent': 'FETCH', 'class_ids': ['pen']})
    assert (bench.state.code, bench.state.detail) == ('API_ERROR', 'pen')
    assert [kind for _, kind in bench.worker.started].count('move') == 1
