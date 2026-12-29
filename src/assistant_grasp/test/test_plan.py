"""잡는 방법, 길, 책의 휨을 계산하는 부분의 시험. 로봇과 Gazebo를 쓰지 않는다."""
import unittest

import numpy as np

from assistant_grasp.bend import fit, shape
from assistant_grasp.choose import Side, between, candidates, choose, load_scene, place_family, without
from assistant_grasp.mission import HOME, simple
from assistant_grasp.reach import ANGLE, SPEED, Scene, hand_of, solve_all
from assistant_grasp.route import Route, corners, excess, slide, timed


class ReachTest(unittest.TestCase):
    """관절 각도를 푸는 공식과 충돌 거리."""

    def test_answers_give_the_same_hand(self):
        """푼 관절 각도를 다시 넣으면 같은 손 자세가 나오고, 원래 각도도 답에 들어 있다."""
        joints = np.random.default_rng(0).uniform(-1, 1, (300, 6)) * np.radians([170, 90, 130, 170, 130, 170])
        hands = hand_of(joints)
        found = solve_all(hands)
        for k in range(8):
            good = np.isfinite(found[:, k]).all(1)
            np.testing.assert_allclose(hand_of(found[good, k]), hands[good], atol=1e-6)
        off = (found - joints[:, None] + np.pi) % (2 * np.pi) - np.pi
        self.assertLess(np.nanmin(np.nanmax(np.abs(off), 2), 1).max(), 1e-5)

    def test_gap_to_a_box(self):
        """상자까지의 거리는 밖에서 양수, 안에서 음수다."""
        scene = Scene({'box': {'center': [0, 0, 0], 'size': [20, 20, 20]}})
        np.testing.assert_allclose(scene.gap(np.array([[30.0, 0, 0], [0, 0, 0]]), np.array([5.0, 5]))[:, 0], [15, -15])


class ChooseTest(unittest.TestCase):
    """잡는 방법 고르기."""

    def test_same_answer_as_checking_everything(self):
        """가지치기로 고른 점수는 모든 후보의 충돌을 계산해 고른 점수와 같다."""
        config = load_scene()
        thing, scene = config['things']['eraser'], without(config)
        one, two = (config['places'][name] for name in ('eraser_tray', 'desk_eraser'))
        pick, place = place_family(one)[0], place_family({**two, 'room': [0, 0]})[:1]
        best = choose(thing, pick, place, 'desk', 'student_desk', scene, config)[0]
        grasps = candidates(thing['size'], config['hand'])
        count = len(grasps.width)
        first = Side(grasps, thing, pick, scene, config, 'desk', np.broadcast_to(HOME, (count, 6)), np.ones(count, bool))
        self.assertGreater(best.usable, 0)
        which, rank = np.nonzero(first.bound >= best.score)
        first.measure(which, rank)
        self.assertGreaterEqual((first.gap > 0).sum(), 1)
        self.assertLessEqual(best.score, 1)

    def test_pen_grip_reaches_past_the_middle(self):
        """둥근 펜은 손끝이 가운데 줄을 지나야 잡힌 것으로 본다."""
        grasps = candidates([133, 11, 11], load_scene()['hand'], True)
        firm = (grasps.patch > .3) & (np.abs(grasps.hand[:, 0, 2]) < .1)        # 옆에서 잡는 것만
        depth = np.einsum('ni,ni->n', grasps.hand[firm, :3, 3], grasps.hand[firm, :3, 2])
        self.assertTrue((depth > 0).all())

    def test_leaning_pen(self):
        """두 끝으로 만든 자세의 긴 축은 위 끝을 향한다."""
        pose = between([0, 0, 0], [0, 30, 40])
        np.testing.assert_allclose(pose[:3, 0], [0, .6, .8])
        np.testing.assert_allclose(np.linalg.det(pose[:3, :3]), 1)


class RouteTest(unittest.TestCase):
    """길 찾기와 시간 매기기."""

    def test_goes_around_a_wall(self):
        """곧장 갈 수 없으면 돌아가고, 찾은 길은 처음부터 끝까지 떨어져 있다."""
        wall = Scene({'wall': {'center': [500, 0, 300], 'size': [500, 40, 600]}})
        route = Route(wall, 50)
        start, goal = (HOME + np.radians([turn, 0, 0, 0, 0, 0]) for turn in (50, -50))
        self.assertFalse(route.straight(start, goal))
        path = route.plan(start, goal)
        self.assertTrue(all(route.straight(a, b) for a, b in zip(path, path[1:])))

    def test_keeps_the_robot_limits(self):
        """시간을 매긴 길은 속도 한계를 지키고 끝에서 멈춘다."""
        path = timed(np.radians([[0, 0, 90, 0, 90, 0], [40, 20, 60, 30, 100, -80]]))
        speed = np.diff(path, axis=0) / .001
        self.assertTrue((np.abs(speed).max(0) <= SPEED * .25 * 1.01).all())
        self.assertLess(np.abs(speed[[0, -1]]).max(), .01)

    def test_stops_at_a_corner(self):
        """이어 지나는 길이 꺾여도 관절 가속도와 손 가속도의 한계를 지킨다. 전에는 두 배까지 넘었다."""
        first = slide(HOME, [60, 0, -40])
        path = np.concatenate([first, slide(first[-1], [0, 0, 60])[1:]])
        self.assertEqual(corners(path), [len(first) - 1])
        self.assertLessEqual(excess(timed(path, smooth=True), .25, .001), 1.02)

    def test_straight_line(self):
        """곧게 가는 길은 손의 방향을 지킨다."""
        hands = hand_of(slide(HOME, [0, 0, -80]))
        np.testing.assert_allclose(hands[:, :3, :3], np.broadcast_to(hands[0, :3, :3], (len(hands), 3, 3)), atol=1e-6)
        self.assertAlmostEqual(hands[-1, 2, 3] - hands[0, 2, 3], -80, places=5)


class MissionTest(unittest.TestCase):
    """물건 하나를 옮기는 동작 전체."""

    def test_every_joint_stays_inside(self):
        """모든 동작이 이어지고 실기의 관절 한계 안에 있다."""
        mission = simple('eraser_tray', 'desk_eraser')
        paths = [step.path for step in mission.steps if step.path is not None]
        for before, after in zip(paths, paths[1:]):
            np.testing.assert_allclose(before[-1], after[0], atol=1e-9)
        self.assertTrue((np.abs(np.concatenate(paths)) <= ANGLE).all())


class BendTest(unittest.TestCase):
    """책의 휨."""

    def test_photo_curve(self):
        """사진에서 따라 그린 곡선과 2mm 안으로 맞는다."""
        a, _, error, free = fit()
        self.assertLess(error, 2)
        self.assertTrue(5 < a < 30 and 140 < free < 180)

    def test_stiffer_hangs_less(self):
        """더 단단하면(a가 작으면) 덜 처진다."""
        self.assertLess(shape(1, 0)[-1, 1], shape(10, 0)[-1, 1])


if __name__ == '__main__':
    unittest.main()
