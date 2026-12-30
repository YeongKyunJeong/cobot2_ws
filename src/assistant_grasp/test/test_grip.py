"""실기에서 읽힌 그리퍼 값으로 잡힘 판정을 시험한다. 실제 그리퍼에는 접근하지 않는다."""
import numpy as np
import pytest

from assistant_grasp.shelf import find_spine
from assistant_grasp.gripper import closing_push
from assistant_grasp.real import Worker, squeeze


class Hand:
    """real(mm)에서 막히는 물건을 쥐는 가짜 그리퍼. real이 없으면 빈손이다."""

    def __init__(self, real):
        """빈손이면 real은 None이다."""
        self.real, self.asked = real, []

    def __call__(self, config, width):
        """시킨 폭에 닿기 전에 막히면 잡음이라고 한다. 빈손이면 실물처럼 시킨 폭보다 조금 더 닫힌다."""
        self.asked.append(width)
        held = self.real is not None and self.real > width + .5
        return {'width_mm': self.real if held else width - .6, 'gripped': held, 'busy': False}


@pytest.mark.parametrize('size, real, good', [
    (76, 72.2, True), (50, 43.7, True), (11, 5.9, True),          # 12월 29일 실기: 지우개, 보드마카 지우개, 네임펜
    (76, None, False), (50, None, False), (11, None, False),      # 헛잡음
    (11, .8, False), (50, 60, False)])                            # 손가락끼리 닿음, 다른 물건에 걸림
def test_grip_decision(size, real, good):
    """실제로 쥔 것은 잡음으로, 헛잡은 것은 실패로 보고 다시 벌린다."""
    hand = Hand(real)
    worker = Worker(None, {'gripper': {}}, 10, grip=hand)
    worker.opened = size + 20
    assert worker.close(size) == good
    assert (hand.asked[-1] == size + 20) != good


@pytest.mark.parametrize('size', [10, 11, 26, 28, 50, 76])
def test_empty_close_stays_above_floor(size):
    """헛잡아 끝까지 닫혀도 손끝이 바닥 여유(4mm)보다 적게 내려간다."""
    assert squeeze(size) >= 6 and closing_push(size, max(size - squeeze(size), 0)) < 4


def test_spine_is_found_when_pages_fan_out():
    """윗부분이 벌어져 종이 윗면이 책등보다 넓게 보여도 책등을 찾는다. 누운 책은 그대로 거절한다."""
    random = np.random.default_rng(0)
    spine = np.c_[random.normal(694, .5, 3000), random.uniform(-175, -165, 3000), random.uniform(5, 300, 3000)]
    pages = np.c_[random.uniform(694, 890, 9000), random.uniform(-195, -130, 9000), random.normal(303, .5, 9000)]
    points = np.r_[spine, pages]
    found = find_spine(points, np.ones(len(points), bool))
    assert np.abs(found.center - [694, -170, 152]).max() < 5 and found.lean < 3
    with pytest.raises(ValueError, match='서 있지'):
        find_spine(pages, np.ones(len(pages), bool))


@pytest.mark.parametrize('needs, forces', [(10, [10]), (25, [10, 25]), (99, [10, 25, 40])])
def test_stuck_gripper_is_opened_harder_or_stops(needs, forces):
    """안 열리면 힘을 올리고, 끝내 안 열리면 물건을 쥔 채 손을 빼지 않고 멈춘다. 12월 30일 실기에서 5.1mm에 머물렀다."""
    asked = []

    def grip(config, width):
        """needs(N)보다 약하면 쥔 폭 그대로다."""
        asked.append(config['force'])
        return {'width_mm': width if config['force'] >= needs else 5.1, 'gripped': False, 'busy': False}
    worker = Worker(None, {'gripper': {}}, 40, grip=grip)
    if needs > 40:
        with pytest.raises(RuntimeError, match='열리지 않아'):
            worker.release(50)
    else:
        assert worker.release(50)['width_mm'] == 50
    assert asked == forces
