"""12월 29일 19시 실기에서 잰, 16도 기댄 책을 학생 책상에 눕히는 계획을 시험한다. 로봇에는 접근하지 않는다."""
import numpy as np

from assistant_grasp.book_task import fetch
from assistant_grasp.book_tidy import SPREAD, TURN, front, lying_pose, next_move, spot, turned
from assistant_grasp.choose import load_scene, pose_at, without
from assistant_grasp.find import BADGE, right_way
from assistant_grasp.gripper import fingertip
from assistant_grasp.mission import HOME
from assistant_grasp.reach import clearance, hand_of

LEANING = np.array([[-.02562, -.99775, -.062, 800.2], [.2814, .05231, -.95816, -125.2], [.95925, -.04199, .27943, 146.8], [0, 0, 0, 1]])


def test_leaning_book_is_carried_with_one_grip():
    """한 번만 쥐고, HOME에서 떠나 HOME으로 오며, 빈손으로 지나는 길이 주변에 닿지 않는다."""
    config = load_scene()
    mission = fetch(config, LEANING)
    paths = [step.path for step in mission.steps if step.path is not None]
    assert sum(step.grip for step in mission.steps) == 1
    assert np.allclose(paths[0][0], HOME) and np.allclose(paths[-1][-1], HOME)
    for before, after in zip(paths, paths[1:]):
        assert np.abs(before[-1] - after[0]).max() < 1e-6
    scene = without(config, 'desk_book')
    for name in ('책등 앞으로', '돌아가기'):
        path = next(step.path for step in mission.steps if step.name == name)
        dense = np.concatenate([np.linspace(a, b, 15) for a, b in zip(path, path[1:])])
        assert clearance(dense, 60, scene).min() > 0


def test_book_never_leans_over_the_edge():
    """돌리기, 내밀기, 꽂기 순서로 이어지고, 밀어 놓은 자리마다 가장 쏠린 무게중심도 책상 안쪽에 10mm 넘게 남으며, 책등 쪽 윗변을 쥔다."""
    config = load_scene()
    flat, goals = lying_pose(config), []
    for _ in range(9):
        mission = next_move(config, flat)
        paths = [step.path for step in mission.steps if step.path is not None]
        assert np.allclose(paths[0][0], HOME) and np.allclose(paths[-1][-1], HOME)
        for before, after in zip(paths, paths[1:]):
            assert np.abs(before[-1] - after[0]).max() < 1e-6
        goals.append(mission.goal)
        flat = mission.place
        if mission.goal == 'turned':
            heavy = spot(flat, 0, config['things']['math_book']['tips'])
            assert heavy[1] - front(config) > 10
        else:
            break
    assert set(goals[:-1]) == {'turned'} and goals[-1] == 'shelf_book' and mission.choice.grasp[0, 3] > 80 and mission.choice.grasp[1, 3] > 30


def test_every_turn_pushes_into_the_book():
    """덜 돌았든 더 돌았든, 돌리는 손끝은 책 바깥에서 시작해 책이 있던 자리로 들어간다. 12월 30일 실기에서 더 돈 책의 바깥만 밀었다."""
    config = load_scene()
    for x, y, angle in ((451, -497, 1.5), (372, -547, 57), (254, -531, 109), (253, -533, 110.6), (480, -520, 103)):
        flat = pose_at([x, y, 2.5], [90 + angle, 0, 0])
        mission = next_move(config, flat)
        path = next(step.path for step in mission.steps if step.name == '돌리기')
        hands = hand_of(path)
        tips = (hands[:, :3, 3] + hands[:, :3, 2] * fingertip(SPREAD) - flat[:3, 3]) @ flat[:3, :2]
        inside = (np.abs(tips) < [148, 105]).all(1)
        assert not inside[0] and inside.any(), (x, y, angle)
        assert abs(turned(mission.place) - TURN) < abs(angle - TURN)


def test_book_is_held_spine_up():
    """책을 든 뒤와 옮긴 뒤, 책등이 위를 봐서 손안에서 저절로 돌 일이 없다."""
    mission = fetch(load_scene(), LEANING)
    back = np.linalg.inv(mission.choice.grasp)
    for name in ('빼기', '옮기기'):
        path = next(step.path for step in mission.steps if step.name == name)
        assert (hand_of(path[-1:])[0] @ back)[2, 1] > .95


def test_book_out_enough_is_gripped_without_another_push():
    """앞으로 충분히 나온 책은 더 밀지 않고 바로 집어 꽂는다."""
    config = load_scene()
    flat = pose_at([486, -563, 2.5], [90 + 93.5, 0, 0])
    mission = next_move(config, flat)
    assert mission.goal == 'shelf_book'
    put = next(step.path for step in mission.steps if step.name == '꽂기')
    book = hand_of(put[-1:])[0] @ np.linalg.inv(mission.choice.grasp)
    assert spot(book, 0, -110)[0] > 785, '책장 철판(765) 사이에 들어가야 손을 빼도 서 있다'


def test_turned_book_is_not_read_upside_down():
    """앞표지의 검은 동그라미로 위아래를 바로잡는다. 바로 재진 책은 그대로 둔다."""
    true = pose_at([417, -565, 2.5], [90 + 94, 0, 0])
    camera = np.array([[1.0, 0, 0, 417], [0, -1, 0, -565], [0, 0, -1, 500], [0, 0, 0, 1]])
    lens = np.array([[600.0, 0, 320], [0, 600, 240], [0, 0, 1]])
    v, u = np.mgrid[:480, :640]
    places = np.stack([417 + (u - 320) * 500 / 600, -565 - (v - 240) * 500 / 600], -1)
    image = np.full((480, 640, 3), 190, np.uint8)
    image[np.linalg.norm(places - spot(true, *BADGE)[:2], axis=2) < 16] = 60
    shots = [(image, np.full((1, 480, 640), 500.0), lens, None, camera)]
    assert np.allclose(right_way(shots, true), true)
    assert np.allclose(right_way(shots, true @ np.diag([-1.0, -1, 1, 1])), true)
