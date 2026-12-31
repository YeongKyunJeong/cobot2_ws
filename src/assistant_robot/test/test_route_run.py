"""route_run.py로 모드 1의 모든 동작을 가짜 로봇에서 끝까지 돌린다. 원래 프로그램의 main을 그대로 실행한다.

지켜야 하는 것: 새로 놓인 물건에 절대 닿지 않는다. 끝까지 하거나, 물건을 집기 전에 멈추고 책상 전체 자세에 있는다.
"""
from pathlib import Path
import sys
from types import SimpleNamespace as N

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT/'scripts'), str(ROOT/'src/assistant_grasp'), str(ROOT/'src/assistant_hmi'), str(ROOT/'src/assistant_robot/test')]
pytest.importorskip('dsr_msgs2')
import board_erase  # noqa: E402
import book_vision as bv  # noqa: E402
import desk_vision as dv  # noqa: E402
import eraser_route as er  # noqa: E402
import eraser_vision as ev  # noqa: E402
import page_scan as ps  # noqa: E402
import route_run as rr  # noqa: E402
from assistant_robot import pen_real  # noqa: E402
import test_eraser_route as fake  # noqa: E402
import yaml  # noqa: E402

BASE, HOME = fake.Q_BASE, fake.Q_HOME
CFG = yaml.safe_load((ev.CONFIG/'pen_real.yaml').read_text())
WIDTH = dict(eraser=23.5, eraser_return=23.5, pen=5.5, pen_return=5.5, board=43., book=5., write=15.)
THING = dict(
    eraser=('eraser', [*fake.REF['xy'], 11], [76, 28, 20], fake.REF['yaw']),
    eraser_return=('eraser', [222, -259, 11], [76, 28, 20], 179.),
    pen_return=('pen', [355, -283, 6], [133, 11, 11], 92.),
    board=('board_eraser', [277, 95, 24], [121, 50, 27], 89.),
    scan=('math_book', [*ps.BOOK_XY, 7], [ps.SPREAD_MM[0], ps.SPREAD_MM[1], 20], 0.))


class World(fake.World):
    """서비스 요청(call)까지 흉내 내는 로봇. 원래 Arm과 SafeArm의 코드가 그대로 돈다."""

    def __init__(self, task, extra=(), at=None, yaw=None):
        super().__init__(extra, start=HOME)
        self.task, self.extra, self.closed, self.log = task, dict(extra), 0, []
        self.grabbed, self.dropped = [], []
        self.cup_pen = {}            # 연필꽂이의 펜이 기준과 다르게 기댔을 때 바꿀 값
        self.touch, self.selfgap, self.way, self.old = [], [], [], []
        name, center, size, turn = THING.get(task, ('pen', [319, -500, -40], [10, 10, 10], 0.))
        yaw = turn if yaw is None else yaw
        self.name, self.item = name, dict(center=list(center), size=list(size), yaw=yaw)
        if at:
            self.item['center'][:2] = at[:2]
            self.item['center'][2] += at[2] if len(at) > 2 else 0
        self.shape = rr.held_shape(task, fake.POSES)
        self.off = np.zeros(6)          # 실제 팔이 계산 모형과 다른 만큼(mm)
        if at:
            self.boxes.pop('desk_book', None)

    def go(self, path):
        from assistant_grasp.reach import near_turns  # noqa: F401
        path = np.radians(path)
        if self.extra:
            self.touch.append(float(rr.gaps(self.extra, path, self.width, self.held).min()))
        self.selfgap.append(float(er.self_gap(path, self.width).min()))
        near = [abs(np.degrees(q)-BASE).max() < .5 for q in (path[0], path[-1])]
        if any(near):                               # 새로 생긴 길에서는 원래 있는 물건에도 닿지 않아야 한다.
            known = {**er.fixed_boxes(), 'shelf_book': rr.SHELF_BOOK}
            every = rr.gaps(known, path, self.width, self.held)
            ends = np.minimum(every[0], every[-1])
            self.old.append(float((every.min(axis=0)-np.minimum(ends, 10)).min()))
        self.way.append(np.degrees(path[-1]))
        self.q = np.degrees(path[-1])

    def call(self, name, kind, **k):
        if name.endswith('fkin'):
            return N(conv_posx=fake.fk(np.array(k['pos'], float))+self.off)
        if name.endswith('ikin'):
            return super().call(name, kind, pos=np.array(k['pos'], float)-self.off)
        if name.endswith('get_current_posj'):
            return N(pos=list(self.q))
        if name.endswith('get_current_posx'):
            now = fake.HOME['home_tcp_base_mm_deg'] if abs(self.q-HOME).max() < .01 else self.pose()   # 저장한 HOME은 모형과 0.6 mm 다르다.
            return N(task_pos_info=[N(data=[*map(float, now), 0.])])
        if name.endswith('move_joint'):
            self.log.append('J')
            self.go(np.linspace(self.q, k['pos'], 50))
        elif name.endswith('move_line'):
            self.log.append('L')
            self.lines([k['pos']])
        elif name.endswith('spline_task'):
            self.lines([p.data for p in k['pos']])
        return N(robot_system=0, robot_state=1, robot_mode=1, info='GripperDA_v1', success=True, tool_force=[0, 0, self.force()])

    def force(self):
        z = self.pose()[2]
        return 15. if self.task == 'board' and self.closed and z < 54 and self.pose()[0] > 380 else 0.

    def pose(self): return fake.fk(self.q)+self.off

    def lines(self, targets):
        targets = [np.array(t, float)-self.off for t in targets]
        from scipy.spatial.transform import Rotation, Slerp
        from assistant_grasp.choose import follow
        now, path = np.radians(self.q), [self.q]
        for target in targets:
            here, goal = rr.hand_pose(fake.fk(np.degrees(now))), rr.hand_pose(target)
            turn = Slerp([0, 1], Rotation.from_matrix([here[:3, :3], goal[:3, :3]]))
            for t in np.linspace(0, 1, 4 if len(targets) > 1 else 14)[1:]:
                pose = np.eye(4)
                pose[:3, :3], pose[:3, 3] = turn(t).as_matrix(), here[:3, 3]*(1-t)+goal[:3, 3]*t
                now = follow(pose[None], now[None])[0]
                assert np.isfinite(now).all()
                path.append(np.degrees(now))
        self.go(np.array(path))

    def grab(self, held):
        self.width, self.closed = (WIDTH[self.task], 1) if held else (96., 0)
        self.held = self.shape if held else None
        self.log.append('close' if held else 'open')
        (self.grabbed if held else self.dropped).append(self.pose())

    def shoot(self, arm):
        """물건 하나를 더 놓고 찍는다."""
        kept, self.xy = self.boxes, np.array([0., -900.])       # 부모의 지우개는 멀리 치운다.
        self.boxes = {**kept, '찾을 것': self.item}
        try:
            color, depths, lens, tcp = super().shoot(arm)
        finally:
            self.boxes = kept
        eye = ev.matrix(tcp)@fake.CAMERA
        # 찾을 물건의 영역: 그 물건을 뺀 깊이보다 가까운 곳
        from assistant_grasp.locate import cloud
        points = cloud(depths[0].astype(float), lens, eye)
        c, s = np.cos(np.radians(self.item['yaw'])), np.sin(np.radians(self.item['yaw']))
        local = (points[..., :2]-self.item['center'][:2])@np.array([[c, -s], [s, c]])
        top = self.item['center'][2]+self.item['size'][2]/2
        self.mask = (abs(local) < np.array(self.item['size'][:2])/2).all(-1) & (abs(points[..., 2]-top) < 8)
        return color, depths, lens, tcp

    def find(self, _):
        found = super().find(None)
        for one in found:
            one.name = self.name
        return found


class Hand(pen_real.RG2):
    world = None

    def __init__(self, node, cfg):
        self.node, self.cfg, self.client = node, cfg, N(close=lambda: None)

    def read(self): return 0, self.world.closed, self.world.width
    def command(self, held, *, close_only=False): self.world.grab(held)


class Watch:
    sure = True
    def start(self): pass
    def stop(self): return True
    def left(self): return False


def play(monkeypatch, tmp_path, world, *words):
    import fcntl
    import rclpy
    import time
    from assistant_grasp import segment
    put = monkeypatch.setattr
    monkeypatch.setenv('ROS_DOMAIN_ID', '50')            # 프로그램이 확인하는 값일 뿐이다. 아래에서 ROS 연결을 모두 가짜로 바꾼다.
    Hand.world = world
    for name, value in dict(init=lambda *a, **k: None, shutdown=lambda *a, **k: None, create_node=lambda *a, **k: N(
            destroy_node=lambda: None, count_services=lambda _: 0)).items():
        put(rclpy, name, value)
    put(fcntl, 'flock', lambda *a: None)
    put(time, 'sleep', lambda _: None)
    put(pen_real.Arm, 'call', lambda self, name, kind, /, **k: world.call(name, kind, **k))
    put(pen_real, 'RG2', Hand)
    put(pen_real.LOG, 'addHandler', lambda *_: None)
    for module in (ev, bv, ps, rr, board_erase):
        put(module, 'Tee', lambda screen, path: screen)
    for module in (ev, bv, ps, er):
        put(module, 'PHOTOS', tmp_path)
    put(bv, 'LAST', tmp_path/'last.yaml')
    put(ps, 'LAST', tmp_path/'last.json')
    put(segment, 'Segmenter', lambda *a, **k: N(find=world.find))
    put(ev, 'Eye', lambda *a, **k: N(shoot=lambda arm: world.shoot(arm)))
    put(bv, 'Eye', ev.Eye)
    put(ev, 'keep', lambda *a, **k: None)
    put(bv, 'keep', lambda *a, **k: None)
    put(ev, 'env_ready', lambda: True)
    put(bv, 'env_ready', lambda: True)
    put(ev, 'rise_watch', lambda *a: Watch())
    put(dv, 'cup_watch', lambda *a: Watch())
    put(ev, 'hold_checker', lambda *a: lambda: True)
    refs = {k: yaml.safe_load(v['ref'].read_text()) for k, v in dv.KINDS.items() if v['ref'].exists()}
    real = dv.looker

    def looker(kind):
        if kind['grasp'] == 'pen_grasp':
            def look(*_): return {**{k: refs['pen'][k] for k in ('xy', 'way', 'cup')}, **world.cup_pen}
            return look
        return real(kind)
    put(dv, 'looker', looker)
    put(bv, 'measure', lambda *a: None)
    put(bv, 'decide', lambda taught, *a: taught)
    put(ps, 'flatten', lambda *a: None)
    put(ps, 'find_columns', lambda *a: ps.COLUMNS)
    put(ps, 'upside_down', lambda *a: (False, 1.))          # 가짜 사진에는 글씨가 없다.
    put(ps, 'Signal', lambda *a: N(base=dict(scan_id='t'), send=lambda *a, **k: world.log.append(a[0]), abort=lambda: None))
    put(ps, 'Shooter', lambda *a: N(count=lambda key: 3, shoot=lambda key, i: str(i), finish=lambda: None, folder='t'))
    put(sys, 'argv', ['route_run.py', *(words if 'resume' in words else (world.task, *words))])
    rr.main()


def at_base(world):
    return abs(world.q-BASE).max() < .5


def check(world):
    assert min(world.selfgap, default=99) > 40, min(world.selfgap)
    assert not world.old or min(world.old) > -5, world.old
    assert not world.touch or min(world.touch) > 0, world.touch


WORDS = dict(write=['2x=10'], scan=['--page', 'right'])
TASKS = tuple(rr.JOBS)


@pytest.mark.parametrize('task', TASKS)
def test_every_task_runs_from_the_desk_view(monkeypatch, tmp_path, capfd, task):
    """물건이 없으면 처음부터 끝까지 하고, HOME에 한 번도 들르지 않고 책상 전체 자세로 돌아온다."""
    world = World(task)
    play(monkeypatch, tmp_path, world, *WORDS.get(task, []))
    assert at_base(world) and world.width == 96 and ('close' in world.log) == (task != 'scan')
    assert not any(abs(q-HOME).max() < .5 for q in world.way)
    assert '피해 갑니다\n' not in capfd.readouterr().out.replace('이것을 피해 갑니다', '')
    check(world)


def test_eraser_beside_the_whiteboard_is_not_picked(monkeypatch, tmp_path, capfd):
    """2026-12-31 실물에서 지우개를 집다가 화이트보드를 부러뜨렸다. 손가락이 닫히며 내려오는 자리에 판이 있으면 내려가기 전에 멈춘다."""
    world = World('eraser', at=(500, -80), yaw=179.)
    with pytest.raises(SystemExit):
        play(monkeypatch, tmp_path, world)
    assert at_base(world) and 'close' not in world.log and 'L' not in world.log      # 곧게 내려가지 않았다.
    assert '손가락이 지나갈 자리에 화이트보드' in capfd.readouterr().out


def test_finger_room_sees_the_board_and_things_that_moved():
    pose, now = np.array(fake.POSES['eraser_grasp']['tcp_base_mm_deg'], float), dict(xy=fake.REF['xy'], yaw=fake.REF['yaw'], size=[76, 28, 20], floor=1.)
    ev.check_fingers(pose)                                    # 저장한 자리는 된다.
    assert 10 < ev.finger_room(pose)['화이트보드'] < 20
    for up in (25, 40):
        with pytest.raises(ValueError, match='화이트보드'):
            ev.check_fingers(pose+[0, up, 0, 0, 0, 0])
    # 판을 지우개 쪽으로 옮겨 놓으면 재 둔 자리로는 모른다. 사진의 점으로 안다.
    x, y = np.meshgrid(np.arange(380, 520, 3.), np.arange(-220, 20, 3.))
    for edge, blocked in ((-50., False), (-75., True)):
        points = np.stack([x, y, np.where(y > edge, 21., 1.)], -1)
        if blocked:
            with pytest.raises(ValueError, match='옆에 있는 물건이'):
                ev.check_fingers(pose, points, now)
        else:
            ev.check_fingers(pose, points, now)


@pytest.mark.parametrize('page', ['left', 'right'])
@pytest.mark.parametrize('at, yaw', [((395, -385), 40.), ((380, -385), 90.), ((395, -385), -45.), ((330, -400), 0.)])
def test_book_is_scanned_where_the_desk_photo_shows_it(monkeypatch, tmp_path, capfd, at, yaw, page):
    """지난번 자리가 아니라 전체 사진에서 본 자리로 바로 가고, 돌아간 책도 한 번 가까이서 보고 훑는다."""
    (tmp_path/'last.json').write_text('[507.0, -417.0]')     # 옮기기 전의 자리
    world = World('scan', at=at, yaw=yaw)
    looks, find = [], ps.look_target
    monkeypatch.setattr(ps, 'look_target', lambda *a: looks.append(a[3]) or find(*a))
    play(monkeypatch, tmp_path, world, '--page', page)
    assert np.linalg.norm(looks[0]-np.array(at)) < 35 and len(looks) == 1
    assert at_base(world) and world.log.count('start') == world.log.count('end') > 1
    check(world)


def test_far_book_is_viewed_from_as_near_as_the_arm_gets(monkeypatch, tmp_path, capfd):
    """2026-12-31 15:27 실물에서 멈춘 자리. 오른쪽 쪽은 팔이 안 닿으므로 내려가지 않고 돌아와 어디로 옮길지 알린다."""
    world = World('scan', at=(507, -417))
    play(monkeypatch, tmp_path, world, '--page', 'left')
    assert at_base(world) and 'end' in world.log
    world = World('scan', at=(507, -417))
    with pytest.raises(SystemExit):
        play(monkeypatch, tmp_path, world, '--page', 'right')
    assert at_base(world) and 'start' not in world.log and '왼쪽으로 11 cm' in capfd.readouterr().out
    check(world)


def test_book_on_the_shelf_or_a_low_bump_is_not_an_open_book():
    points = np.stack([*np.meshgrid(np.linspace(300, 700, 400), np.linspace(-500, -200, 300)), np.full((300, 400), 15.)], -1)
    book = N(name='math_book', mask=np.ones((300, 400), bool))
    middle, turn, size = rr.open_book([book], points)
    assert np.allclose(middle, [500, -350], atol=3) and abs(turn) < 1 and np.allclose(size, [400, 300], atol=6)
    assert rr.open_book([book], points+[0, 0, 200]) is None and rr.open_book([N(name='pen', mask=book.mask)], points) is None
    found = middle, turn, size
    assert rr.on_book(dict(center=[520, -300, 25], size=[40, 40, 50]), found)
    assert not rr.on_book(dict(center=[520, -300, 100], size=[40, 40, 200]), found)      # 책 위에 선 물건은 피한다.
    assert not rr.on_book(dict(center=[750, -300, 25], size=[40, 40, 50]), found)


# 여러 자리에 놓은 높은 물건 (X, Y, 폭, 높이)
SPOTS = ((365, -235, 40, 200), (400, -20, 40, 260), (330, -160, 30, 190), (560, -230, 60, 280), (250, -120, 40, 240), (480, 60, 50, 230),
         (600, -60, 40, 330), (430, -330, 50, 220))


@pytest.mark.parametrize('spot', SPOTS)
@pytest.mark.parametrize('task', TASKS)
def test_never_touches_a_new_thing(monkeypatch, tmp_path, capfd, task, spot):
    x, y, wide, tall = spot
    world = World(task, {'새것': dict(center=[x, y, tall/2], size=[wide, wide, tall])})
    world.q = BASE.copy()                    # HOME에서 오는 첫 길은 사진이 없어 새 물건을 모른다. 그래서 여기서 시작한다.
    stop = []
    try:
        play(monkeypatch, tmp_path, world, *WORDS.get(task, []))
        done = True
    except SystemExit as error:
        done, stop = False, [str(error)]
    out = capfd.readouterr().out
    why = [line for line in out.splitlines() if '중단' in line] or stop
    around = out.count('곳을 거쳐')
    print(f'결과 {task} {spot[:2]}: '+(f'완주, 피해 간 이동 {around}번' if done else f'멈춤(쥠 {world.closed}, 제자리 {at_base(world)}) {why}')+f', 최소 {min(world.touch, default=999):.0f} mm')
    check(world)
    assert done or not world.closed, why       # 물건을 든 채 멈추지 않는다.
    assert at_base(world) and world.width == 96, why


def test_home_goes_to_the_real_home(monkeypatch, tmp_path):
    world = World('home')
    world.q = BASE.copy()
    play(monkeypatch, tmp_path, world)
    assert abs(world.q-HOME).max() < .5


def test_original_programs_are_put_back(monkeypatch, tmp_path):
    arm, find = pen_real.Arm, ev.find_eraser
    play(monkeypatch, tmp_path, World('eraser'), '--hover')
    assert pen_real.Arm is arm and ev.find_eraser is find


def test_operator_stop_never_moves_again(monkeypatch, tmp_path):
    """작업자가 Ctrl+C로 멈추면 그 자리에 있는다."""
    world = World('eraser')
    original, moves = world.call, []

    def call(name, kind, **k):
        if name.endswith('move_joint'):
            moves.append(name)
            if len(moves) == 3:
                raise KeyboardInterrupt
        return original(name, kind, **k)
    world.call = call
    with pytest.raises(SystemExit):
        play(monkeypatch, tmp_path, world)
    assert len(moves) == 3


# 21:27에 실제로 놓였던 학생 책상 (495, -450)과 다른 자리들. 셋째 값은 나무 책상보다 낮은 만큼이다.
@pytest.mark.parametrize('at,yaw', [((495, -450, -4), 65.), ((430, -400, -4), 10.), ((560, -200), 120.), ((330, -230), 0.), ((600, -420, -4), 90.)])
@pytest.mark.parametrize('task', ['eraser', 'eraser_return'])
def test_goes_to_the_eraser_wherever_it_is(monkeypatch, tmp_path, capfd, task, at, yaw):
    """옮겨 놓은 자리로 바로 가서 집고 저장한 자리에 놓는다. 옛 자리에는 가지 않는다. 못 집는 자리면 집지 않고 돌아온다."""
    world = World(task, at=at, yaw=yaw)
    world.off = np.array([.5, -.5, .4, 0, 0, 0])      # 21:31에 0.79 mm 어긋나 멈췄다.
    world.q = BASE.copy()
    try:
        play(monkeypatch, tmp_path, world)
        done = True
    except SystemExit:
        done = False
    out = capfd.readouterr().out
    print(f'결과 {task} {at[:2]} {yaw}: 완주 {done} ', [x for x in out.splitlines() if '중단' in x], out.count('거쳐'), '번 피해 감')
    check(world)
    assert at_base(world) and world.width == 96
    if done:
        place = fake.POSES['eraser_place' if task == 'eraser' else 'eraser_grasp']['tcp_base_mm_deg']
        assert np.linalg.norm(world.grabbed[0][:2]-at[:2]) < 15 and np.linalg.norm(world.dropped[-1][:2]-place[:2]) < 1
    else:
        assert not world.grabbed
    assert done or at in ((330, -230), (600, -420, -4))     # 연필꽂이 바로 옆, 팔이 닿지 않는 곳


@pytest.mark.parametrize('task,at', [('eraser', (222, -259)), ('eraser_return', (450, -118))])
def test_already_there_is_told_without_moving(monkeypatch, tmp_path, capfd, task, at):
    world = World(task, at=at)
    world.q = BASE.copy()
    with pytest.raises(SystemExit):
        play(monkeypatch, tmp_path, world)
    assert '이미' in capfd.readouterr().out and not world.way


@pytest.mark.parametrize('high,low', [('lift', 'grasp'), ('carry', 'place')])
@pytest.mark.parametrize('turn', [0, 180])
@pytest.mark.parametrize('held', [True, False])
def test_resume_puts_the_held_eraser_down(monkeypatch, tmp_path, high, low, turn, held):
    """21:31처럼 지우개를 쥐고 0.8 mm 어긋나 멈춘 자리에서 바로 아래에 내려놓고 책상 전체 자세로 간다."""
    world = World('eraser', at=(700, -100))
    world.off = np.array([.5, -.5, .4, 0, 0, 0])
    pose = np.array(fake.POSES['eraser_'+high]['tcp_base_mm_deg'], float)
    pose[3] = (pose[3]+turn+180) % 360-180
    world.q = np.array(fake.World.call(world, 'ikin', None, pos=pose).conv_posj)
    if held:
        world.grab(True)
    world.log.clear()
    play(monkeypatch, tmp_path, world, 'resume')
    assert at_base(world) and world.width == 96
    assert ('open' in world.log) == held
    if held:
        goal = fake.POSES['eraser_'+low]['tcp_base_mm_deg']
        assert np.linalg.norm(world.dropped[-1][:3]-goal[:3]) < .5


def test_resume_refuses_elsewhere(monkeypatch, tmp_path):
    world = World('eraser', at=(700, -100))
    world.q = BASE.copy()
    world.grab(True)
    world.log.clear()
    with pytest.raises(SystemExit):
        play(monkeypatch, tmp_path, world, 'resume')
    assert not world.log and world.width < 90


# 21:48, 21:50에 놓을 곳에 걸쳐 있던 물체와, 놓을 곳을 다 덮는 물체들
@pytest.mark.parametrize('center,size', [([280, -260, 100], [160, 140, 200]), ([230, -195, 100], [130, 130, 200]), ([215, -258, 60], [60, 60, 120]),
                                         ([240, -290, 130], [90, 70, 260]), ([300, -270, 40], [200, 100, 80])])
def test_puts_the_eraser_beside_a_blocked_place(monkeypatch, tmp_path, capfd, center, size):
    """놓을 곳에 물체가 있으면 닿지 않고 피해 가서 가까운 빈 책상에 놓는다."""
    world = World('eraser', {'물체': dict(center=center, size=size)}, at=(464, -113), yaw=170.)
    world.q = BASE.copy()
    world.off = np.array([.5, -.5, .4, 0, 0, 0])
    try:
        play(monkeypatch, tmp_path, world)
    finally:
        out = capfd.readouterr().out
        print('결과', center, [x for x in out.splitlines() if '중단' in x or '놓을 곳이' in x or '거쳐' in x], world.dropped)
    check(world)
    assert at_base(world) and world.width == 96 and '옆의 빈 자리' in out
    saved, new = np.array(fake.POSES['eraser_place']['tcp_base_mm_deg'][:3]), world.dropped[-1][:3]
    assert 20 < np.linalg.norm(new[:2]-saved[:2]) < rr.OTHER_MM and abs(new[2]-saved[2]) < .5
    away = np.maximum(abs(new[:2]-center[:2])-np.array(size[:2])/2, 0)
    assert np.linalg.norm(away) > 14                          # 놓은 지우개가 물체에 걸치지 않는다.


def test_no_free_spot_stops_before_picking(monkeypatch, tmp_path, capfd):
    world = World('eraser', {'넓은 것': dict(center=[260, -390, 90], size=[300, 460, 180])}, at=(464, -113), yaw=170.)
    world.q = BASE.copy()
    with pytest.raises(SystemExit):
        play(monkeypatch, tmp_path, world)
    assert '빈 자리도 못 찾음' in capfd.readouterr().out and not world.grabbed and at_base(world)


@pytest.mark.parametrize('size,seen', [([14, 14, 380], True), ([20, 20, 250], True), (None, False)])
def test_small_depth_specks_are_not_things(size, seen):
    """21:50에 책 사이에서 깊이가 작게 튀어 없는 기둥이 생겼다. 가는 막대는 그대로 찾는다."""
    world = fake.World({} if size is None else {'막대': dict(center=[530, -230, size[2]/2], size=size)}, start=BASE)
    _, depths, lens, tcp = world.shoot(None)
    if size is None:
        depths = depths.copy()
        depths[:, 300:316, 700:714] = 667
    result = er.around(depths, lens, ev.matrix(tcp)@fake.CAMERA, tcp, er.fixed_boxes())
    assert bool(result['new']) == seen


@pytest.mark.parametrize('center,size', [([382, -234, 121], [98, 59, 242]),
                                         ([499, -250, 114], [120, 110, 228]), ([513, -281, 137], [122, 144, 275])])
def test_looks_from_another_side_when_the_usual_view_is_blocked(monkeypatch, tmp_path, center, size):
    """지우개를 가까이서 보는 자리에 높은 물건이 있으면 다른 방향에서 보고 끝까지 간다."""
    world = World('eraser', {'물체': dict(center=center, size=size)}, at=(464, -113), yaw=170.)
    world.q = BASE.copy()
    play(monkeypatch, tmp_path, world)
    check(world)
    assert at_base(world) and world.dropped and world.width == 96


def test_thing_too_close_to_the_eraser_stops_before_picking(monkeypatch, tmp_path, capfd):
    """벌린 집게가 들어갈 틈이 없으면(계산으로 5 mm 겹침) 내려가지 않고 멈춘다."""
    world = World('eraser', {'물체': dict(center=[453, -224, 117], size=[107, 101, 235])}, at=(464, -113), yaw=170.)
    world.q = BASE.copy()
    with pytest.raises(SystemExit):
        play(monkeypatch, tmp_path, world)
    check(world)
    assert '집을 수 없음' in capfd.readouterr().out and not world.grabbed and at_base(world)


# 펜 놓을 곳 (355, -283)을 덮거나 걸치는 물체들
@pytest.mark.parametrize('center,size', [([355, -283, 100], [60, 60, 200]), ([330, -300, 60], [120, 120, 120]), ([400, -250, 125], [90, 90, 250]),
                                         ([355, -350, 50], [100, 60, 100])])
def test_puts_the_pen_beside_a_blocked_place(monkeypatch, tmp_path, capfd, center, size):
    """펜도 놓을 곳이 막혔으면 닿지 않고 가까운 빈 책상에 놓는다. 나중에 pen_return이 집을 수 있는 곳이어야 한다."""
    world = World('pen', {'물체': dict(center=center, size=size)}, at=(100, -550))
    world.q = BASE.copy()
    world.off = np.array([.5, -.5, .4, 0, 0, 0])
    try:
        play(monkeypatch, tmp_path, world)
    finally:
        out = capfd.readouterr().out
        print('결과', center, [x for x in out.splitlines() if x.startswith('중단') or '놓을 곳이 막' in x or '거쳐' in x])
    check(world)
    assert at_base(world) and world.width == 96 and '옆의 빈 자리' in out
    new, saved = world.dropped[-1][:3], np.array(fake.POSES['pen_place']['tcp_base_mm_deg'][:3])
    assert 19 < np.linalg.norm(new[:2]-saved[:2]) < rr.OTHER_MM and abs(new[2]-saved[2]) < .5
    lying = new[:2]+rr.PLACES['pen'][1]
    assert all(low < v < high for v, (low, high) in zip(lying, dv.DESK_MM)) and np.linalg.norm(lying-dv.CUP['xy']) > dv.CUP_GAP_MM
    away = np.maximum(abs(lying-center[:2])-np.array(size[:2])/2-[5, 66], 0)
    assert np.linalg.norm(away) > 0                          # 놓인 펜이 물체에 걸치지 않는다.


@pytest.mark.parametrize('center,size', [([340, -200, 150], [50, 50, 300]), ([400, -200, 160], [60, 60, 320])])
def test_pen_goes_around_a_tall_thing(monkeypatch, tmp_path, capfd, center, size):
    world = World('pen', {'물체': dict(center=center, size=size)}, at=(100, -550))
    world.q = BASE.copy()
    try:
        play(monkeypatch, tmp_path, world)
        done = True
    except SystemExit:
        done = False
    out = capfd.readouterr().out
    print('결과', center, done, [x for x in out.splitlines() if x.startswith('중단') or '놓을 곳이 막' in x or '거쳐' in x])
    check(world)
    assert at_base(world) and world.width == 96


def test_open_book_is_not_an_empty_desk():
    """얇은 책은 높이로는 책상과 구분되지 않아 사진에서 찾은 영역으로 본다."""
    x, y = np.meshgrid(np.arange(0, 400, 4.), np.arange(-400, 0, 4.))
    points = np.stack([x, y, np.full(x.shape, 5.)], -1)
    book = x > 200
    assert rr.covered(points, book, (230, -200), (45, 25)) and not rr.covered(points, book, (100, -200), (45, 25))


BRIDGED = [task for task in TASKS if task.removesuffix('_return') in ('pen', 'eraser', 'book')]


def bridged(monkeypatch, tmp_path, world, *words):
    """로봇 서버처럼 action_bridge.py를 끼워 돌리고, 서버가 받을 (종류, 값) 목록을 반환한다."""
    import action_bridge
    import book_pick
    sent = []
    monkeypatch.setattr(action_bridge.termios, 'tcflush', lambda *_: None)
    monkeypatch.setattr(action_bridge.Bridge, 'send', lambda self, kind, **values: sent.append((kind, values)))
    for module, names in ((book_pick, ('report', 'ask')), (er, ('ask',)), (ev, ('find_eraser', 'measure')), (dv, ('cup_pen',)),
                          (bv, ('shoot', 'measure', 'decide'))):
        for name in names:                       # 다리가 바꾼 것을 시험이 끝나면 되돌리게 한다.
            monkeypatch.setattr(module, name, getattr(module, name))
    action_bridge.connect_vision(action_bridge.Bridge(-1, 'task-1', 'step-1'), rr)
    try:
        play(monkeypatch, tmp_path, world, '--go-home', *words)
        return sent, None
    except SystemExit as error:
        return sent, error


@pytest.mark.parametrize('task', BRIDGED)
def test_the_server_gets_every_stage_and_the_arm_ends_at_home(monkeypatch, tmp_path, task):
    """로봇 서버가 성공으로 보는 신호를 모두 보내고, 다음 프로그램이 시작할 수 있게 HOME에서 끝난다."""
    world = World(task)
    sent, error = bridged(monkeypatch, tmp_path, world)
    assert error is None and abs(world.q-HOME).max() < .5 and world.width == 96
    assert [v['name'] for k, v in sent if k == 'stage'] == ['OBSERVING', 'GRASPING', 'MOVING', 'PLACING', 'VERIFYING', 'RETREATING']
    assert [v['placed'] for k, v in sent if k == 'released'] == [True]
    assert any('HOME으로' in v.get('text', '') for _, v in sent)
    check(world)


@pytest.mark.parametrize('task', ['eraser_return', 'pen'])
def test_after_a_failure_the_empty_hand_goes_home(monkeypatch, tmp_path, task):
    """물건을 재지 못하면 못 찾았다고 알리고 HOME으로 간다."""
    def lost(*_):
        raise ValueError('화면에서 물건을 찾지 못함')
    world = World(task)
    monkeypatch.setattr(ev, 'measure', lost)
    monkeypatch.setattr(ev, 'find_eraser', lambda *a, **k: ev.measure())
    sent, error = bridged(monkeypatch, tmp_path, world)
    assert error is not None and ('missing', {}) in sent and 'close' not in world.log
    assert abs(world.q-HOME).max() < .5


def test_operator_stop_does_not_go_home(monkeypatch, tmp_path):
    """작업자가 멈추면 --go-home이어도 그 자리에 있는다."""
    world, moves = World('eraser'), []
    original = world.call

    def call(name, kind, **k):
        if name.endswith('move_joint'):
            moves.append(name)
            if len(moves) == 3:
                raise KeyboardInterrupt
        return original(name, kind, **k)
    world.call = call
    _, error = bridged(monkeypatch, tmp_path, world)
    assert error is not None and rr.by_person(error) and len(moves) == 3


# 집어 오기: (물건 자리, 회전, 장애물 가운데, 크기). 전에는 모두 멈추던 자리다.
BACK_CASES = dict(
    home_is_taken=((242, -256), 161., (476, -104), (88, 56, 159), True),          # 제자리 위에 물건이 있어 옆에 놓는다.
    no_room_to_open=((214, -285), 201., (469, -237), (67, 97, 264), True),        # 제자리에서 집게를 벌릴 수 없어 옆에 놓는다.
    fingers_open_into_it=((322, -351), 203., (417, -107), (89, 64, 131), True),   # 집게를 반대로 돌리면 벌릴 때 닿는 자리는 쓰지 않는다.
    camera_side=((293, -280), 177., (432, -289), (67, 96, 201), False))           # 카메라 쪽이 걸려 집게를 반대로 돌려 집는다.


@pytest.mark.parametrize('case', BACK_CASES)
def test_bringing_the_eraser_back_avoids_things_like_giving_it(monkeypatch, tmp_path, capfd, case):
    """지우개를 집어 올 때도 갖다줄 때처럼 피해 가고, 제자리가 막히면 나무 책상의 빈 옆자리에 놓는다."""
    at, yaw, (x, y), size, beside = BACK_CASES[case]
    world = World('eraser_return', {'물체': dict(center=[x, y, size[2]/2], size=list(size))}, at=at, yaw=yaw)
    world.q = BASE.copy()
    play(monkeypatch, tmp_path, world)
    check(world)
    home = np.array(fake.POSES['eraser_grasp']['tcp_base_mm_deg'][:2])
    down = world.dropped[-1]
    assert world.log.count('close') == 1 and at_base(world) and world.width == 96
    assert ('옆의 빈 자리' in capfd.readouterr().out) == beside
    assert (np.linalg.norm(down[:2]-home) > 15) == beside
    assert np.linalg.norm(down[:2]-home) < rr.OTHER_MM+5 and down[1] > -290        # 학생 책상에는 놓지 않는다.
    assert rr.pen_pick.TURN_DEG == 100.


def test_bringing_the_pen_back_goes_around_a_thing(monkeypatch, tmp_path, capfd):
    """책상의 펜과 연필꽂이 사이 옆에 물건이 있으면 돌아가서 꽂는다."""
    world = World('pen_return', {'물체': dict(center=[501, -198, 79.5], size=[92, 62, 159])}, at=(409, -353), yaw=99.)
    world.q = BASE.copy()
    play(monkeypatch, tmp_path, world)
    check(world)
    assert at_base(world) and world.log.count('close') == 1 and '피해 갑니다' in capfd.readouterr().out.replace('이것을 피해 갑니다', '')


@pytest.mark.parametrize('words, asks', [((), False), (('--auto',), False), (('--ask',), True)])
def test_enter_is_only_asked_for_when_wanted(monkeypatch, tmp_path, words, asks):
    """안 붙이면 Enter 없이 끝까지 가고, --ask는 안에서 부르는 원래 프로그램까지 이어진다."""
    asked = []
    monkeypatch.setattr('builtins.input', lambda text: asked.append(text) or '')
    world = World('eraser')
    world.q = BASE.copy()
    play(monkeypatch, tmp_path, world, *words)
    assert at_base(world) and world.log.count('close') == 1
    assert any('닫습니다' in text for text in asked) == asks and bool(asked) == asks


def test_pen_leaning_the_other_way_is_taken_by_turning_the_wrist(monkeypatch, tmp_path):
    """12-31 14:29 실물에서 손목(J6)이 100도를 넘는다고 거절한 자리. 손목은 한도 없이 돌아서 끝까지 간다."""
    world = World('pen')
    world.q, world.cup_pen = BASE.copy(), dict(xy=[347.6, -114.3], way=-51.)
    play(monkeypatch, tmp_path, world)
    check(world)
    assert at_base(world) and world.log.count('close') == 1


def test_route_found_before_grasping_is_used_again(monkeypatch, tmp_path):
    """집기 전에 찾은 돌아가는 길은 갈 때 다시 찾지 않는다."""
    from assistant_grasp.route import Route
    world, found, plan = World('pen_return', {'물체': dict(center=[501, -198, 79.5], size=[92, 62, 159])}, at=(409, -353), yaw=99.), [], Route.plan
    world.q = BASE.copy()

    def count(self, *args):
        path = plan(self, *args)
        found.append((world.log.count('close'), len(path)))
        return path
    monkeypatch.setattr(Route, 'plan', count)
    play(monkeypatch, tmp_path, world)
    check(world)
    assert [one for one in found if one[1] > 2] and not [one for one in found if one[0] and one[1] > 2]
