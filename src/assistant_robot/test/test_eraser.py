"""지우개 갖다주기와 돌려놓기의 순서와 멈춤 조건을 가짜 로봇으로 확인한다."""
from pathlib import Path
import sys

import numpy as np
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT/'scripts'))
import eraser_give as give  # noqa: E402
import eraser_return as back  # noqa: E402

POSES = yaml.safe_load((ROOT/'src/assistant_robot/config/taught_poses.yaml').read_text())
POINTS = {k: (np.array(POSES['eraser_'+k]['tcp_base_mm_deg']), np.array(POSES['eraser_'+k]['joints_deg'])) for k in give.NAMES}
POINTS['home'] = np.array([367, 6, 215, 99, 180, 99.]), np.array([0, 0, 90, 0, 90, 0.])


class Fake:
    """이동한 위치 이름과 그리퍼 명령을 기록하는 로봇 겸 그리퍼."""

    def __init__(self, width):
        self.now, self.width, self.held, self.log, self.cfg = POINTS['home'][0], width, False, [], {}

    def ready(self, _): pass
    def check_joints(self, _): pass
    def verify_idle(self): pass

    def check_pose(self, target):
        assert np.allclose(self.now, target)

    def move(self, target):
        self.now = target
        self.log.append(next(k for k, p in POINTS.items() if np.allclose(p[0], target)))

    def joint(self, _, target): self.move(target)
    def line(self, target, _): self.move(target)

    def command(self, held, close_only=False):
        self.held = held
        self.log.append('close' if held else 'open')

    def read(self):
        return 0, int(self.held and self.width > give.CLOSE_MM), max(self.width, give.CLOSE_MM) if self.held else 96.


@pytest.mark.parametrize('steps,order', [
    (give.STEPS, 'open lift grasp close lift carry place open carry lift home'),
    (back.STEPS, 'open lift carry place close carry lift grasp open lift home')])
def test_order(monkeypatch, steps, order):
    monkeypatch.setattr(give.common.common, 'AUTO', True)
    for (_, _, end, _, _), (_, start, _, _, _) in zip(steps, steps[1:]):
        assert end == start
    fake = Fake(30.)
    give.common.run(fake, fake, dict(tcp='t'), POINTS, 0, steps, check_grip=False)
    assert ' '.join(fake.log) == order


@pytest.mark.parametrize('steps', [give.STEPS, back.STEPS])
def test_auto_finishes_without_grip_signal(monkeypatch, steps):
    """잡음 신호가 없어도 멈추지 않고 HOME까지 간다."""
    monkeypatch.setattr(give.common.common, 'AUTO', True)
    fake = Fake(0.)
    give.common.run(fake, fake, dict(tcp='t'), POINTS, 0, steps, check_grip=False)
    assert fake.log[-1] == 'home' and fake.log.count('open') == 2


def test_stops_if_hand_does_not_open(monkeypatch):
    """그리퍼가 안 열렸으면 지우개로 내려가지 않는다."""
    monkeypatch.setattr(give.common.common, 'AUTO', True)
    fake = Fake(30.)
    fake.read = lambda: (0, 0, 40.)
    with pytest.raises(RuntimeError, match='예상과 다름'):
        give.common.run(fake, fake, dict(tcp='t'), POINTS, 0, give.STEPS, check_grip=False)
    assert fake.log == ['open']
