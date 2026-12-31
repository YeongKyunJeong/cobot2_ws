"""지금 있는 곳에서 판 위로 가는 길을 로봇 없이 확인한다."""
import sys
from pathlib import Path

import numpy as np
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT/'scripts'))
import board_look as bl  # noqa: E402
import board_ready as br  # noqa: E402
import route_run as rr  # noqa: E402

POSES = yaml.safe_load((rr.CONFIG/'taught_poses.yaml').read_text())
STARTS = dict(home=[0, 0, 90, 0, 90, 0], desk_all=yaml.safe_load((rr.CONFIG/'view_poses.yaml').read_text())['desk_all']['joints_deg'],
              **{name: POSES[name]['joints_deg'] for name in ('eraser_carry', 'eraser_lift', 'eraser_place', 'pen_carry', 'pen_place',
                                                             'pen_holder_above', 'book_carry', 'board_wipe_first_start', 'board_wipe_last_end')})


def tcp_at(joints):
    """관절(도)에서 TCP(mm, ZYZ 도)를 계산한다."""
    from assistant_grasp.reach import hand_of
    from scipy.spatial.transform import Rotation
    hand = hand_of(np.radians(np.asarray(joints, float))[None])[0]
    return np.r_[rr.hand_pose_of(np.asarray(joints, float)), Rotation.from_matrix(hand[:3, :3]).as_euler('ZYZ', degrees=True)]


def dense(path):
    """길을 1도마다 나눈다."""
    return np.vstack([np.linspace(a, b, 2+int(abs(np.subtract(b, a)).max())) for a, b in zip(path, path[1:])])


@pytest.mark.parametrize('name', STARTS)
def test_goes_straight_from_where_it_is(name):
    """HOME에 들르지 않고 판 위까지 가며, 원래 있는 물건에 닿거나 낮게 지나지 않는다."""
    trip = br.to_view(STARTS[name])
    assert np.allclose(trip.path[-1], br.VIEW_DEG)
    assert (trip.lift is not None) == (tcp_at(STARTS[name])[2] < br.LOW_MM)
    way = dense(trip.path)
    lowest = br.LOW_MM if trip.lift is None else trip.lift[2]
    assert lowest > 120 and min(rr.hand_pose_of(q)[2] for q in way) > lowest-10
    boxes = br.er.fixed_boxes()
    assert rr.gaps(boxes, np.radians(way), br.ev.OPEN_MM).min() > 5
    assert br.er.self_gap(np.radians(way), br.ev.OPEN_MM).min() > 40


def test_already_there():
    """이미 판 위면 움직이지 않는다."""
    trip = br.to_view(br.VIEW_DEG)
    assert trip.lift is None and len(trip.path) == 1 and br.seconds(trip.path) == 0


def test_goes_around_or_refuses():
    """가는 길에 기둥이 있으면 피해 가고, 판 위 자리가 막혔으면 가지 않는다."""
    spot = tcp_at((np.array(STARTS['book_carry'])+br.VIEW_DEG)/2)
    post = dict(center=[*spot[:2], spot[2]/2], size=[30, 30, spot[2]])     # 손이 지나는 높이까지 솟은 기둥
    assert rr.gaps({'post': post}, np.radians([STARTS['book_carry'], br.VIEW_DEG]), br.ev.OPEN_MM).min() > 10
    assert rr.gaps({'post': post}, np.radians(dense([STARTS['book_carry'], br.VIEW_DEG])), br.ev.OPEN_MM).min() < 0
    boxes = {**br.er.fixed_boxes(), 'post': post}
    path = br.to_view(STARTS['book_carry'], boxes=boxes).path
    assert len(path) > 2 and rr.gaps({'post': post}, np.radians(dense(path)), br.ev.OPEN_MM).min() > 5
    there = tcp_at(br.VIEW_DEG)
    with pytest.raises(ValueError, match='box에 막힘'):
        br.to_view(STARTS['home'], boxes={**br.er.fixed_boxes(), 'box': dict(center=[*there[:2], 250], size=[120, 120, 200])})


def test_view_shows_the_whole_area_and_the_eraser():
    """그 자세의 사진에 닦는 영역과 보드 지우개 자리가 여유 있게 들어온다."""
    lens, image = [[910., 0, 640], [0, 910., 360], [0, 0, 1]], np.zeros((720, 1280, 3), np.uint8)
    x0, x1, y0, y1 = bl.wipe_area()
    for area in ((x0-20, x1+20, y0-20, y1+20), (237, 317, 25, 165)):
        assert bl.flatten(image, tcp_at(br.VIEW_DEG), lens, np.zeros(5), area).size


@pytest.mark.parametrize('goal', ['home', 'pen_above', 'eraser_above'])
def test_leaves_without_home(goal):
    """판 위에서 HOME, 마카 위, 보드 지우개 위로 바로 갈 수 있다."""
    cfg = yaml.safe_load((rr.CONFIG/'pen_real.yaml').read_text())
    top = dict(pen_above=[*cfg['pick'][:2], cfg['pick'][2]+50, *cfg['pick'][3:]],
               eraser_above=np.add(POSES['board_eraser_grasp']['tcp_base_mm_deg'], [0, 0, 50, 0, 0, 0]))
    end = STARTS['home'] if goal == 'home' else rr.joints_near(np.array(top[goal], float), br.VIEW_DEG)
    around = rr.Around(dict(new={}, hidden={}), 'look', {}, (None, np.array(br.VIEW_DEG)), (None, None), True)
    path = rr.find_way(around, br.VIEW_DEG, end, True)
    assert br.seconds(path) < 4 and rr.gaps(br.er.fixed_boxes(), np.radians(dense(path)), br.ev.OPEN_MM).min() > 0
