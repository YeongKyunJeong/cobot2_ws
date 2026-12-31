"""피해 가는 지우개 갖다주기(실험)를 가짜 로봇과 가짜 카메라로 끝까지 돌려, 움직이는 내내 물건에 닿지 않는지 확인한다."""
from pathlib import Path
import sys
from types import SimpleNamespace as N

import numpy as np
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT/'scripts'), str(ROOT/'src/assistant_grasp'), str(ROOT/'src/assistant_hmi')]
import eraser_route as er  # noqa: E402
import eraser_vision as ev  # noqa: E402
from assistant_grasp.reach import Scene, clearance, hand_of, near_turns, solve_all  # noqa: E402

CONFIG = ev.CONFIG
POSES = yaml.safe_load((CONFIG/'taught_poses.yaml').read_text())
HOME = yaml.safe_load((CONFIG/'m0609_home.yaml').read_text())
SAVED = yaml.safe_load((CONFIG/'view_poses.yaml').read_text())
REF = yaml.safe_load(ev.REF.read_text())
CAMERA = ev.camera_in_tcp('GripperDA_v1')
LENS = np.array([[910., 0, 640], [0, 910, 360], [0, 0, 1]])
Q_HOME = np.array(HOME['home_joints_deg'], float)
Q_BASE = np.array(SAVED['desk_all']['joints_deg'], float)
# 지우개 위(445, -110)와 놓을 곳 위(217, -253) 사이에 놓은 높은 물건
WALL = {'컵': dict(center=[365, -235, 100], size=[40, 40, 200])}


def fk(joints):
    from scipy.spatial.transform import Rotation
    hand = hand_of(np.radians(joints)[None])[0]
    return np.r_[hand[:3, 3]-28*hand[:3, 2], Rotation.from_matrix(hand[:3, :3]).as_euler('ZYZ', degrees=True)]


class World:
    """책상과 물건, 로봇, 집게, 카메라를 흉내 낸다. 움직일 때마다 실제 물건과의 거리를 잰다."""

    def __init__(self, extra=(), xy=None, yaw=None, slip=False, start=Q_HOME):
        self.boxes = {**er.fixed_boxes(), **dict(extra)}
        self.xy, self.yaw = np.array(REF['xy'] if xy is None else xy, float), REF['yaw'] if yaw is None else yaw
        self.q, self.width, self.held, self.slip = np.array(start, float), 96., None, slip
        self.gaps, self.moves, self.photos, self.floor = [], [], 0, 1.
        self.cfg = dict(tcp='GripperDA_v1')
        self.client = N(close=lambda: None)

    # 로봇
    def call(self, name, kind, **k):
        if name.endswith('fkin'):
            return N(conv_posx=fk(np.array(k['pos'], float)))
        hand = ev.matrix(np.array(k['pos'], float))
        hand[:3, 3] += 28*hand[:3, 2]
        answers = near_turns(solve_all(hand[None])[0], np.radians(Q_HOME))
        far = np.where(np.isfinite(answers).all(1), abs(np.nan_to_num(answers)-np.radians(Q_HOME)).sum(1), np.inf)
        return N(conv_posj=np.degrees(answers[far.argmin()]) if far.min() < np.inf else [999.]*6)

    def pose(self): return fk(self.q)
    def ready(self, tcp): assert tcp == self.cfg['tcp']

    def check_pose(self, target):
        assert np.linalg.norm(self.pose()[:3]-target[:3]) < .5

    def check_joints(self, joints):
        if abs(self.q-joints).max() > .5:
            raise ValueError('unexpected joint configuration')

    def feel(self, path):
        """지나가는 자세마다 고정된 물건, 자기 몸과의 거리를 적는다. 손끝은 바닥에 가까워도 된다."""
        path = np.radians(path)
        near = clearance(path, self.width, Scene(self.boxes), ('desk', 'mat'), None if self.held is None else (self.held, 0.))
        self.gaps.append((float(near.min()), float(er.self_gap(path, self.width).min())))

    def joint(self, joints, target, radius=0.):
        self.feel(np.linspace(self.q, joints, 60))
        assert np.linalg.norm(fk(joints)[:3]-target[:3]) < 1
        self.q = np.array(joints, float)
        self.moves.append('J')

    def line(self, target, slow, radius=0.):
        path = [self.q]
        for t in np.linspace(0, 1, 20)[1:]:
            pose = np.r_[self.pose()[:3]*(1-t)+np.asarray(target)[:3]*t, target[3:]]
            path.append(np.array(self.call('ikin', None, pos=pose).conv_posj))
        assert abs(np.diff(path, axis=0)).max() < 15
        self.feel(np.array(path))
        self.q = path[-1]
        self.moves.append('L')

    # 집게
    def read(self): return 0, 0, self.width
    def verify_idle(self): pass

    def command(self, held, close_only=False):
        if held:
            assert np.linalg.norm(self.pose()[:2]-self.xy) < 25 and self.pose()[2] < 40
            self.width = 23.5
            if not self.slip:
                from assistant_grasp.choose import pose_at
                self.grip = np.linalg.inv(hand_of(np.radians(self.q)[None])[0])@pose_at([*self.xy, 11], [self.yaw, 0, 0])
                self.held = er.held_points((None, self.q), dict(xy=self.xy, yaw=self.yaw, floor=0.))
        else:
            self.width = 96.
            if self.held is not None:
                at = hand_of(np.radians(self.q)[None])[0]@self.grip
                self.xy, self.held, self.floor = at[:2, 3], None, at[2, 3]-10

    # 카메라
    def shoot(self, arm):
        """물건들을 상자로 보고 깊이 사진을 만든다."""
        self.photos += 1
        eye = ev.matrix(self.pose())@CAMERA
        v, u = np.indices((720, 1280))
        rays = (np.stack([(u-640)/910, (v-360)/910, np.ones(u.shape)], -1)@eye[:3, :3].T).reshape(-1, 3)
        depth, which = np.full(len(rays), np.inf), np.zeros(len(rays), bool)
        things = [*self.boxes.values(), dict(center=[*self.xy, 11], size=[76, 28, 20], yaw=self.yaw)]
        for i, one in enumerate(things):
            c, s = np.cos(np.radians(one.get('yaw', 0))), np.sin(np.radians(one.get('yaw', 0)))
            turn = np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])
            origin, way, half = (eye[:3, 3]-one['center'])@turn, rays@turn, np.array(one['size'], float)/2
            with np.errstate(divide='ignore', invalid='ignore'):
                a, b = (-half-origin)/way, (half-origin)/way
            enter, leave = np.minimum(a, b).max(1), np.maximum(a, b).min(1)
            hit = (enter <= leave) & (enter > 0) & (enter < depth)
            depth[hit], which[hit] = enter[hit], i == len(things)-1
        depth = np.where(np.isfinite(depth), depth, 0).reshape(720, 1280)
        noise = np.random.default_rng(self.photos).normal(0, 1, (3, 720, 1280))*(depth/600)**2*2
        self.mask = which.reshape(720, 1280)
        return np.zeros((720, 1280, 3), np.uint8), np.where(depth > 0, depth+noise, 0).clip(0).astype(np.uint16), LENS, self.pose()

    def find(self, _):
        ys, xs = np.nonzero(self.mask)
        return [N(name='eraser', score=.9, mask=self.mask, box=(xs.min(), ys.min(), xs.max(), ys.max()))] if len(xs) > 50 else []


class Watch:
    """올라가면서 찍는 확인. 가짜 로봇에서는 답만 준다."""
    sure = True

    def __init__(self, world): self.world = world
    def start(self): pass
    def stop(self): return True
    def left(self): return self.world.slip


def play(monkeypatch, tmp_path, stage, world):
    monkeypatch.setattr(ev.common.common, 'AUTO', True)
    monkeypatch.setattr(er, 'PHOTOS', tmp_path)
    monkeypatch.setattr(er.time, 'sleep', lambda _: None)
    monkeypatch.setattr(ev, 'keep', lambda *a, **k: None)
    monkeypatch.setattr(ev, 'rise_watch', lambda *a: Watch(world))
    er.session(stage, world, world, world.cfg, HOME, POSES, SAVED, REF, world, world.find, CAMERA)


def safe(world, near=2.):
    assert world.gaps and min(gap for gap, _ in world.gaps) > near, world.gaps
    assert min(body for _, body in world.gaps) >= er.BODY_MM-1


@pytest.mark.parametrize('extra,detour', [({}, False), (WALL, True)])
def test_delivers_without_touching(monkeypatch, tmp_path, capfd, extra, detour):
    """막힌 것이 없으면 바로, 높은 물건이 있으면 돌아가서 저장한 자리에 놓는다."""
    world = World(extra)
    play(monkeypatch, tmp_path, 'cycle', world)
    assert np.linalg.norm(world.xy-[223.1, -264.5]) < 4 and abs(world.floor) < 6
    assert np.allclose(world.q, Q_BASE, atol=.5) and world.width == 96 and world.photos == 2
    assert ('피해 가는 길' in capfd.readouterr().out) == detour
    safe(world)


def test_straight_way_would_hit_the_wall():
    """시험이 의미 있는지: 피하지 않고 바로 가면 그 물건에 닿는다."""
    world = World(WALL)
    world.width = 25.
    world.feel(np.linspace(POSES['eraser_lift']['joints_deg'], POSES['eraser_carry']['joints_deg'], 60))
    assert world.gaps[0][0] < 0


@pytest.mark.parametrize('xy,yaw', [((480, -150), 150.), ((520, -190), 100.)])
def test_follows_moved_eraser(monkeypatch, tmp_path, xy, yaw):
    world = World(xy=xy, yaw=yaw, start=Q_BASE)
    play(monkeypatch, tmp_path, 'cycle', world)
    assert np.linalg.norm(world.xy-[223.1, -264.5]) < 5
    safe(world)


@pytest.mark.parametrize('stage', ['look', 'hover'])
def test_does_not_grasp(monkeypatch, tmp_path, stage):
    world = World(WALL)
    monkeypatch.setattr(world, 'command', lambda *a, **k: pytest.fail('집게를 움직임'))
    play(monkeypatch, tmp_path, stage, world)
    assert np.allclose(world.q, Q_BASE, atol=.5) and world.moves.count('J') >= 1 and (tmp_path/'last_look.png').exists()
    assert 'L' not in world.moves
    safe(world)


def test_home_and_unknown_start(monkeypatch, tmp_path):
    world = World(start=Q_BASE)
    play(monkeypatch, tmp_path, 'home', world)
    assert np.allclose(world.q, Q_HOME, atol=.5)
    safe(world)
    lost = World(start=Q_HOME+[20, 0, 0, 0, 0, 0])
    with pytest.raises(ValueError, match='HOME도'):
        play(monkeypatch, tmp_path, 'cycle', lost)
    assert not lost.moves


def test_empty_hand_goes_back(monkeypatch, tmp_path):
    world = World(WALL, slip=True)
    with pytest.raises(RuntimeError, match='못 잡았음'):
        play(monkeypatch, tmp_path, 'cycle', world)
    assert np.allclose(world.q, Q_BASE, atol=.5) and world.width == 96
    safe(world)


@pytest.mark.parametrize('extra,xy,error', [
    ({'새 책': dict(center=[452, -165, 60], size=[60, 20, 120])}, None, '막힘|길이 없음|물건이 있음|도착'),
    ({}, (650, -230), '떨어져'),
])
def test_refuses_and_stays_safe(monkeypatch, tmp_path, extra, xy, error):
    """바로 옆이 막혔거나 너무 멀면 집지 않고, 책상 전체 자세에 남는다."""
    world = World(extra, xy)
    with pytest.raises(ValueError, match=error):
        play(monkeypatch, tmp_path, 'cycle', world)
    assert np.allclose(world.q, Q_BASE, atol=.5) and world.width == 96 and 'L' not in world.moves
    safe(world)


def test_place_state_and_desk_check():
    world = World(start=Q_BASE)
    color, depths, lens, tcp = world.shoot(None)
    eye = ev.matrix(tcp)@CAMERA
    seen = er.around(depths, lens, eye, tcp, er.fixed_boxes())
    assert not seen['new'] and abs(seen['off']) < 5
    assert er.place_state(seen['points'], lens, color.shape, eye, [450, -230]) == 'empty'
    assert er.place_state(seen['points'], lens, color.shape, eye, world.xy) == 'full'
    assert er.place_state(seen['points'], lens, color.shape, eye, [-300, 0]) == 'unseen'
    shifted = eye.copy()
    shifted[2, 3] += 30
    with pytest.raises(ValueError, match='책상 높이'):
        er.around(depths, lens, shifted, tcp, er.fixed_boxes())
