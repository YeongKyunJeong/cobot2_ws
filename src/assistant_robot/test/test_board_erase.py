"""보드 지우개의 ㄹ자 경로, 높이 측정, 놓침 판정을 가짜 로봇으로 확인한다."""
from pathlib import Path
import sys
from types import SimpleNamespace

import numpy as np
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT/'scripts'))
import board_erase as erase  # noqa: E402

POSES = yaml.safe_load((ROOT/'src/assistant_robot/config/taught_poses.yaml').read_text())
HOME = dict(home_joints_deg=[0, 0, 90, 0, 90, 0], home_tcp_base_mm_deg=[367, 6, 215, 99, 180, 99])


class Fake:
    """TCP 높이가 surface보다 낮으면 1 mm당 3 N으로 미는 보드."""
    def __init__(self, surface=50., grip=1):
        self.now, self.surface, self.grip = np.array(HOME['home_tcp_base_mm_deg'], float), surface, grip
        self.moves, self.log, self.width, self.soft = [], [], 96., False

    def ready(self, _): pass
    def check_home(self, _): pass
    def check_joints(self, _): pass
    def verify_idle(self): pass
    def pose(self): return self.now.copy()
    def joints(self): return HOME['home_joints_deg'] if np.allclose(self.now, HOME['home_tcp_base_mm_deg']) else [9]*6

    def check_pose(self, target):
        assert np.allclose(self.now, target)

    def joint(self, _, target):
        self.now = np.array(target, float)
        self.log.append('joint')

    def motion(self, name, kind, pos, **_):
        self.now = np.array(pos, float)
        self.moves.append((self.now.copy(), self.soft))
        self.log.append('line')

    def call(self, name, kind, **_):
        if name.endswith('task_compliance_ctrl'):
            self.soft = True
        if name.endswith('release_compliance_ctrl'):
            assert self.now[2] > self.surface+3, '눌린 채 순응제어를 끄면 안 됨'
            self.soft = False
        return SimpleNamespace(tool_force=[0, 0, 1+max(0., self.surface-self.now[2])*3, 0, 0, 0])

    def command(self, held, close_only=False):
        self.width = 44. if held else 96.
        self.log.append('close' if held else 'open')

    def read(self):
        return 0, self.grip if self.width < 90 else 0, self.width


def job(monkeypatch, tmp_path, fake):
    monkeypatch.setattr('builtins.input', lambda _: '')
    monkeypatch.setattr(erase.time, 'sleep', lambda _: None)
    monkeypatch.setattr(erase, 'HEIGHTS', tmp_path/'h.yaml')
    monkeypatch.setattr(erase.common, 'AUTO', False)
    made = erase.Eraser(fake, fake, dict(tcp='t', probe_stiffness=[1]*6, surface=[[0, 0, 1], [1, 0, 1], [0, 1, 1], [1, 1, 1]]), HOME, POSES)
    made.above_joints = np.zeros(6)
    return made


def test_zigzag_covers_corners_in_order():
    corners = [[0, 60, 0], [100, 60, 0], [0, 0, 0], [100, 0, 0]]
    path = erase.zigzag(corners, [1, 2, 3, 4], rows=3)
    assert path[:, :2].tolist() == [[0, 60], [100, 60], [100, 30], [0, 30], [0, 0], [100, 0]]
    assert path[[0, 1, -2, -1], 2].tolist() == [1, 2, 3, 4]
    with pytest.raises(ValueError):
        erase.zigzag(corners, [0]*4, rows=4)


def test_measure_uses_compliance_and_saves(monkeypatch, tmp_path):
    fake = Fake()
    job(monkeypatch, tmp_path, fake).measure()
    heights = yaml.safe_load((tmp_path/'h.yaml').read_text())['heights_mm']
    assert np.allclose(heights, 50-5/3, atol=.6)
    assert not fake.soft and fake.log[0] == 'open'
    assert fake.width == 44. and fake.now[2] > 50+20, '지우개를 잡은 채 보드 위에서 기다려야 함'


def test_measure_then_cycle_while_holding(monkeypatch, tmp_path):
    fake = Fake(grip=0)
    work = job(monkeypatch, tmp_path, fake)
    fake.now, fake.width = work.corners[3].copy(), 42.5
    work.measure()
    assert not {'open', 'close', 'joint'} & set(fake.log)
    again = job(monkeypatch, tmp_path, fake)
    again.cycle(np.full(5, 49.))
    assert [x for x in fake.log if x != 'line'] == ['open', 'joint']


@pytest.mark.parametrize('width,ok', [(42.5, True), (20., False)])
def test_home_with_closed_hand_never_opens_first(monkeypatch, tmp_path, width, ok):
    fake = Fake(grip=0)
    work = job(monkeypatch, tmp_path, fake)
    fake.width = width
    if ok:
        work.measure()
        assert fake.width == 42.5 and fake.log[0] == 'joint'
    else:
        with pytest.raises(RuntimeError, match='잡은 폭이 아님'):
            work.measure()
        assert not fake.log
    assert 'open' not in fake.log


def test_holding_outside_the_board_is_refused(monkeypatch, tmp_path):
    fake = Fake()
    work = job(monkeypatch, tmp_path, fake)
    fake.now, fake.width = work.corners[3]+[60, 0, 0, 0, 0, 0], 42.5
    with pytest.raises(RuntimeError, match='자동으로 돌려놓지'):
        work.measure()
    assert not fake.moves


def test_cycle_wipes_without_compliance_and_returns(monkeypatch, tmp_path):
    fake = Fake()
    work = job(monkeypatch, tmp_path, fake)
    work.cycle(np.full(5, 49.))
    assert not any(soft for _, soft in fake.moves)
    wiped = [p for p, _ in fake.moves if np.isclose(p[2], 49.)]
    assert len(wiped) == 2*erase.ROWS+1
    assert np.allclose(wiped[-1], wiped[-3]) and np.allclose(wiped[-1][:2], work.corners[2, :2])
    assert [x for x in fake.log if x in ('open', 'close', 'joint')] == ['open', 'joint', 'close', 'open', 'joint']
    assert np.allclose(fake.now, HOME['home_tcp_base_mm_deg'])


def test_too_much_force_lifts(monkeypatch, tmp_path):
    fake = Fake()
    work = job(monkeypatch, tmp_path, fake)
    with pytest.raises(RuntimeError, match='넘어 들어 올림'):
        work.cycle(np.full(5, 50-(erase.LIMIT_N+3)/3))  # 가짜 보드는 1 mm에 3 N이라 한계보다 3 N 세다
    assert fake.now[2] == pytest.approx(work.travel()) and fake.width == 44.


def test_no_grip_signal_needs_operator(monkeypatch, tmp_path):
    fake = Fake(grip=0)
    work = job(monkeypatch, tmp_path, fake)
    monkeypatch.setattr(erase.common, 'AUTO', True)
    with pytest.raises(RuntimeError, match='잡음 신호가 없음'):
        work.measure()
    assert np.allclose(fake.now, work.grasp)


def test_auto_cycle_without_signal_checks_force(monkeypatch, tmp_path):
    fake = Fake(grip=0)
    work = job(monkeypatch, tmp_path, fake)
    monkeypatch.setattr(erase.common, 'AUTO', True)
    work.cycle(np.full(5, 49.))
    assert np.allclose(fake.now, HOME['home_tcp_base_mm_deg'])
    empty = Fake(surface=30., grip=0)
    work = job(monkeypatch, tmp_path, empty)
    monkeypatch.setattr(erase.common, 'AUTO', True)
    with pytest.raises(RuntimeError, match='보드에 댔는데'):
        work.cycle(np.full(5, 49.))
    assert empty.now[2] == pytest.approx(work.travel())


def test_lost_eraser_stops(monkeypatch, tmp_path):
    fake = Fake()
    work = job(monkeypatch, tmp_path, fake)
    work.held = 1, 44.
    fake.width = 40.
    with pytest.raises(RuntimeError, match='놓친'):
        work.move(work.above, 10)
    assert not fake.moves


def test_heights_are_checked():
    good = np.array([51., 52., 50., 51., 51.])
    erase.check_heights(good, good)
    with pytest.raises(ValueError, match='10 mm'):
        erase.check_heights(good+11, good)
    with pytest.raises(ValueError, match='가운데'):
        erase.check_heights(good+[0, 0, 0, 0, 3], good)
