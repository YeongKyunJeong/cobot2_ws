"""책꽂이를 보는 자세, 책 재기, 잡는 자세 옮기기, 사진을 못 받아도 HOME으로 돌아오는지 확인한다."""
from pathlib import Path
import sys

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT/'scripts'))
import book_vision as bv  # noqa: E402

CAMERA = bv.camera_in_tcp('GripperDA_v1')


@pytest.mark.parametrize('distance,tilt', bv.VIEWS)
def test_camera_looks_at_book(distance, tilt):
    from eraser_vision import matrix
    eye = matrix(bv.view_pose(distance, tilt, CAMERA))@CAMERA
    assert np.allclose(eye[:3, 3]+distance*eye[:3, 2], bv.AIM_MM, atol=.01)
    assert np.degrees(np.arccos(-eye[2, 2])) == pytest.approx(tilt, abs=.01)


class Fake:
    """이동과 촬영을 기록하는 로봇 겸 카메라."""

    def __init__(self, bad=None):
        self.cfg, self.log, self.now, self.bad = dict(tcp='t'), [], 0, bad

    def ready(self, _): pass
    def check_joints(self, joints): assert joints == self.now

    def joint(self, joints, _):
        self.now = joints
        self.log.append(joints)

    def shoot(self, _):
        if self.now == self.bad:
            raise ValueError('카메라가 안 들어옴')
        return ()


@pytest.mark.parametrize('bad,log', [(None, [1, 2, 3, 0]), (2, [1, 2, 0])])
def test_returns_home(monkeypatch, bad, log):
    monkeypatch.setattr(bv.common.common, 'AUTO', True)
    monkeypatch.setattr(bv, 'keep', lambda *_, folder: None)
    fake, points = Fake(bad), {'home': (0, 0), 'view1': (1, 1), 'view2': (2, 2), 'view3': (3, 3)}
    if bad:
        with pytest.raises(ValueError, match='카메라'):
            bv.shoot(fake, fake, points, ['view1', 'view2', 'view3'])
    else:
        bv.shoot(fake, fake, points, ['view1', 'view2', 'view3'])
    assert fake.log == log


TAUGHT = np.array([838.243, -80.854, 290.162, 169.522, -140.687, -103.81])


def book(move=np.eye(4)):
    """앞표지가 -Y를 보고 16도 기운 책을 점으로 만들어 move만큼 옮긴다. 반환: (점들, 영역, 앞표지 자세)."""
    from scipy.spatial.transform import Rotation
    pose = np.eye(4)
    c, s = np.cos(np.radians(16)), np.sin(np.radians(16))
    pose[:3, :3], pose[:3, 3] = np.c_[[1, 0, 0], [0, s, c], [0, -c, s]], [685, -74, 295]
    pose = move@pose
    x, y = np.meshgrid(np.arange(0, 220.5, 1.5), np.arange(-230, .5, 1.5))
    points = np.stack([x, y, np.random.default_rng(1).normal(0, .8, x.shape)], -1)@pose[:3, :3].T+pose[:3, 3]
    assert Rotation.from_matrix(pose[:3, :3]).magnitude() > 0
    return points, np.ones(x.shape, bool), pose


def shifted(xyz=(0, 0, 0), yaw=0., lean=0.):
    from scipy.spatial.transform import Rotation
    move, base = np.eye(4), np.array([685., -74, 295])
    move[:3, :3] = Rotation.from_euler('zx', [yaw, lean], degrees=True).as_matrix()
    move[:3, 3] = base+xyz-move[:3, :3]@base
    return move


@pytest.mark.parametrize('move', [shifted(), shifted((-30, 20, 0)), shifted((-10, 15, -3), 5, 6), shifted((0, 0, 3), -4, -8)])
def test_grasp_follows_book(move):
    from assistant_robot.pen_path import angle
    from eraser_vision import matrix
    ref, now = (bv.cover(*book(m)[:2]) for m in (np.eye(4), move))
    got, want = bv.new_grasp(TAUGHT, ref, now), move@matrix(TAUGHT)
    assert np.linalg.norm(got[:3]-want[:3, 3]) < 2
    assert np.degrees(np.arccos(np.clip((np.trace(matrix(got)[:3, :3].T@want[:3, :3])-1)/2, -1, 1))) < 1
    assert angle(got, got) < .1


def test_curled_cover_measures_the_same():
    points, mask, pose = book()
    flat = bv.cover(points, mask)
    x = np.arange(0, 220.5, 1.5)
    curl = np.where(x > 130, ((x-130)/90)**2*25, 0)  # 먼 쪽이 바깥으로 25 mm 벌어진다.
    bent = bv.cover(points+curl[None, :, None]*pose[:3, 2], mask)
    assert np.linalg.norm(bent[:3, 3]-flat[:3, 3]) < 2
    assert np.degrees(np.arccos(np.clip(bent[:3, 2]@flat[:3, 2], -1, 1))) < 1


def test_refuses_far_or_hidden_book():
    ref = bv.cover(*book()[:2])
    with pytest.raises(ValueError, match='달라짐'):
        bv.new_grasp(TAUGHT, ref, shifted((-150, 0, 0))@ref)
    with pytest.raises(ValueError, match='달라짐'):
        bv.new_grasp(TAUGHT, ref, shifted(lean=25)@ref)
    points, mask, _ = book()
    mask[:, 90:] = False
    with pytest.raises(ValueError, match='가로'):
        bv.cover(points, mask)


def test_two_views_must_agree():
    points, mask, _ = book()
    ref = bv.cover(points, mask)
    refs, none = {k: ref.tolist() for k in bv.USED}, np.full((1, 3), np.nan)
    assert np.allclose(bv.decide(TAUGHT, refs, {k: (ref, none, None) for k in bv.USED})[:3], TAUGHT[:3], atol=.01)
    with pytest.raises(ValueError, match='두 번 잰'):
        bv.decide(TAUGHT, refs, {'view1': (shifted((20, 0, 0))@ref, none, None), 'view2': (ref, none, None)})


def test_object_in_finger_way():
    from eraser_vision import matrix
    way = matrix(TAUGHT)
    spot = np.random.default_rng(1).uniform([52, -8, -60], [68, 8, 10], (100, 3))
    bv.check_fingers(TAUGHT, book()[0])
    with pytest.raises(ValueError, match='손가락'):
        bv.check_fingers(TAUGHT, spot@way[:3, :3].T+way[:3, 3])


@pytest.mark.parametrize('trouble,log', [(None, [1, 2]), ('measure', [1, 2, 0]), ('check', [1, 2, 0])])
def test_goes_to_the_book_without_passing_home(monkeypatch, trouble, log):
    """책을 찾으면 마지막으로 찍은 자리에 머물고, 재지 못했거나 갈 수 없으면 HOME으로 돌아온다."""
    def fail(name):
        if trouble == name:
            raise ValueError(name)
        return name
    monkeypatch.setattr(bv.common.common, 'AUTO', True)
    monkeypatch.setattr(bv, 'keep', lambda *_, folder: None)
    monkeypatch.setattr(bv, 'measure', lambda *_: fail('measure'))
    monkeypatch.setattr(bv, 'decide', lambda taught, refs, seen: sorted(seen))
    fake, points = Fake(), {'home': (0, 0), 'view1': (1, 1), 'view2': (2, 2)}
    fake.shoot = lambda _: (0, 0, 0, np.zeros(6))
    find = lambda: bv.find_book(fake, fake, points, np.eye(4), None, None, dict(covers={}), lambda grasp: fail('check'))  # noqa: E731
    if trouble:
        with pytest.raises(ValueError, match=trouble):
            find()
    else:
        assert find() == (['view1', 'view2'], 'check')
    assert fake.log == log
