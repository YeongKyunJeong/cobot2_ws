"""실기에서 읽힌 그리퍼 값으로 잡힘 판정을 시험한다. 실제 그리퍼에는 접근하지 않는다."""
import pytest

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
