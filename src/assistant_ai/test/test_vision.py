"""찾은 물건을 관측 결과로 바꾸는 과정을 가상의 거리 영상으로 검사한다. 카메라와 GPU를 사용하지 않는다."""
import cv2
import numpy as np
import pytest
from assistant_interfaces.action import Observe
from assistant_interfaces.msg import Scene

from assistant_ai.detect import find_direction
from assistant_ai.vision import center_point, fill_scene, look_at_book
from test_cloud import BOOK, CONFIG, MATRIX, scene

SETTINGS = {**CONFIG, 'point_pixels': 50, 'min_long_ratio': 1.8}
PLACES = {('desk', 'pen'): 'desk_pen'}


def answer(objects, depth, purpose='LOCATE', zone='desk', expected=''):
    """물건 목록을 넣고 채워진 Scene을 반환한다. 모든 종류를 요청한다."""
    result = Scene(verification='UNKNOWN', book_state='UNKNOWN', occupancy='UNKNOWN')
    goal = Observe.Goal(purpose=purpose, zone_id=zone, expected_object_id=expected,
                        class_ids=['math_book', 'pen', 'eraser'])
    fill_scene(result, goal, objects, depth, MATRIX, PLACES, SETTINGS)
    return result


@pytest.mark.parametrize('tilt', [0, 30, 60])
def test_book_point(tilt):
    """책이 기울고 거리값에 3 mm 잡음이 있어도 가운데 좌표가 실제와 1 cm 안에서 맞다."""
    depth, contour = scene(tilt, 0.003)
    position = answer([('math_book', .9, contour)], depth).objects[0].grasp_pose.position
    assert (position.x, position.y, position.z) == pytest.approx((0, 0, .6), abs=0.01)


@pytest.mark.parametrize('tilt', [0, 60])
def test_pen_point(tilt):
    """14x1 cm 펜은 크기를 재지 않아도 가운데 좌표가 실제와 5 mm 안에서 맞다."""
    depth, contour = scene(tilt, 0.003, 20, BOOK * [.14 / .30, .01 / .22, 1])
    assert center_point(depth, contour, MATRIX, SETTINGS) == pytest.approx((0, 0, .6), abs=0.005)


def test_center_point_without_depth():
    """가운데만 비면 가까운 값으로 채우고, 거리값이 절반 넘게 없으면 좌표를 만들지 않는다."""
    depth, contour = scene(0)
    x, y = contour.mean(axis=0).astype(int)
    depth[y - 10:y + 10, x - 10:x + 10] = 0
    assert center_point(depth, contour, MATRIX, SETTINGS) == pytest.approx((0, 0, .6), abs=0.02)
    result = answer([('math_book', .9, contour)], np.zeros_like(depth))
    assert not result.objects[0].grasp_valid
    assert result.book_state == 'UNKNOWN'


@pytest.mark.parametrize('width, state', [(1, 'CLOSED'), (1.47, 'OPEN'), (.7, 'UNKNOWN')])
def test_book_state(width, state):
    """30x22 cm면 닫힌 책, 두 쪽을 펼친 44x30 cm면 펼친 책, 일부만 보이면 모름이다."""
    depth, contour = scene(0, 0.003, 0, BOOK * [width, 1.36 if width > 1 else 1, 1])
    assert answer([('math_book', .9, contour)], depth).book_state == state


def test_cut_book_is_not_closed():
    """화면 끝에 닿은 책은 30x22 cm로 보여도 닫혔다고 하지 않는다. 펼친 책의 한 쪽일 수 있다."""
    depth, contour = scene(0, 0, 0)
    left = contour[:, 0].min()
    depth, contour = depth[:, left:], contour - [left, 0]
    matrix = MATRIX - [[0, 0, left], [0, 0, 0], [0, 0, 0]]
    assert look_at_book(depth, contour.astype(np.int32), matrix, SETTINGS)[0] == 'UNKNOWN'


def test_fields():
    """요청하지 않은 종류는 빼고 자리 이름을 붙인다. 안 물어본 빈자리는 모름으로 둔다."""
    depth, contour = scene(0)
    result = answer([('pen', .8, contour), ('board_eraser', .9, contour)], depth)
    assert [(item.object_id, item.zone_id, item.label) for item in result.objects] == [
        ('pen_1', 'desk_pen', '펜')]
    assert result.occupancy == 'UNKNOWN'
    assert result.verification == 'UNKNOWN'
    assert answer([('pen', .8, contour)], depth, zone='pencil_cup').objects[0].zone_id == 'pencil_cup'


def test_verify():
    """찾던 물건이 보이면 맞음, 없으면 틀림, 같은 종류가 둘이면 모름이다."""
    depth, contour = scene(0)
    pen, moved = ('pen', .8, contour), ('pen', .8, contour + 50)
    assert answer([pen], depth, 'VERIFY', expected='pen_1').verification == 'MATCH'
    assert answer([], depth, 'VERIFY', expected='pen_1').verification == 'MISMATCH'
    assert answer([pen, moved], depth, 'VERIFY', expected='pen_1').verification == 'UNKNOWN'


def stick(angle, size=(160, 40), center=(640, 360)):
    """화면에서 angle도 돌아간 직사각형 윤곽을 만든다. 각도는 시계 방향이 양수다."""
    return cv2.boxPoints((center, size, angle)).round().astype(np.int32)


@pytest.mark.parametrize('angle', [0, 30, 60, 90, -30, -89])
def test_direction(angle):
    """돌아간 각도를 1도 안에서 구하고, 보내는 회전값이 같은 쪽을 향한다."""
    found = find_direction(stick(angle), (720, 1280), 1.8)
    assert -90 < found <= 90
    assert abs((found - angle + 90) % 180 - 90) < 1
    item = answer([('eraser', .9, stick(angle))], np.full((720, 1280), 600, np.uint16)).objects[0]
    turn = item.grasp_pose.orientation
    assert np.degrees(2 * np.arctan2(turn.z, turn.w)) == pytest.approx(found, abs=0.01)


@pytest.mark.parametrize('contour', [stick(30, (60, 40)), stick(0, center=(60, 360))])
def test_unknown_direction(contour):
    """짧게 보이거나 화면 끝에서 잘리면 방향을 0으로 비우고 위치는 그대로 보낸다."""
    item = answer([('pen', .9, contour.clip(0))], np.full((720, 1280), 600, np.uint16)).objects[0]
    turn = item.grasp_pose.orientation
    assert (turn.x, turn.y, turn.z, turn.w) == (0, 0, 0, 0)
    assert item.grasp_valid
