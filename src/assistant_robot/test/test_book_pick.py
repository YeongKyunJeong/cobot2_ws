"""책 잡기 순서와 빈손 판정을 가짜 로봇으로 확인한다."""
import importlib.util
from pathlib import Path

import numpy as np
import pytest

spec = importlib.util.spec_from_file_location('book_pick', Path(__file__).resolve().parents[3]/'scripts/book_pick.py')
book = importlib.util.module_from_spec(spec)
spec.loader.exec_module(book)
GRASP = np.array([838.243, -80.854, 290.162, 169.522, -140.687, -103.81])
CARRY = np.array([521.318, -461.723, 302.522, 93.217, -144.833, -153.284])
PLACE = np.array([533.681, -249.204, 124.145, 86.924, -151.443, 172.187])


class Fake:
    def __init__(self, width=4.8, grip=1):
        self.log, self.state = [], (0, grip, width)

    def __getattr__(self, name):
        def record(*args, **kwargs):
            if name in ('command', 'joint', 'line'):
                self.log.append((name, args[0]))
        return record

    def read(self):
        return self.state


def run(monkeypatch, stage, fake):
    monkeypatch.setattr('builtins.input', lambda _: '')
    poses = book.targets({k: dict(tcp_base_mm_deg=v) for k, v in (
        ('book_grasp_rough', GRASP), ('book_carry', CARRY), ('book_place', PLACE))})
    points = {k: (v, np.zeros(6)) for k, v in poses.items()}
    points['home'] = np.array([367, 6, 215, 99, 180, 99.]), np.zeros(6)
    stage(fake, fake, dict(tcp='t'), points)
    return poses


def test_front_is_100_mm_behind_and_above():
    front = book.front_pose(GRASP)
    assert np.linalg.norm(front[:3]-GRASP[:3]) == pytest.approx(100)
    assert front[0] < GRASP[0] and front[2] > GRASP[2]
    assert np.allclose(front[3:], GRASP[3:])


def test_pick_order(monkeypatch):
    fake = Fake()
    run(monkeypatch, book.pick, fake)
    assert [n for n, _ in fake.log] == ['command', 'joint', 'line', 'command']
    assert fake.log[0][1] is False and fake.log[-1][1] is True
    assert np.allclose(fake.log[2][1], GRASP)


@pytest.mark.parametrize('width,grip', [(3., 1), (4.8, 0)])
def test_empty_hand_is_rejected(monkeypatch, width, grip):
    with pytest.raises(ValueError, match='잡지 못함'):
        run(monkeypatch, book.pick, Fake(width, grip))


def test_cycle_order(monkeypatch):
    fake = Fake()
    run(monkeypatch, book.cycle, fake)
    assert [n for n, _ in fake.log] == ['command', 'joint', 'line', 'command', 'line', 'line', 'joint', 'line', 'command']
    assert [v for n, v in fake.log if n == 'command'] == [False, True, False]
    grasp, lift, pull, place = (v[:3] for n, v in fake.log if n == 'line')
    assert np.allclose(lift-grasp, [0, 0, 10]) and np.allclose(pull-grasp, [-250, 0, 50])
    assert np.allclose(place, PLACE[:3])


def test_resume_from_pull_skips_earlier_moves(monkeypatch):
    fake = Fake()
    pull = book.targets({k: dict(tcp_base_mm_deg=v) for k, v in (
        ('book_grasp_rough', GRASP), ('book_carry', CARRY), ('book_place', PLACE))})['pull']
    fake.pose = lambda: pull
    run(monkeypatch, book.resume, fake)
    assert [n for n, _ in fake.log] == ['joint', 'line', 'command']
    assert fake.log[-1][1] is False


def test_resume_rejects_unknown_position(monkeypatch):
    fake = Fake()
    fake.pose = lambda: GRASP+[0, 0, 5, 0, 0, 0]
    with pytest.raises(ValueError, match='멈춤 지점이 아님'):
        run(monkeypatch, book.resume, fake)
    assert fake.log == []


def test_auto_does_not_wait_but_still_checks_grip(monkeypatch):
    def no_input(_):
        raise AssertionError('입력을 기다리면 안 됨')
    monkeypatch.setattr(book, 'AUTO', True)
    good, empty = Fake(), Fake(3.)
    poses = book.targets({k: dict(tcp_base_mm_deg=v) for k, v in (
        ('book_grasp_rough', GRASP), ('book_carry', CARRY), ('book_place', PLACE))})
    points = {k: (v, np.zeros(6)) for k, v in poses.items()}
    points['home'] = np.zeros(6), np.zeros(6)
    monkeypatch.setattr('builtins.input', no_input)
    book.cycle(good, good, dict(tcp='t'), points)
    assert len(good.log) == 9
    with pytest.raises(ValueError, match='잡지 못함'):
        book.cycle(empty, empty, dict(tcp='t'), points)
    assert len(empty.log) == 4


def test_empty_hand_never_lifts(monkeypatch):
    fake = Fake(3.)
    with pytest.raises(ValueError, match='잡지 못함'):
        run(monkeypatch, book.cycle, fake)
    assert [n for n, _ in fake.log] == ['command', 'joint', 'line', 'command']


def test_back_opens_before_leaving(monkeypatch):
    fake = Fake()
    poses = run(monkeypatch, book.back, fake)
    assert [n for n, _ in fake.log] == ['command', 'line', 'joint']
    assert fake.log[0][1] is False and np.allclose(fake.log[1][1], poses['front'])


def test_home_from_place(monkeypatch):
    fake = Fake()
    run(monkeypatch, book.return_home, fake)
    assert [n for n, _ in fake.log] == ['line', 'line', 'joint']


def test_pen_settings_are_not_changed():
    cfg = dict(open_mm=90., close_mm=13., force_n=40., held_mm=15.)
    new = book.settings(cfg)
    assert (new['open_mm'], new['close_mm'], new['held_mm']) == (96., 3., None)
    assert cfg['close_mm'] == 13.
