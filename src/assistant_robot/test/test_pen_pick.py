"""펜 옮기기 순서, 빈손 판정, 이어서 하기를 가짜 로봇으로 확인한다."""
from pathlib import Path
import sys

import numpy as np
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT/'scripts'))
import pen_pick as pen  # noqa: E402

POSES = yaml.safe_load((ROOT/'src/assistant_robot/config/taught_poses.yaml').read_text())
POINTS = {k: (np.array(POSES['pen_'+k]['tcp_base_mm_deg']), np.array(POSES['pen_'+k]['joints_deg'])) for k in pen.NAMES+pen.BACK_NAMES}
POINTS['exit'] = pen.common.front_pose(POINTS['holder_tilt'][0], pen.EXIT_MM), np.zeros(6)
POINTS['home'] = np.array([367, 6, 215, 99, 180, 99.]), np.array([0, 0, 90, 0, 90, 0.])


class Fake:
    def __init__(self, width=9., here='home'):
        self.now, self.pen, self.held, self.log, self.cfg = POINTS[here][0], width, False, [], {}

    def ready(self, _): pass
    def check_joints(self, _): pass
    def verify_idle(self): pass
    def pose(self): return self.now

    def check_pose(self, target):
        assert np.allclose(self.now, target)

    def joint(self, _, target):
        self.now = target
        self.log.append('J')

    def line(self, target, _):
        self.now = target
        self.log.append(self.cfg['line_speed_mm_s'])

    def command(self, held, close_only=False):
        self.held = held
        self.log.append('close' if held else 'open')

    def read(self):
        return 0, int(self.held and self.pen > pen.CLOSE_MM), max(self.pen, pen.CLOSE_MM) if self.held else 96.



@pytest.fixture(autouse=True)
def no_wait(monkeypatch):
    monkeypatch.setattr('builtins.input', lambda _: '')
    monkeypatch.setattr(pen.common, 'AUTO', False)


@pytest.mark.parametrize('steps', [pen.STEPS, pen.BACK_STEPS])
def test_steps_are_connected(steps):
    for (_, _, end, _, _), (_, start, _, _, _) in zip(steps, steps[1:]):
        assert end == start
    assert steps[0][1] == steps[-1][2] == 'home'


def test_return_order_without_enter(monkeypatch):
    monkeypatch.setattr(pen.common, 'AUTO', True)
    fake = Fake(width=7.4)
    pen.run(fake, fake, dict(tcp='t'), POINTS, 0, pen.BACK_STEPS)
    assert fake.log == ['open', 'J', 50., 'close', 50., 'J', 50., 'open', 50., 'J']
    assert POINTS['exit'][0][2] > POINTS['holder_tilt'][0][2]+50


def test_return_from_tilt_with_open_hand():
    fake = Fake(here='holder_tilt')
    pen.run(fake, fake, dict(tcp='t'), POINTS, pen.find_step('holder_tilt', False, pen.BACK_STEPS), pen.BACK_STEPS)
    assert fake.log == [50., 'J']


@pytest.mark.parametrize('lost_at,done', [('place', True), ('carry', False)])
def test_pen_slip_only_allowed_at_release(lost_at, done):
    fake = Fake(width=7.4)
    joint, line = fake.joint, fake.line

    def slip(move):
        def moved(target_or_q, target):
            move(target_or_q, target)
            if np.allclose(fake.now, POINTS[lost_at][0]) and fake.held:
                fake.pen = 0.
        return moved
    fake.joint, fake.line = slip(joint), slip(line)
    if done:
        pen.run(fake, fake, dict(tcp='t'), POINTS)
        assert np.allclose(fake.now, POINTS['home'][0])
    else:
        with pytest.raises(RuntimeError, match='예상과 다름'):
            pen.run(fake, fake, dict(tcp='t'), POINTS)


def test_cycle_order():
    fake = Fake()
    pen.run(fake, fake, dict(tcp='t'), POINTS)
    assert fake.log == ['open', 'J', 50., 'close', 50., 'J', 50., 'open', 100., 'J']
    assert np.allclose(fake.now, POINTS['home'][0])


def test_no_signal_needs_operator(monkeypatch):
    fake = Fake(width=0.)
    pen.run(fake, fake, dict(tcp='t'), POINTS)  # 사람이 Enter로 확인하면 이어 간다.
    assert np.allclose(fake.now, POINTS['home'][0])
    fake = Fake(width=0.)
    monkeypatch.setattr(pen.common, 'AUTO', True)
    with pytest.raises(RuntimeError, match='잡음 신호가 없음'):
        pen.run(fake, fake, dict(tcp='t'), POINTS)
    assert np.allclose(fake.now, POINTS['grasp'][0])


def test_auto_judges_by_width_when_there_is_no_signal(monkeypatch):
    """main이 자동일 때처럼 폭의 한도를 주면, 신호가 없어도 폭이 맞으면 끝까지 가고 빈손이면 멈춘다."""
    monkeypatch.setattr(pen.common, 'AUTO', True)
    for width, end in ((4.4, 'home'), (2.7, 'grasp')):
        fake = Fake(width=width)
        fake.read = lambda fake=fake, width=width: (0, 0, width if fake.held else 96.)
        try:
            pen.run(fake, fake, dict(tcp='t'), POINTS, least=pen.HELD_MM)
        except pen.EmptyHand:
            assert end == 'grasp'
        assert np.allclose(fake.now, POINTS[end][0])


def test_dropped_pen_is_noticed():
    fake = Fake()
    fake.held = True
    pen.check_hand(fake, (1, 9.))
    fake.pen = 0.
    with pytest.raises(RuntimeError, match='예상과 다름'):
        pen.check_hand(fake, (1, 9.))


@pytest.mark.parametrize('here,held,log', [('carry', True, [50., 'open', 100., 'J']), ('carry', False, ['J']),
                                           ('place', False, [100., 'J']), ('place', True, ['open', 100., 'J'])])
def test_resume(here, held, log):
    fake = Fake(here=here)
    fake.held = held
    assert pen.locate(fake, POINTS) == here
    pen.run(fake, fake, dict(tcp='t'), POINTS, pen.find_step(here, held))
    assert fake.log == log


def test_unknown_position_is_refused():
    fake = Fake()
    fake.now = POINTS['carry'][0]+[0, 0, 5, 0, 0, 0]
    with pytest.raises(ValueError, match='저장한 위치'):
        pen.locate(fake, POINTS)
