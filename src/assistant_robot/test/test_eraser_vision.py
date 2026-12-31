"""카메라로 지우개를 재고 잡는 위치를 옮기는 계산을 답을 아는 가짜 사진으로 확인한다."""
from pathlib import Path
import sys
from types import SimpleNamespace

import numpy as np
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT/'scripts'))
import eraser_vision as ev  # noqa: E402

CONFIG = ROOT/'src/assistant_robot/config'
POSES = yaml.safe_load((CONFIG/'taught_poses.yaml').read_text())
HOME = yaml.safe_load((CONFIG/'m0609_home.yaml').read_text())
TAUGHT = np.array(POSES['eraser_grasp']['tcp_base_mm_deg'])
LENS = np.array([[910., 0, 640], [0, 910, 360], [0, 0, 1]])
CAMERA = ev.camera_in_tcp('GripperDA_v1')


def photo(xy, yaw, look=None, floor=1., tcp=None):
    """책상 위 지우개를 내려다본 깊이 사진들과 정답 영역을 만든다. 반환: 깊이들, 카메라 자세, 찾는 함수."""
    look = xy if look is None else look
    eye = ev.matrix(ev.view_pose([*look, 10.], HOME['home_tcp_base_mm_deg'], CAMERA) if tcp is None else tcp)@CAMERA
    v, u = np.indices((720, 1280))
    rays = np.stack([(u-640)/910, (v-360)/910, np.ones(u.shape)], -1)@eye[:3, :3].T
    c, s = np.cos(np.radians(yaw)), np.sin(np.radians(yaw))

    def hit(height):
        z = (height-eye[2, 3])/rays[..., 2]
        return z, eye[:2, 3]+rays[..., :2]*z[..., None]
    top, spot = hit(floor+19)
    local = (spot-xy)@np.array([[c, -s], [s, c]])
    mask = (np.abs(local) <= [38, 14]).all(-1)
    depth = np.where(mask, top, hit(floor)[0])
    noise = np.random.default_rng(0).normal(0, .8, (ev.FRAMES, 720, 1280))
    return (depth+noise).astype(np.uint16), eye, lambda _: [SimpleNamespace(name='eraser', score=.9, mask=mask)]


def measure(*args, **kwargs):
    depths, eye, finder = photo(*args, **kwargs)
    return ev.measure(None, depths, LENS, eye, finder)


@pytest.mark.parametrize('xy,yaw', [((448, -111), 173), ((500, -60), 30), ((400, -180), 95)])
def test_measures_eraser(xy, yaw):
    found = measure(xy, yaw)
    assert np.linalg.norm(np.subtract(found['xy'], xy)) < 2
    assert abs((found['yaw']-yaw+90) % 180-90) < 2 and abs(found['floor']-1) < 2


def test_rejects_bad_photos():
    depths, eye, finder = photo((448, -111), 173)
    one = finder(None)[0]
    with pytest.raises(ValueError, match='0개'):
        ev.measure(None, depths, LENS, eye, lambda _: [])
    # 같은 지우개를 두 번 찾은 것은 하나로 보고, 떨어진 두 개는 거부한다.
    assert ev.measure(None, depths, LENS, eye, lambda _: [one, one])
    other = SimpleNamespace(name='eraser', score=.8, mask=np.roll(one.mask, 260, 1))
    double = np.where(other.mask, np.roll(depths, 260, 2), depths)
    with pytest.raises(ValueError, match='2개'):
        ev.measure(None, double, LENS, eye, lambda _: [one, other])
    half = SimpleNamespace(name='eraser', score=.9, mask=one.mask & (np.arange(1280) < 640))
    with pytest.raises(ValueError):
        ev.measure(None, depths, LENS, eye, lambda _: [half])


def test_grasp_follows_eraser():
    """카메라 값이 틀려도 같은 자세로 재면 기준과의 차이에서 오차가 지워진다."""
    error = np.array([7., -5.])
    ref = dict(xy=list([448, -111]+error), yaw=173., floor=1.)
    offset = TAUGHT[:2]-[448, -111]
    assert np.allclose(ev.new_grasp(TAUGHT, ref, ref), [*TAUGHT[:2], 0])
    x, y, turn = ev.new_grasp(TAUGHT, ref, dict(ref, xy=list([478, -91]+error)))
    assert np.allclose([x, y, turn], [*(np.array([478, -91])+offset), 0])
    x, y, turn = ev.new_grasp(TAUGHT, ref, dict(ref, yaw=23.))  # 173 -> 23도는 +30도와 같다.
    assert turn == pytest.approx(30)
    # 돌아간 뒤에도 지우개의 같은 부분을 잡는다. 남는 차이는 카메라 오차가 도는 만큼뿐이다.
    c, s = np.cos(np.radians(30)), np.sin(np.radians(30))
    ideal = [448, -111]+np.array([[c, -s], [s, c]])@offset
    assert np.linalg.norm(np.subtract([x, y], ideal)) < 2*np.sin(np.radians(15))*np.linalg.norm(error)+.01


def test_refuses_far_or_raised():
    ref = dict(xy=[448., -111.], yaw=0., floor=1.)
    with pytest.raises(ValueError, match='떨어져'):
        ev.new_grasp(TAUGHT, ref, dict(ref, xy=[448., 60.]))
    with pytest.raises(ValueError, match='바닥 높이'):
        ev.new_grasp(TAUGHT, ref, dict(ref, floor=12.))


@pytest.mark.parametrize('move,yaw', [((0, 0), 0.), ((60, -40), 0.), ((-20, 30), 35.), ((0, 0), -70.)])
def test_return_puts_eraser_back(move, yaw):
    """위치 4 근처 어디에 놓여 있어도 집어서 위치 1에 놓으면 지우개가 기준 자리로 온다."""
    ref = dict(xy=[448., -111.], yaw=173., floor=1.)
    grasp, place = (np.array(POSES['eraser_'+k]['tcp_base_mm_deg'], float) for k in ('grasp', 'place'))
    xy = place[:2]+move
    at = ev.back_grasp(grasp, place, ref, dict(xy=xy, yaw=(173+yaw) % 180, floor=1.))
    new = ev.moved_grasp.moved(POSES, 'eraser_place', 'eraser_carry', at)['eraser_place']['tcp_base_mm_deg']
    assert new[2] == place[2]
    held = np.linalg.inv(ev.matrix(np.array(new)))@np.r_[xy, 10., 1]        # 집게에서 본 지우개 가운데
    back = ev.matrix(grasp)@held
    assert np.linalg.norm(back[:2]-ref['xy']) < 1
    axis = ev.matrix(grasp)[:3, :3]@ev.matrix(np.array(new))[:3, :3].T@[np.cos(np.radians(173+yaw)), np.sin(np.radians(173+yaw)), 0]
    assert abs((np.degrees(np.arctan2(axis[1], axis[0]))-173+90) % 180-90) < .5


def test_return_refuses_far_or_raised():
    ref, place = dict(xy=[448., -111.], yaw=0., floor=1.), np.array(POSES['eraser_place']['tcp_base_mm_deg'], float)
    with pytest.raises(ValueError, match='떨어져'):
        ev.back_grasp(TAUGHT, place, ref, dict(ref))
    with pytest.raises(ValueError, match='바닥에서'):
        ev.back_grasp(TAUGHT, place, ref, dict(ref, xy=place[:2], floor=12.))


def test_flip_keeps_placement():
    """네 자세를 모두 180도 돌리므로 잡은 지우개가 놓이는 방향은 그대로다."""
    new = ev.flipped(POSES)
    for name in ev.NAMES:
        a, b = (ev.matrix(np.array(p['eraser_'+name]['tcp_base_mm_deg'])) for p in (POSES, new))
        assert np.allclose(b, ev.matrix(np.array([0, 0, 0, 180, 0, 0.]))@np.diag([1, 1, 1, 1]) @ a
                           - np.pad((ev.matrix(np.array([0, 0, 0, 180, 0, 0.]))@a-a)[:, 3:], ((0, 0), (3, 0))))
    assert new['eraser_grasp']['joints_deg'] is None


def test_view_is_above_spot():
    tcp = ev.view_pose([448, -111, 10], HOME['home_tcp_base_mm_deg'], CAMERA)
    eye = ev.matrix(tcp)@CAMERA
    assert np.allclose(eye[:3, 3]+ev.DISTANCE_MM*eye[:3, 2], [448, -111, 10]) and eye[2, 2] < -.99
    assert tcp[2] > ev.SAFE_Z_MM


class FakeArm:
    """이동을 기록하는 로봇."""

    def __init__(self):
        self.cfg, self.log, self.now = dict(tcp='t'), [], None

    def ready(self, _): pass
    def check_joints(self, joints): assert self.now is None or np.allclose(self.now, joints)

    def joint(self, joints, target):
        self.now = np.array(joints, float)
        self.log.append(tuple(np.round(target[:2])))


@pytest.mark.parametrize('answers,error', [
    ([(470, -100), (471, -101)], None), ([(470, -100), (500, -100)], '두 번 잰'), ([ValueError('0개 보임')], '0개')])
def test_always_returns_home(monkeypatch, answers, error):
    monkeypatch.setattr(ev.common.common, 'AUTO', True)
    base = np.array(HOME['home_tcp_base_mm_deg'], float)

    def go(arm, _, spot, __, start, near=None):
        arm.check_joints(start[1])
        target = np.r_[spot, 0, 0, 0], np.r_[spot, 1, 1, 1]
        arm.joint(target[1], target[0])
        return target
    left = iter(answers)

    def look(*_):
        value = next(left)
        if isinstance(value, ValueError):
            raise value
        return dict(xy=list(value), yaw=0., floor=1.)
    monkeypatch.setattr(ev, 'go_view', go)
    monkeypatch.setattr(ev, 'measured', look)
    arm = FakeArm()
    if error:
        with pytest.raises(ValueError, match=error):
            ev.find_eraser(arm, HOME, None, None, None, [448, -111, 10])
    else:
        assert ev.find_eraser(arm, HOME, None, None, None, [448, -111, 10])['xy'] == [471, -101]
    assert arm.log[-1] == tuple(np.round(base[:2]))


def test_waits_until_robot_settles(monkeypatch):
    """도착 직후 조금씩 움직이는 동안은 찍지 않고, 계속 움직이면 멈춘다."""
    monkeypatch.setattr(ev.time, 'sleep', lambda _: None)
    drift = iter([0, .2, .3, .32, .32, .32, 9])
    arm = SimpleNamespace(pose=lambda: np.array([next(drift), 0, 0, 0, 180, 0.]))
    assert ev.settle(arm)[0] == .32 and next(drift) == 9
    count = iter(range(10**6))
    with pytest.raises(ValueError, match='멈추지 않음'):
        ev.settle(SimpleNamespace(pose=lambda: np.array([next(count), 0, 0, 0, 180, 0.])), limit=.2)


def test_missing_depth_at_edges():
    """가장자리와 윗면 일부의 깊이가 비어도 위치는 그대로 나온다. 거의 다 비면 거부한다."""
    import cv2
    depths, eye, finder = photo((448, -111), 173)
    mask = finder(None)[0].mask.astype(np.uint8)
    edge = (cv2.dilate(mask, np.ones((9, 9), np.uint8))-cv2.erode(mask, np.ones((9, 9), np.uint8))) > 0
    holes = depths.copy()
    holes[:, edge] = 0
    holes[:, (mask > 0) & (np.arange(1280) % 40 < 12)] = 0
    found = ev.measure(None, holes, LENS, eye, finder)
    assert np.linalg.norm(np.subtract(found['xy'], (448, -111))) < 2 and abs((found['yaw']-173+90) % 180-90) < 2
    holes[:, mask > 0] = 0
    with pytest.raises(ValueError, match='깊이'):
        ev.measure(None, holes, LENS, eye, finder)


def test_far_view_stops_where_arm_reaches(monkeypatch):
    """먼 물건은 팔이 닿는 데까지만 다가가 본다. 첫 자리(near 없음)는 닿지 않으면 멈춘다."""
    def target(arm, home, spot, camera, start):
        if spot[0] > 500:
            raise ValueError('팔이 닿지 않음')
        return np.r_[spot, 0, 0, 0], np.zeros(6)
    monkeypatch.setattr(ev, 'view_target', target)
    arm = SimpleNamespace(check_joints=lambda q: None, joint=lambda q, pose: None)
    got = ev.go_view(arm, None, [600, -200, 5], None, (0, 0), [350, -200, 5])
    assert got[0][0] == pytest.approx(450)
    with pytest.raises(ValueError, match='닿지'):
        ev.go_view(arm, None, [600, -200, 5], None, (0, 0))


@pytest.mark.parametrize('off,views', [(20, 1), (80, 2)])
def test_looks_once_when_already_in_the_middle(monkeypatch, off, views):
    """가운데에 가까우면 한 번만 재고, 그 자리에 남는다."""
    monkeypatch.setattr(ev.common.common, 'AUTO', True)
    seen = []

    def go(arm, home, spot, camera, start, near=None):
        seen.append(spot)
        return tuple(spot), len(seen)
    monkeypatch.setattr(ev, 'go_view', go)
    monkeypatch.setattr(ev, 'go_home', lambda *_: pytest.fail('HOME으로 감'))
    result, here = ev.find_eraser(None, HOME, None, None, None, [300, 0, 5], look=lambda *_: dict(xy=[300+off, 0]), stay=True, once_mm=40)
    assert len(seen) == views == here[1] and result['xy'] == [300+off, 0]


def test_goes_home_first_when_direct_way_fails(monkeypatch):
    log = []

    def make(view):
        log.append(view)
        if view:
            raise ValueError('가까움')
        return 'plan'
    monkeypatch.setattr(ev, 'go_home', lambda arm, home, here: log.append('home'))
    assert ev.from_here(None, None, 'here', make) == 'plan' and log == ['here', 'home', None]


def test_only_low_part_of_the_way_must_avoid_the_holder():
    """연필꽂이 위를 높게 지나는 것은 막지 않고, 낮게 지나는 구간만 거리를 잰다."""
    arm = SimpleNamespace(call=lambda name, kind, pos, ref: SimpleNamespace(conv_posx=np.r_[pos[:3], 0, 0, 0]))

    def at(*xyz):
        return None, np.array([*xyz, 0, 0, 0], float)
    pytest.importorskip('dsr_msgs2')
    assert ev.cup_gap(arm, [0, 0], at(-100, 0, 240), at(100, 0, 240)) == np.inf
    assert ev.cup_gap(arm, [0, 0], at(-100, 0, 150), at(100, 0, 150)) < 1
    assert ev.cup_gap(arm, [0, 0], at(0, 0, 290), at(200, 0, 90)) == pytest.approx(105, abs=3)


def lifted(where, seen=True, noise=.8):
    """지우개를 집고 166 mm 들어 올린 자리에서 찍은 사진. where: 'held' 집게에, 'left' 제자리에, 'pushed' 4 cm 밀림, 'hidden' 온통 가려짐."""
    now = dict(xy=TAUGHT[:2].tolist(), yaw=20., floor=1., size=[76., 28., 19.])
    tcp = np.r_[TAUGHT[:2], TAUGHT[2]+166, TAUGHT[3:]]
    put = TAUGHT[:2]+([40, 0] if where == 'pushed' else [0, 0])
    depths, eye, finder = photo(put, 20., floor=1. if where in ('left', 'pushed') else 1., tcp=tcp)
    depths = depths.astype(float)
    mask = finder(None)[0].mask
    if where in ('held', 'hidden'):
        depths, eye, _ = photo([900, 900], 20., tcp=tcp)      # 책상은 비어 있다.
        depths = depths.astype(float)
        mask = np.zeros((720, 1280), bool)
        mask[560:720, 730:872] = True                         # 집게 끝에 달린 지우개. 가까워서 깊이가 빈다.
        depths[:, mask] = 0
        if where == 'hidden':
            depths[:] = 0
    found = [SimpleNamespace(name='eraser', score=.9, mask=mask)] if seen else []
    return ev.still_there(None, depths.astype(np.uint16), LENS, eye, lambda _: found, now)


@pytest.mark.parametrize('seen', [True, False])
def test_camera_tells_held_eraser_from_the_one_left_behind(seen):
    """모델이 지우개를 놓쳐도(seen=False) 집던 자리의 높이로 안다."""
    assert lifted('left', seen) is True
    assert lifted('held', seen) is False


def test_pushed_eraser_is_not_held_and_hidden_spot_is_unknown():
    assert lifted('pushed') is True
    with pytest.raises(ValueError, match='안 보임'):
        lifted('hidden')


@pytest.mark.parametrize('answer', [True, False, None])
def test_unknown_photo_goes_on_and_left_eraser_stops(monkeypatch, answer):
    def look(*_):
        if answer is None:
            raise ValueError('가려짐')
        return answer
    monkeypatch.setattr(ev, 'still_there', look)
    monkeypatch.setattr(ev, 'keep', lambda *_, **__: None)
    eye = SimpleNamespace(shoot=lambda _: (None, None, LENS, TAUGHT))
    assert ev.hold_checker(None, eye, None, CAMERA, {})() is (answer is not True)


def rising(monkeypatch, *, moving=True, late=0., left=(True, True, True)):
    """올라가면서 사진과 관절값을 받은 RiseWatch를 만든다."""
    def stamp(t):
        return SimpleNamespace(stamp=SimpleNamespace(sec=int(t), nanosec=int((t % 1)*1e9)))
    monkeypatch.setattr(ev, 'to_array', lambda message: message.photo)
    monkeypatch.setattr(ev, 'keep', lambda *_, **__: None)
    arm = SimpleNamespace(call=lambda name, kind, pos, ref: SimpleNamespace(conv_posx=[*pos]))
    eye = SimpleNamespace(name='c', node=SimpleNamespace(destroy_subscription=lambda _: None))
    answers = iter(left)

    def judge(color, found, lens, tcp):
        answer = next(answers)
        if answer is None:
            raise ValueError('가려짐')
        watch.seen.append(tcp[0])
        return answer
    watch = ev.RiseWatch(arm, eye, lambda color: [], judge, None, '지우개', None)
    names = [f'joint_{k}' for k in (2, 1, 3, 4, 5, 6)]  # 순서가 달라도 이름으로 읽는다.
    watch.seen, watch.subs, watch.info = [], [], [SimpleNamespace(k=LENS.ravel())]
    watch.joints = [SimpleNamespace(name=names, position=[0, np.radians(t*10 if moving else 5), 0, 0, 0, 0], header=stamp(100+t))
                    for t in np.arange(0, 2, .01)]
    watch.photos = [SimpleNamespace(photo=i, header=stamp(100+late+t)) for i, t in enumerate(np.arange(1.5, 1.9, 1/30))]
    return watch


@pytest.mark.parametrize('left, answer', [((True, True, False), True), ((False, True, False), False),
                                          ((None, None, True), True), ((None, None, None), False)])
def test_rising_photos_vote_with_the_pose_of_their_own_time(monkeypatch, left, answer):
    watch = rising(monkeypatch, left=left)
    assert watch.stop() and watch.left() is answer
    if None not in left:
        assert np.allclose(watch.seen, [18.7, 17.7, 16.7], atol=.2)


@pytest.mark.parametrize('bad', [dict(moving=False), dict(late=5.)])
def test_rising_photos_without_a_known_pose_are_not_used(monkeypatch, bad):
    assert rising(monkeypatch, **bad).stop() is False


def test_held_eraser_is_told_by_its_width_without_depth():
    now = dict(xy=TAUGHT[:2].tolist(), yaw=20., floor=1., size=[76., 28., 19.])
    _, eye, finder = photo(TAUGHT[:2], 20., tcp=np.r_[TAUGHT[:2], TAUGHT[2]+166, TAUGHT[3:]])
    color, held = np.zeros((720, 1280, 3), np.uint8), np.zeros((720, 1280), bool)
    held[500:720, 730:872] = True
    assert ev.still_there(color, None, LENS, eye, finder, now) is True
    assert ev.still_there(color, None, LENS, eye, lambda _: [SimpleNamespace(name='eraser', score=.9, mask=held)], now) is False


def test_half_seen_eraser_in_the_hand_is_not_left_on_the_desk():
    """2026-12-30 21:42 실물: 잡은 지우개의 흰 부분만 찾아 책상에 남은 것으로 보고 놓았다. 그때 잰 값 그대로다."""
    from types import SimpleNamespace as N
    import cv2
    tcp = np.array([510.1, -292.8, 201.7, 71.3, -178., 148.1])
    now = dict(xy=[519.6, -297.7], yaw=12., floor=3.6, size=[75., 32., 21.])
    lens, eye = np.array([[910., 0, 640], [0, 910, 360], [0, 0, 1]]), ev.matrix(tcp)@ev.camera_in_tcp('GripperDA_v1')
    spot = (np.r_[now['xy'], 24.6]-eye[:3, 3])@eye[:3, :3]
    desk = spot[:2]/spot[2]*910+[640, 360]
    image = np.zeros((720, 1280, 3), np.uint8)
    for middle, left in (((805, 674), False), (desk, True)):
        mask = np.zeros((720, 1280), np.uint8)
        cv2.fillConvexPoly(mask, cv2.boxPoints(((float(middle[0]), float(middle[1])), (146, 89), 0)).astype(np.int32), 1)
        assert ev.still_there(image, None, lens, eye, lambda _: [N(name='eraser', mask=mask)], now, ev.ERASER, tcp[:3]) == left
