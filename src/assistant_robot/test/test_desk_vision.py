"""보드 지우개와 펜을 재고 잡는 자세를 옮기는 계산을 답을 아는 가짜 사진으로 확인한다."""
from pathlib import Path
import sys
from types import SimpleNamespace

import numpy as np
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT/'scripts'))
import desk_vision as dv  # noqa: E402
import eraser_vision as ev  # noqa: E402

CONFIG = ROOT/'src/assistant_robot/config'
POSES = yaml.safe_load((CONFIG/'taught_poses.yaml').read_text())
HOME = yaml.safe_load((CONFIG/'m0609_home.yaml').read_text())
LENS = np.array([[910., 0, 640], [0, 910, 360], [0, 0, 1]])
CAMERA = ev.camera_in_tcp('GripperDA_v1')
SIZES = dict(board=(121, 50, 26), pen_return=(133, 11, 11))


def look(name, xy, yaw, floor):
    """물건을 위에서 본 가짜 사진을 재서 결과를 반환한다. 펜은 yaw 쪽 끝 1/4만 빨갛다."""
    kind = dict(dv.KINDS[name], area=(*xy, 100))
    long, short, tall = SIZES[name]
    eye = ev.matrix(ev.view_pose([*xy, kind['spot_z']], HOME['home_tcp_base_mm_deg'], CAMERA))@CAMERA
    v, u = np.indices((720, 1280))
    rays = np.stack([(u-640)/910, (v-360)/910, np.ones(u.shape)], -1)@eye[:3, :3].T
    c, s = np.cos(np.radians(yaw)), np.sin(np.radians(yaw))

    def hit(height):
        z = (height-eye[2, 3])/rays[..., 2]
        return z, eye[:2, 3]+rays[..., :2]*z[..., None]
    top, spot = hit(floor+(tall/2 if name == 'pen_return' else tall))
    local = (spot-xy)@np.array([[c, -s], [s, c]])
    mask = (np.abs(local) <= [long/2, short/2]).all(-1)
    image = np.full((720, 1280, 3), 200, np.uint8)
    image[mask] = (40, 40, 40)
    image[mask & (local[..., 0] > long/4)] = (0, 0, 255)
    noise = np.random.default_rng(0).normal(0, .8, (ev.FRAMES, 720, 1280))
    depths = (np.where(mask, top, hit(floor)[0])+noise).astype(np.uint16)
    one = SimpleNamespace(name=kind['name'], score=.9, mask=mask)
    return ev.measure(image, depths, LENS, eye, lambda _: [one], kind)


def taught(name):
    return np.array(POSES[dv.KINDS[name]['grasp']]['tcp_base_mm_deg'], float)


@pytest.mark.parametrize('name,yaw,move,turn', [
    ('board', 93, (0, 0), 0), ('board', 93, (30, -25), 40), ('board', 93, (0, 20), -60),
    ('pen_return', 91, (0, 0), 0), ('pen_return', 91, (40, 30), 50), ('pen_return', 91, (-20, 0), -50), ('pen_return', 91, (10, 0), 80)])
def test_grasp_follows(name, yaw, move, turn):
    """물건이 움직이고 돌아가도 집게에서 본 물건의 자리와 방향이 기준과 같다."""
    floor, grasp = dict(board=11.5, pen_return=1.)[name], taught(name)
    start = grasp[:2]+[4, -6]
    ref, now = look(name, start, yaw, floor), look(name, start+move, yaw+turn, floor)
    dv.check_ref(dv.KINDS[name], grasp, ref)
    pose, got = dv.shifted(grasp, dv.KINDS[name], ref, now)
    assert abs((got-turn+180) % 360-180) < 2 and pose[2] == grasp[2]

    def seen(tcp, xy, angle):
        inside = np.linalg.inv(ev.matrix(tcp))
        way = inside[:3, :3]@[np.cos(np.radians(angle)), np.sin(np.radians(angle)), 0]
        return inside@[*xy, floor, 1], way
    (a, da), (b, db) = seen(grasp, start, yaw), seen(pose, start+move, yaw+turn)
    assert np.linalg.norm(a-b) < 3 and da@db > .998


def test_refuses_wrong_place():
    grasp = taught('board')
    ref = look('board', grasp[:2], 93, 11.5)
    with pytest.raises(ValueError, match='떨어져'):
        dv.shifted(grasp, dv.KINDS['board'], ref, dict(ref, xy=list(grasp[:2]+[210, 0])))
    with pytest.raises(ValueError, match='바닥 높이'):
        dv.shifted(grasp, dv.KINDS['board'], ref, dict(ref, floor=1.5))
    with pytest.raises(ValueError, match='저장한 자리'):
        dv.check_ref(dv.KINDS['board'], grasp, dict(ref, yaw=ref['yaw']-40))
    with pytest.raises(ValueError, match='저장한 자리'):
        dv.check_ref(dv.KINDS['board'], grasp+[25, 0, 0, 0, 0, 0], ref)


def test_reversed_pen_is_taken_without_turning_round():
    """거꾸로 놓인 펜도 손목을 180도 돌리지 않고 그대로 집는다."""
    ref = dict(xy=[350., -267.], yaw=10., floor=1.)
    assert dv.shifted(taught('pen_return'), dv.KINDS['pen_return'], ref, dict(ref, yaw=170.))[1] == pytest.approx(-20)


def test_board_wipes_after_going_straight_over_the_board(monkeypatch):
    """찾은 자리에서 집어 보드 위로 바로 간 뒤, 읽은 폭을 넘기고 지우기를 시작한다."""
    log = []
    monkeypatch.setattr(dv.pen_pick, 'run', lambda arm, hand, cfg, points, first, steps, **options: log.append((steps[-1][2], options['least'])))
    job = SimpleNamespace(arm=None, cfg={}, hand=SimpleNamespace(read=lambda: (0, 1, 43.1)), cycle=lambda h: log.append((job.held, h)))
    dv.board_cycle(job, {}, dv.BOARD_STEPS, 'h')
    assert log == [('board', dv.BOARD_HELD_MM), ((1, 43.1), 'h')]


@pytest.mark.parametrize('reads,ok', [([(1, 1, 43.0), (0, 0, 42.4)], True), ([(0, 1, 43.1)], True), ([(0, 0, 30.)], False), ([(0, 0, 47.)], False)])
def test_board_eraser_is_held_by_width(reads, ok):
    job = dv.Board.__new__(dv.Board)
    left = list(reads)
    job.hand = SimpleNamespace(read=lambda: left.pop(0) if len(left) > 1 else left[0])
    job.held = 1, 43.1
    if ok:
        job.check_held()
    else:
        with pytest.raises(RuntimeError):
            job.check_held()


@pytest.mark.parametrize('lean', [None, 0, 75, 200, 300])
def test_finds_pen_in_holder(lean):
    """위에서 본 가짜 연필꽂이에서 펜 윗부분과 기댄 방향을 찾는다. 펜의 양 끝은 모두 검은색이다."""
    import cv2
    eye = ev.matrix(ev.view_pose([*dv.CUP['xy'], 25.], HOME['home_tcp_base_mm_deg'], CAMERA))@CAMERA

    def pixel(xy, z):
        seen = eye[:3, :3].T@(np.r_[xy, z]-eye[:3, 3])
        return tuple(int(round(v)) for v in (LENS@(seen/seen[2]))[:2])
    cup = np.array(dv.CUP['xy'])+[4, -3]
    step = np.zeros(2) if lean is None else np.array([np.cos(np.radians(lean)), np.sin(np.radians(lean))])
    foot, top = cup-20*step, cup+35*step
    height = 8+np.sqrt(133**2-np.sum((top-foot)**2))
    image = np.full((720, 1280, 3), 170, np.uint8)
    cv2.circle(image, pixel(cup, 95), round(37*910/(eye[2, 3]-95)), (0, 200, 240), -1)
    mask = np.zeros((720, 1280), np.uint8)
    cv2.line(mask, pixel(foot, 8), pixel(top, height), 1, 33)
    image[mask > 0] = 230
    for end in (pixel(foot, 8), pixel(top, height)):
        cv2.circle(image, end, 16, (20, 20, 20), -1)
    pen = SimpleNamespace(name='pen', score=.8, mask=mask > 0)
    now = dv.cup_pen(image, LENS, eye, lambda _: [pen])
    assert np.linalg.norm(now['xy']-top) < 4
    assert now['way'] is None if lean is None else abs((now['way']-lean+180) % 360-180) < 5
    with pytest.raises(ValueError, match='0개'):
        dv.cup_pen(image, LENS, eye, lambda _: [])


@pytest.mark.parametrize('way', [83., 20., -60., 170., None])
def test_holder_grasp_follows_pen(monkeypatch, way):
    """펜이 다른 쪽으로 기대도 기준에서 잡던 곳(윗부분에서의 거리)을 잡고, 닫히는 방향은 펜과 같은 각도다."""
    low = taught('pen')
    ref = dict(xy=[319., -49.7], way=83.)
    now = dict(xy=[340., -110.], way=way)
    from assistant_robot import pen_real
    monkeypatch.setattr(pen_real, 'reach', lambda *_: np.zeros(6))
    monkeypatch.setattr(dv.pen_pick, 'plan', lambda arm, home, poses, names, steps, prefix: poses)
    plan, steps = dv.cup_plan(None, None, POSES, ref, now)
    got = np.array(plan['pen_grasp']['tcp_base_mm_deg'])
    assert got[2] == low[2]
    turn = np.radians(0 if way is None else way-83)
    c, s = np.cos(turn), np.sin(turn)
    assert np.allclose(got[:2]-now['xy'], np.array([[c, -s], [s, c]])@(low[:2]-ref['xy']))
    a, b = ev.matrix(low)[:2, 0], ev.matrix(got)[:2, 0]
    assert abs(np.array([[c, -s], [s, c]])@a@b)/np.linalg.norm(a)/np.linalg.norm(b) > .999
    # 펜은 저장한 자리에 처음과 같은 위치와 방향으로 놓인다.
    before, pen = np.eye(4), np.eye(4)
    before[:3, 3] = [*ref['xy'], 130.]
    pen[:2, :2], pen[:3, 3] = [[c, -s], [s, c]], [*now['xy'], 130.]
    place = ev.matrix(np.array(plan['pen_place']['tcp_base_mm_deg']))
    assert np.allclose(place@np.linalg.inv(ev.matrix(got))@pen, ev.matrix(taught_place())@np.linalg.inv(ev.matrix(low))@before, rtol=0, atol=[[.02, .02, .02, 1.5]]*4)
    assert plan['pen_place']['tcp_base_mm_deg'][:3] == POSES['pen_place']['tcp_base_mm_deg'][:3]


def taught_place():
    return np.array(POSES['pen_place']['tcp_base_mm_deg'])


@pytest.mark.parametrize('steps', [dv.TURN_STEPS, dv.TURN_BACK_STEPS, dv.BOARD_STEPS, dv.BOARD_TURN_STEPS])
def test_turn_steps_are_connected(steps):
    for (_, _, end, _, _), (_, start, _, _, _) in zip(steps, steps[1:]):
        assert end == start
    assert steps[0][1] == 'home' and steps[-1][2] in ('home', 'board')


def test_empty_desk_pen_goes_back_the_same_way(monkeypatch):
    ran = []

    def run(arm, hand, cfg, points, first, steps, **options):
        ran.append([s[:3] for s in steps])
        if options:
            raise dv.pen_pick.EmptyHand('빈손', 'desk_grasp')
    monkeypatch.setattr(dv.pen_pick, 'run', run)
    with pytest.raises(RuntimeError, match='못 잡았음'):
        dv.carry_pen(None, None, {}, {}, dv.TURN_BACK_STEPS)
    assert ran[1] == [('open', 'desk_grasp', 'desk_grasp'), ('S', 'desk_grasp', 'desk_lift'),
                      ('J', 'desk_lift', 'desk_half'), ('J', 'desk_half', 'home')]


def test_fingers_need_free_space():
    """손가락이 내려올 자리의 물건만 막고, 가운데의 펜과 떨어진 물건은 막지 않는다."""
    pose = taught('pen_return')
    close = ev.matrix(pose)[:2, 0]
    grid = np.stack(np.meshgrid(np.arange(-150, 151, 3.), np.arange(-150, 151, 3.)), -1).reshape(-1, 2)
    floor = np.c_[grid+pose[:2], np.full(len(grid), 2.)]
    dv.check_fingers(floor, pose, 2.)
    for away, blocked in ((0, False), (55, True), (-55, True), (100, False)):
        points = floor.copy()
        points[np.linalg.norm(grid-close*away, axis=1) < 12, 2] = 30.
        if blocked:
            with pytest.raises(ValueError, match='손가락'):
                dv.check_fingers(points, pose, 2.)
        else:
            dv.check_fingers(points, pose, 2.)


def test_pen_in_holder_is_not_the_desk_pen():
    import cv2
    image = np.full((720, 1280, 3), 170, np.uint8)
    cv2.circle(image, (600, 100), 90, (0, 200, 240), -1)
    pens = []
    for x, y in ((610, 120), (900, 500)):
        mask = np.zeros((720, 1280), np.uint8)
        cv2.line(mask, (x-40, y), (x+40, y), 1, 20)
        pens.append(SimpleNamespace(name='pen', mask=mask > 0))
    assert dv.outside_cup(image, pens) == pens[1:]


def test_refuses_moved_holder():
    with pytest.raises(ValueError, match='보이지 않음'):
        dv.cup_pen(np.full((720, 1280, 3), 170, np.uint8), LENS, np.eye(4), lambda _: [])


def test_near_wrist_unwraps_only_real_answers():
    for given, wanted in ((-250., 110.), (30., 30.), (999., 999.)):
        arm = SimpleNamespace(call=lambda *_, **__: SimpleNamespace(conv_posj=[0, 0, 90, 0, 90, given]))
        assert dv.NearWrist(arm).call('motion/ikin', None).conv_posj[5] == wanted


@pytest.mark.parametrize('widths,done', [((6.3, 4.8), True), ((5.3, 5.3), True), ((4.9, 4.9), True), ((8.1, 7.3), True), ((6.3, 3.7), False), ((2.7, 2.7), None)])
def test_pen_is_held_by_width(monkeypatch, widths, done):
    """앞쪽을 잡아 신호가 꺼지고 폭이 줄어도 옮긴다. 빠지면 멈추고, 처음부터 빈손이면 열고 HOME으로 온다."""
    monkeypatch.setattr(dv.pen_pick.common, 'ask', lambda _: None)
    points = {n: (np.full(6, float(i)), np.full(6, float(i))) for i, n in enumerate(('home', 'lift', 'grasp', 'carry', 'place', 'carry_half'))}

    class Fake:
        now, shut, moved, cfg = points['home'][0], False, False, {}
        ready = check_joints = lambda self, _: None
        verify_idle = lambda self: None

        def check_pose(self, pose):
            assert np.allclose(self.now, pose)

        def line(self, pose, _):
            self.now, self.moved = pose, self.shut

        def joint(self, _, pose):
            self.line(pose, _)

        def command(self, shut, close_only=False):
            self.shut = shut

        def read(self):
            return (0, int(not self.moved and widths[0] > 5), widths[self.moved]) if self.shut else (0, 0, 96.)
    fake = Fake()
    if done:
        dv.carry_pen(fake, fake, dict(tcp='t'), points, dv.TURN_STEPS)
    else:
        with pytest.raises(RuntimeError, match='예상과 다름' if done is False else '못 잡았음'):
            dv.carry_pen(fake, fake, dict(tcp='t'), points, dv.TURN_STEPS)
    assert np.allclose(fake.now, points['lift' if done is False else 'home'][0])
    assert fake.shut == (done is False)


@pytest.mark.parametrize('left', [True, False])
def test_camera_decides_whether_pen_is_held(monkeypatch, left):
    """꽂이에 펜이 남아 있으면 못 잡은 것이고, 집게 쪽에 보이는 펜은 남은 것으로 보지 않는다."""
    import cv2
    image = np.full((720, 1280, 3), 170, np.uint8)
    cv2.circle(image, (686, 623), 111, (0, 200, 240), -1)
    mask = np.zeros((720, 1280), np.uint8)
    cv2.line(mask, *(((659, 626), (768, 578)) if left else ((648, 740), (830, 712))), 1, 30)
    assert dv.cup_empty(image, lambda _: [SimpleNamespace(name='pen', score=.9, mask=mask > 0)]) is not left
    assert dv.cup_empty(image, lambda _: [])
    with pytest.raises(ValueError, match='노란'):
        dv.cup_empty(np.zeros_like(image), lambda _: [])


def test_empty_after_lift_goes_home(monkeypatch):
    ran = []

    def run(arm, hand, cfg, points, first, steps, **options):
        ran.append([s[:3] for s in steps])
        if options:
            raise dv.pen_pick.EmptyHand('남음', 'lift')
    monkeypatch.setattr(dv.pen_pick, 'run', run)
    with pytest.raises(RuntimeError, match='못 잡았음'):
        dv.carry_pen(None, None, {}, {}, dv.TURN_STEPS, lambda: False)
    assert ran[1] == [('open', 'lift', 'lift'), ('J', 'lift', 'home')]


def test_busy_hand_is_waited_for():
    reads = iter([(1, 1, 8.), (1, 1, 7.5), (0, 1, 7.3)])
    dv.pen_pick.check_hand(SimpleNamespace(read=lambda: next(reads)), (1, 8.1), 4.2)


def test_left_side_of_board_is_pressed_less():
    """첫 획과 마지막 획의 시작(X가 작은 왼쪽)만 덜 누른다."""
    eraser = dv.board_erase
    corners = np.array([POSES['board_wipe_'+k]['tcp_base_mm_deg'] for k in eraser.CORNERS])
    path = eraser.zigzag(corners, dv.wipe_heights([54.6]*5)[:4])
    left = path[:, 0] < 500
    assert np.allclose(path[left, 2], 54.6-eraser.DEEPER_MM+dv.LEFT_SOFTER_MM)
    assert np.allclose(path[~left, 2], 54.6-eraser.DEEPER_MM)


def test_empty_hand_goes_home_not_back_to_view(monkeypatch):
    """보던 자리에서 출발했어도 못 잡으면 검사해 둔 HOME 길로 돌아간다."""
    ran = []

    def run(arm, hand, cfg, points, first, steps, **options):
        ran.append([s[:3] for s in steps])
        if options:
            raise dv.pen_pick.EmptyHand('남음', 'lift')
    monkeypatch.setattr(dv.pen_pick, 'run', run)
    monkeypatch.setattr(dv.pen_pick, 'plan', lambda arm, home, poses, names, steps, prefix: dict(checked=[s[:3] for s in steps]))
    points, steps = ev.plan_from(None, None, {}, ('grasp',), dv.TURN_STEPS, view=(np.zeros(6), np.zeros(6)))
    assert steps[0][1:3] == ('view', 'view') and steps[1][1:3] == ('view', 'lift') and steps[2:] == dv.TURN_STEPS[2:]
    assert ('J', 'home', 'lift') in points['checked']
    with pytest.raises(RuntimeError, match='못 잡았음'):
        dv.carry_pen(None, None, {}, {}, steps, lambda: False)
    assert ran[1] == [('open', 'lift', 'lift'), ('J', 'lift', 'home')]


def test_board_does_not_move_when_already_over_the_start(monkeypatch):
    job = dv.Board.__new__(dv.Board)
    job.corners = np.array([POSES['board_wipe_'+k]['tcp_base_mm_deg'] for k in dv.board_erase.CORNERS])
    job.heights, job.turn, moves = np.full(5, 54.), job.corners[0, 3:], []
    job.arm = SimpleNamespace(pose=job.start)
    monkeypatch.setattr(job, 'move', lambda target, speed: moves.append(target), raising=False)
    job.over(job.corners[0])
    assert not moves
    job.over(job.corners[1])
    assert len(moves) == 1


def test_only_rising_moves_are_faster(monkeypatch):
    monkeypatch.setattr(dv.pen_pick.common, 'AUTO', True)
    height = dict(home=200., lift=280., grasp=137.)
    points = {k: (np.r_[0, 0, z, 0, 0, 0], np.zeros(6)) for k, z in height.items()}
    log, cfg = [], dict(tcp='t', rise_speed_mm_s=80.)
    arm = SimpleNamespace(cfg=cfg, ready=lambda _: None, check_pose=lambda _: None, check_joints=lambda _: None,
                          line=lambda *_: log.append(cfg['line_speed_mm_s']))
    hand = SimpleNamespace(read=lambda: (0, 0, 96.))
    dv.pen_pick.run(arm, hand, cfg, points, 0, (('S', 'lift', 'grasp', False, ''), ('S', 'grasp', 'lift', False, '')))
    cfg.pop('rise_speed_mm_s')
    dv.pen_pick.run(arm, hand, cfg, points, 0, (('S', 'grasp', 'lift', False, ''),))
    assert log == [50., 80., 50.]


def corner_points():
    where = dict(home=(367, 0, 215), lift=(320, -90, 280), grasp=(320, -90, 137), carry=(90, -330, 280), place=(85, -325, 55))
    return {k: (np.r_[v, 0, 180, 0].astype(float), np.zeros(6)) for k, v in where.items()}


def test_blend_only_where_nothing_is_touched_or_checked():
    points, steps = corner_points(), dv.pen_pick.STEPS
    got = {(s[1], s[2]): dv.pen_pick.blend(points, steps, i, 30.) for i, s in enumerate(steps)}
    # 들어 올린 뒤와 놓고 빠진 뒤에만 잇는다. 내려가기 전, 그리퍼 앞뒤, HOME에서는 멈춘다.
    assert {k for k, r in got.items() if r} == {('grasp', 'lift'), ('place', 'carry')}
    assert dv.pen_pick.blend(points, steps, 4, 30., stop=True) == 0     # 카메라로 확인할 때
    assert dv.pen_pick.blend(points, steps, 4, 0.) == 0
    points['lift'] = np.r_[320., -90, 187, 0, 180, 0], np.zeros(6)      # 5 cm만 들면 그 30%까지만 잇는다
    assert np.isclose(dv.pen_pick.blend(points, steps, 4, 30.), 15)


def test_blended_run_checks_ends_and_slows_down_near_things(monkeypatch):
    monkeypatch.setattr(dv.pen_pick.common, 'AUTO', True)
    log, cfg = [], dict(tcp='t', **dv.ev.FAST)
    arm = SimpleNamespace(
        cfg=cfg, ready=lambda _: log.append('ready'), check_pose=lambda _: None, check_joints=lambda _: None,
        joint=lambda q, p, radius=0.: log.append(('J', radius)),
        line=lambda p, slow, radius=0.: log.append((round(p[2]), cfg['line_speed_mm_s'], cfg['line_acc_mm_s2'], radius)))
    hand = SimpleNamespace(w=96., read=lambda: (0, 0, hand.w), verify_idle=lambda: None,
                           command=lambda close, close_only=False: setattr(hand, 'w', 40. if close else 96.))
    dv.pen_pick.run(arm, hand, cfg, corner_points(), 0, dv.pen_pick.STEPS, least=4.2)
    assert log == ['ready', 'ready', ('J', 0.), 'ready', (197, 120., 250., 15.), (137, 50., 100., 0.), 'ready',
                   'ready', (280, 80., 250., 30.), ('J', 0.), 'ready', (115, 120., 250., 15.), (55, 50., 100., 0.),
                   'ready', 'ready', (280, 150., 250., 30.), ('J', 0.)]


def test_no_fast_descent_when_tilting_into_the_cup_or_short():
    a = np.array([320., -90, 280, 0, 180, 0])
    assert dv.pen_pick.slow_from(a, [320, -90, 137, 0, 165, 0]) is None
    assert dv.pen_pick.slow_from(a, [320, -90, 200, 0, 180, 0]) is None
    assert dv.pen_pick.slow_from(a, [320, -90, 137, 0, 180, 0])[2] == 197


def test_eraser_left_on_the_desk_goes_home_around_the_cup(monkeypatch):
    """보던 자리에서 출발한 돌려놓기도, 못 잡으면 연필꽂이를 피하는 위치 2를 거쳐 HOME으로 간다."""
    ran = []

    def run(arm, hand, cfg, points, first, steps, **options):
        ran.append([s[:3] for s in steps])
        if options:
            raise dv.pen_pick.EmptyHand('남음', 'carry')
    monkeypatch.setattr(dv.pen_pick, 'run', run)
    begin = (('open', 'view', 'view', False, ''), ('J', 'view', 'carry', False, ''), *ev.BACK_STEPS[3:])
    with pytest.raises(RuntimeError, match='지우개을\\(를\\) 못 잡았음'):
        dv.carry_pen(None, None, {}, {}, begin, lambda: False, least=0., label='지우개', usual=ev.BACK_STEPS)
    assert ran[1] == [('open', 'carry', 'carry'), ('L', 'carry', 'lift'), ('J', 'lift', 'home')]


@pytest.mark.parametrize('steps, at, route', [
    (ev.STEPS, 'carry', [('L', 'carry', 'lift'), ('J', 'lift', 'home')]),
    (ev.BACK_STEPS, 'lift', [('J', 'lift', 'home')]),
    (dv.pen_pick.STEPS, 'carry', [('J', 'carry', 'lift'), ('J', 'lift', 'home')]),
    (dv.TURN_STEPS, 'carry', [('J', 'carry', 'carry_half'), ('J', 'carry_half', 'lift'), ('J', 'lift', 'home')]),
    (dv.pen_pick.BACK_STEPS, 'holder_above', [('J', 'holder_above', 'desk_lift'), ('J', 'desk_lift', 'home')]),
    (dv.TURN_BACK_STEPS, 'desk_grasp', [('S', 'desk_grasp', 'desk_lift'), ('J', 'desk_lift', 'desk_half'), ('J', 'desk_half', 'home')]),
])
def test_way_back_uses_only_checked_moves(monkeypatch, steps, at, route):
    """옮기던 중에 빈손인 것을 알아도, 이미 검사한 구간만 거꾸로 지나 HOME으로 간다."""
    ran = []

    def run(arm, hand, cfg, points, first, steps, **options):
        ran.append([s[:3] for s in steps])
        if options:
            raise dv.pen_pick.EmptyHand('남음', at)
    monkeypatch.setattr(dv.pen_pick, 'run', run)
    with pytest.raises(RuntimeError, match='못 잡았음'):
        dv.carry_pen(None, None, {}, {}, steps)
    assert ran[1] == [('open', at, at), *route]


@pytest.mark.parametrize('ready, left, ends', [(True, False, None), (True, True, 'carry'), (False, True, 'lift'), (False, False, None)])
def test_photo_while_rising_is_judged_before_going_down(monkeypatch, ready, left, ends):
    monkeypatch.setattr(dv.pen_pick.common, 'ask', lambda text: None)
    points = {k: (np.array([x, 0, z, 0, 180, 0], float), np.zeros(6)) for k, x, z in
              (('home', 0, 400), ('lift', 300, 300), ('grasp', 300, 100), ('carry', 600, 300), ('place', 600, 100))}
    log = []
    arm = SimpleNamespace(cfg={}, ready=lambda _: None, check_pose=lambda _: None, check_joints=lambda _: None,
                          joint=lambda q, p, **_: log.append('J'), line=lambda p, _, **__: log.append(f'{p[0]:.0f},{p[2]:.0f}'))
    hand = SimpleNamespace(shut=False, verify_idle=lambda: None)
    hand.command = lambda shut, close_only=False: setattr(hand, 'shut', shut)
    hand.read = lambda: (0, 1, 6.) if hand.shut else (0, 0, 96.)
    watch = SimpleNamespace(sure=True, start=lambda: log.append('start'), stop=lambda: log.append('stop') or ready,
                            left=lambda: log.append('left') or left, fallback=lambda: log.append('fallback') or not left)

    def go():
        dv.pen_pick.run(arm, hand, dict(tcp='t'), points, 0, dv.pen_pick.STEPS, least=4.2, watch=watch)
    if ends:
        with pytest.raises(dv.pen_pick.EmptyHand) as caught:
            go()
        assert caught.value.at == ends and '600,100' not in log
    else:
        go()
        assert log.index('600,100') > log.index('left' if ready else 'fallback')
    begin = log.index('start')
    assert log[begin:begin+3] == ['start', '300,300', 'stop'] and ('fallback' in log) is not ready
