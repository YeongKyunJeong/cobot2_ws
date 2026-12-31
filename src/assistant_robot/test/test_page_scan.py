"""펼친 책 훑기(scripts/page_scan.py)의 계산 시험. 로봇과 카메라 없이 가상의 책으로 본다."""
from pathlib import Path
import sys
from types import SimpleNamespace

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT/'scripts'), str(ROOT/'src/assistant_grasp')]
pytest.importorskip('cv2')
import page_scan as ps  # noqa: E402

LENS = np.array([[906., 0, 646], [0, 906, 363], [0, 0, 1]])
CAMERA = ps.ev.camera_in_tcp('GripperDA_v1')


def shot(xy=ps.BOOK_XY, yaw=0., tilt=(0., 0.), height=(20., 20.), size=ps.SPREAD_MM, at=ps.BOOK_XY, turn=0.):
    """책을 내려다본 (베이스 기준 점, 책 영역)을 만든다. tilt는 왼쪽, 오른쪽 쪽의 좌우 기울기(도), turn은 카메라를 돌린 각도다."""
    tcp = ps.camera_pose([*at, ps.LOOK_Z], [*ps.unit(turn)[0], 0], [0, 0, 1], ps.LOOK_MM, CAMERA)
    eye = ps.ev.matrix(tcp)@CAMERA
    v, u = np.indices((720, 1280))[:, ::4, ::4]
    rays = np.stack([(u-LENS[0, 2])/LENS[0, 0], (v-LENS[1, 2])/LENS[1, 1], np.ones(u.shape)], -1)@eye[:3, :3].T
    c, s = np.cos(np.radians(yaw)), np.sin(np.radians(yaw))
    points = eye[:3, 3]+rays*((3-eye[2, 3])/rays[..., 2])[..., None]
    mask = np.zeros(u.shape, bool)
    for sign, angle, z in zip((-1, 1), tilt, height):
        slope, middle = np.tan(np.radians(angle)), np.array(xy)+sign*size[0]/4*np.array([c, s])
        normal = np.array([-slope*c, -slope*s, 1])
        far = ((np.r_[middle, z]-eye[:3, 3])@normal)/(rays@normal)
        hit = eye[:3, 3]+rays*far[..., None]
        side, along = (hit[..., :2]-middle)@[c, s], (hit[..., :2]-middle)@[s, -c]
        inside = (abs(side) <= size[0]/4) & (abs(along) <= size[1]/2)
        points[inside], mask = hit[inside], mask | inside
    return points, mask


def with_columns(**change):
    points, mask = shot(**change)
    book = ps.measure_book(points, mask)
    ps.add_columns(book, ps.COLUMNS, points, mask)
    return book, points


def test_camera_looks_straight_at_the_paper_like_the_taught_poses():
    # 비전 담당이 준 네 자세는 화면 오른쪽이 -X, 화면 아래가 +Y였다.
    eye = ps.ev.matrix(ps.camera_pose([400, -400, 20], [1, 0, 0], [0, 0, 1], 210, CAMERA))@CAMERA
    assert np.allclose(eye[:3, 3], [400, -400, 230])
    assert np.allclose(eye[:3, :3], [[-1, 0, 0], [0, 1, 0], [0, 0, -1]], atol=1e-6)


def test_book_pages_and_tilt_are_measured():
    points, mask = shot(yaw=3., tilt=(5., -4.), height=(32., 10.))
    book = ps.measure_book(points, mask)
    assert np.linalg.norm(book['xy']-ps.BOOK_XY) < 5 and abs(book['yaw']-3) < 1
    left, right = book['pages']['left'], book['pages']['right']
    assert left['center'][0] < right['center'][0]
    assert abs(left['tilt'][0]-5) < .5 and abs(right['tilt'][0]+4) < .5
    assert abs(left['center'][2]-32) < 2 and abs(right['center'][2]-10) < 2


@pytest.mark.parametrize('change,text', [(dict(size=(220., 300.)), '크기'), (dict(size=(440., 220.)), '크기')])
def test_wrong_book_is_refused(change, text):
    with pytest.raises(ValueError, match=text):
        ps.measure_book(*shot(**change))


def test_book_cut_by_the_screen_is_noticed():
    assert not ps.touches(shot()[1])
    assert ps.touches(shot(xy=(395., -320.))[1])


def test_only_a_large_book_is_picked():
    small, large = np.zeros((72, 128), bool), np.zeros((72, 128), bool)
    small[:10, :10], large[10:60, 10:110] = True, True
    seen = [SimpleNamespace(name='math_book', mask=m) for m in (small, large)]
    assert ps.pick_book(seen, large.shape) is seen[1].mask
    with pytest.raises(ValueError, match='안 보임'):
        ps.pick_book(seen[:1], large.shape)


@pytest.mark.parametrize('tilt', [(0., 0.), (8., -6.)])
def test_sweep_keeps_distance_direction_and_shows_whole_page(tilt):
    book, _ = with_columns(tilt=tilt)
    assert list(book['columns']) == [('left', 1, ''), ('left', 2, ''), ('right', 1, ''), ('right', 2, '')]
    for name, page in book['columns'].items():
        assert abs((page['center'][:2]-book['xy'])@book['across']-page['side']) < .1
        eyes = [ps.ev.matrix(p)@CAMERA for p in ps.sweep(book, name, LENS, 720, CAMERA, ps.NEAR_MM)]
        for eye in eyes:
            assert abs((eye[:3, 3]-page['center'])@page['normal']-210) < 1
            assert np.degrees(np.arccos(-eye[:3, 2]@page['normal'])) < .1
        assert np.allclose(eyes[0][:3, :3], eyes[1][:3, :3], atol=1e-6)
        assert eyes[0][1, 3] > eyes[1][1, 3]        # 쪽의 위(Y가 큰 쪽)에서 아래로 간다.
        half = book['size'][1]/2
        for eye, along in zip(eyes, (-half, half)):  # 쪽의 위와 아래 끝이 화면 안에 있다.
            spot = np.linalg.inv(eye)@np.r_[page['center']+np.r_[book['down']*along, page['slope']*along], 1]
            assert 0 < LENS[1, 1]*spot[1]/spot[2]+LENS[1, 2] < 720


def test_yaw_does_not_jump_with_the_pages_tilted():
    for yaw in (-4., 0., 2.5):
        assert abs(ps.measure_book(*shot(yaw=yaw, tilt=(16., -4.)))['yaw']-yaw) < 1


def test_too_tilted_page_is_refused():
    book, _ = with_columns()
    book['columns']['left', 1, '']['tilt'] = (ps.TILT_MAX+2, 0.)
    with pytest.raises(ValueError, match='눌러'):
        ps.sweep(book, ('left', 1, ''), LENS, 720, CAMERA, ps.NEAR_MM)


def test_open_gripper_is_clear_and_closed_gripper_is_not():
    book, points = with_columns()
    poses = ps.sweep(book, ('left', 1, ''), LENS, 720, CAMERA, ps.NEAR_MM)
    around = ps.obstacles(points)
    assert ps.hand_gap(poses, 96., around) > ps.CLEAR_MM
    assert ps.hand_gap(poses, 0., around) < 6


def page_picture(shift=0):
    """글씨 줄이 두 단씩 있는 편 사진을 만든다."""
    flat = np.full((300*ps.FLAT, 420*ps.FLAT, 3), 200, np.uint8)
    for pair in ps.COLUMNS.values():
        for middle, wide in pair:
            a, b = (int((middle+shift+s*wide/2+210)*ps.FLAT) for s in (-1, 1))
            for row in range(90, 810, 45):
                flat[row:row+8, a:b:4] = 60
    return flat


def test_columns_are_found_by_their_letters():
    for shift in (-5, 0, 5):
        found = ps.find_columns(page_picture(shift))
        for name, known in ps.COLUMNS.items():
            for (middle, wide), (want, size) in zip(found[name], known):
                assert abs(middle-want-shift) < 5 and abs(wide-size) < 10


def test_known_columns_are_used_when_nothing_is_written():
    assert ps.find_columns(np.full((900, 1260, 3), 200, np.uint8)) == {k: list(v) for k, v in ps.COLUMNS.items()}


def scan_parts(monkeypatch, shoot):
    """drive를 돌릴 가짜 로봇, 신호, 길을 만든다. 무엇을 했는지는 log에 차례로 남는다."""
    monkeypatch.setattr(ps.ev.common.common, 'AUTO', True)
    log = []
    signal = ps.Signal.__new__(ps.Signal)
    signal.base, signal.key, signal.kind = {}, None, lambda data: data

    def publish(text):
        sent = ps.json.loads(text)
        log.append((sent['event'], sent['column'], len(sent.get('photos', ()))))
    signal.out = SimpleNamespace(publish=publish, get_subscription_count=lambda: 1)

    def spot(x):
        return np.array([x, 0, 0, 0, 0, 0.]), np.full(6, x)
    arm = SimpleNamespace(cfg=dict(tcp='t'), ready=lambda _: None, check_pose=lambda _: None, check_joints=lambda _: None,
                          joint=lambda q, _: log.append(('J', q[0])), line=lambda p, _: log.append(('L', p[0])))
    hand = SimpleNamespace(read=lambda: (0, 0, 96.))
    route = []
    for number, x in ((1, 0.), (2, 100.)):
        route += [('J', spot(x), '', None), ('L', spot(x+4), '', ('left', number, ''))]
    route.append(('J', spot(-1.), '', None))
    exits = {('left', 1, ''): [('L', spot(50.), '', None), ('J', spot(-1.), '', None)]}
    return log, signal, arm, hand, spot(0.), (route, exits), SimpleNamespace(count=lambda key: 3, folder='f', shoot=shoot, finish=lambda: None)


def test_each_column_is_photographed_between_its_signals(monkeypatch):
    names = []

    def shoot(key, number):
        names.append((key[1], number))
        return f'{key[1]}_{number}'
    log, signal, arm, hand, start, route, shooter = scan_parts(monkeypatch, shoot)
    ps.drive(arm, hand, start, *route, signal, shooter)
    signal.abort()
    assert log == [('J', 0.), ('start', 1, 0), ('L', 2.), ('L', 4.), ('end', 1, 3),
                   ('J', 100.), ('start', 2, 0), ('L', 102.), ('L', 104.), ('end', 2, 3), ('J', -1.)]
    # 모든 단을 위에서 아래로 찍는다.
    assert names == [(1, 1), (1, 2), (1, 3), (2, 1), (2, 2), (2, 3)]


def test_camera_failure_aborts_and_comes_home(monkeypatch):
    def fail(key, number):
        if number == 2:
            raise ValueError('끊김')
        return 'photo'
    log, signal, arm, hand, start, route, shooter = scan_parts(monkeypatch, fail)
    with pytest.raises(ValueError, match='끊김'):
        ps.drive(arm, hand, start, *route, signal, shooter)
    signal.abort()
    # 첫 단의 끝까지 간 뒤 둘째 단에 가지 않고, 그 단에서 검사해 둔 길로 HOME에 간다.
    assert log == [('J', 0.), ('start', 1, 0), ('L', 2.), ('abort', 1, 0), ('L', 4.), ('L', 50.), ('J', -1.)]


@pytest.mark.parametrize('error', [RuntimeError, ValueError])
def test_robot_failure_stops_at_once(monkeypatch, error):
    log, signal, arm, hand, start, route, shooter = scan_parts(monkeypatch, lambda *_: 'photo')

    def stop(*_):
        log.append('tried')
        raise error('stop')
    arm.line = stop
    with pytest.raises(error):
        ps.drive(arm, hand, start, *route, signal, shooter)
    signal.abort()
    assert log == [('J', 0.), ('start', 1, 0), 'tried', ('abort', 1, 0)]   # 다시 움직이지 않는다.


def test_last_place_is_used_only_near_the_table_spot(tmp_path, monkeypatch):
    monkeypatch.setattr(ps, 'LAST', tmp_path/'last.json')
    assert np.allclose(ps.last_place()[0], ps.BOOK_XY)
    for place, used in (([383., -362.], True), ([383., -362., 40.], True), ([700., -362.], False), ('x', False)):
        ps.LAST.write_text(ps.json.dumps(place))
        assert np.allclose(ps.last_place()[0], place[:2] if used else ps.BOOK_XY)
        assert ps.last_place()[1] == (place[2] if len(place) == 3 else 0)


def test_only_old_scan_folders_are_removed(tmp_path, monkeypatch):
    monkeypatch.setattr(ps, 'KEEP_SCANS', 2)
    for name in ('20261230_150000', '20261230_150001', '20261230_150002', 'mine'):
        (tmp_path/name).mkdir()
    (tmp_path/'20261230_140000.png').touch()
    ps.clean_old(tmp_path)
    assert sorted(p.name for p in tmp_path.iterdir()) == ['20261230_140000.png', '20261230_150001', '20261230_150002', 'mine']


def test_closed_gripper_stops_before_moving(monkeypatch):
    spot = np.zeros(6), np.zeros(6)
    arm = SimpleNamespace(cfg=dict(tcp='t'), ready=lambda _: None, check_pose=lambda _: None, check_joints=lambda _: None)
    monkeypatch.setattr(ps.ev.common.common, 'AUTO', True)
    with pytest.raises(RuntimeError, match='닫힘'):
        ps.drive(arm, SimpleNamespace(read=lambda: (0, 0, 40.)), spot, [('J', spot, '', None)], {}, None)


def test_photos_are_saved_upright_before_the_end_signal(tmp_path, monkeypatch):
    import cv2
    monkeypatch.setattr(ps, 'PHOTOS', tmp_path)
    shooter = ps.Shooter.__new__(ps.Shooter)
    shooter.scan_id, shooter.saver, shooter.saving = '20261230_180000', ps.ThreadPoolExecutor(1), []
    photo = np.zeros((72, 128, 3), np.uint8)
    photo[:10, :10] = 255
    shooter.take = lambda: photo
    path = shooter.shoot(('left', 2, 'b'), 3)
    shooter.finish()
    assert path == str(tmp_path/'left/20261230_180000/left_2b_03.png')
    assert np.array_equal(cv2.imread(path), photo[::-1, ::-1])
    assert shooter.shoot(('right', 1, ''), 1) == str(tmp_path/'right/20261230_180000/right_1_01.png')
    shooter.finish()
    shooter.columns = {('left', 1, ''): dict(view=-1)}      # 카메라를 반대로 돌려 찍은 단은 그대로 저장한다.
    path = shooter.shoot(('left', 1, ''), 1)
    shooter.finish()
    assert np.array_equal(cv2.imread(path), photo)
    shooter.saving = [shooter.saver.submit(ps.save_upright, tmp_path/'none'/'a.png', photo)]
    with pytest.raises(ValueError, match='저장하지 못함'):
        shooter.finish()


def bent(points, peak=45., edge=16.):
    """왼쪽 쪽의 책등 옆이 볼록하게 솟았다가 가파르게 내려가게 만든다. 2026-12-30에 잰 책과 비슷한 모양이다."""
    side = points[..., 0]-ps.BOOK_XY[0]
    height = np.interp(side, [-220, -150, -90, -50, -30, -15, 0, 20, 220], [4, 8, 22, 40, peak, 42, edge, 16, 9])
    points = points.copy()
    points[..., 2] = height
    return points


def test_only_the_column_bent_into_the_spine_is_split():
    points, mask = shot()
    points = bent(points)
    book = ps.measure_book(points, mask)
    ps.add_columns(book, ps.COLUMNS, points, mask)
    assert list(book['columns']) == [('left', 1, ''), ('left', 2, 'a'), ('left', 2, 'b'), ('right', 1, ''), ('right', 2, '')]
    a, b = book['columns']['left', 2, 'a'], book['columns']['left', 2, 'b']
    assert a['side'] < b['side'] and a['tilt'][0] > 10 and -ps.LEAN_MAX <= b['tilt'][0] < -10
    # 카메라는 줄마다 그 법선 방향에 있다. b줄은 책등의 오른쪽에서 꺾인 면을 본다.
    eye = ps.ev.matrix(ps.sweep(book, ('left', 2, 'b'), LENS, 720, CAMERA, 210.)[0])@CAMERA
    assert eye[0, 3] > b['center'][0]+30
    assert ps.hand_gap(ps.sweep(book, ('left', 2, 'b'), LENS, 720, CAMERA, 210.), 96., ps.obstacles(points)) > ps.CLEAR_MM


def test_split_columns_take_half_the_photos():
    shooter = ps.Shooter.__new__(ps.Shooter)
    shooter.shots = 15
    assert [shooter.count(('left', 2, part)) for part in ('', 'a', 'b')] == [15, 8, 8]


def test_floor_beyond_the_table_is_not_the_book():
    points, mask = shot()
    points, wrong = points.copy(), mask.copy()
    points[:12], wrong[:12] = [400., -900., -950.], True  # 책상 끝 너머 바닥까지 책으로 본 영역
    with pytest.raises(ps.WrongSize):
        ps.measure_book(points, wrong)
    book = ps.measure_book(points, ps.drop_floor(points, wrong))
    assert np.allclose(book['size'], ps.SPREAD_MM, atol=6)


@pytest.mark.parametrize('off', [(-180., 0.), (180., 0.), (0., 120.), (-180., -110.)])
def test_middle_of_a_cut_book_is_guessed_from_its_visible_edges(off):
    xy = np.add(ps.BOOK_XY, off)
    points, mask = shot(xy=xy)
    assert ps.touches(mask)
    middle, turn = ps.guess_place(points, mask)
    assert np.linalg.norm(middle-xy) < 20 and abs(turn) < 2


@pytest.mark.parametrize('yaw', [-75., -45., -20., 12., 30., 45., 60., 90.])
def test_turned_book_is_guessed_then_measured_with_the_camera_turned(yaw):
    points, mask = shot(yaw=yaw)
    assert ps.touches(mask)
    middle, turn = ps.guess_place(points, mask)
    assert np.linalg.norm(middle-ps.BOOK_XY) < 20 and abs((turn-yaw+90) % 180-90) < 3
    points, mask = shot(yaw=yaw, at=middle, turn=turn)      # 카메라를 책만큼 돌려 다시 본다.
    assert not ps.touches(mask)
    book = ps.measure_book(points, mask)
    assert abs((book['yaw']-yaw+90) % 180-90) < 1 and np.linalg.norm(book['xy']-ps.BOOK_XY) < 5


def test_flipped_book_swaps_its_pages():
    points, mask = shot(height=(32., 10.))
    book, turned = ps.measure_book(points, mask), ps.measure_book(points, mask, True)
    assert abs(turned['yaw']-180) < 1 and np.allclose(turned['across'], -book['across'], atol=.02)
    assert np.allclose(turned['pages']['left']['center'], book['pages']['right']['center'], atol=2)


def uneven_page():
    """줄의 시작은 가지런하고 끝은 들쭉날쭉한, 실제 글과 같은 편 사진."""
    flat, rng = np.full((300*ps.FLAT, 420*ps.FLAT, 3), 200, np.uint8), np.random.default_rng(1)
    for pair in ps.COLUMNS.values():
        for middle, wide in pair:
            a = int((middle-wide/2+210)*ps.FLAT)
            for row in range(90, 810, 30):
                flat[row:row+8, a:a+int(rng.uniform(.3, 1)*wide*ps.FLAT):4] = 60
    return flat


def test_letters_tell_which_way_is_up():
    flat = uneven_page()
    for picture, wrong in ((flat, False), (flat[::-1, ::-1], True)):
        found, sure = ps.upside_down(picture)
        assert found is wrong and sure > ps.SURE
    assert ps.upside_down(np.full_like(flat, 200))[1] < ps.SURE     # 빈 종이로는 정하지 않는다.


@pytest.mark.parametrize('wrong', [False, True])
def test_upright_pages_and_camera_side_follow_the_letters(monkeypatch, wrong):
    points, mask = shot()
    flat = uneven_page()
    monkeypatch.setattr(ps, 'flatten', lambda color, p, m, book, *_: flat if (book['across'][0] < 0) == wrong else flat[::-1, ::-1])
    eye = ps.ev.matrix(ps.camera_pose([*ps.BOOK_XY, 20], [1, 0, 0], [0, 0, 1], 480, CAMERA))@CAMERA
    book, picture = ps.set_upright(ps.measure_book(points, mask), dict(color=None, points=points, mask=mask, lens=LENS, eye=eye))
    assert picture is flat and book['view'] == (-1 if wrong else 1) and (book['across'][0] < 0) == wrong
    ps.add_columns(book, ps.COLUMNS, points, mask)
    first = ps.ev.matrix(ps.sweep(book, ('left', 1, ''), LENS, 720, CAMERA, 210.)[0])@CAMERA
    assert np.allclose(first[:3, 0], [-1, 0, 0], atol=.02)    # 거꾸로 놓인 책도 팔이 닿는 쪽에서 본다.


def test_wrist_goes_past_half_a_turn_instead_of_around(monkeypatch):
    import assistant_robot.pen_real as real
    monkeypatch.setattr(real, 'reach', lambda arm, home, pose: np.array([0, 0, 90, 0, 90, pose[0]], float))
    arm = SimpleNamespace(call=lambda name, kind, pos, ref: SimpleNamespace(conv_posx=[pos[5]]+[0]*5))
    assert ps.solve(arm, None, [-170.]+[0]*5)[1][5] == -170
    assert ps.solve(arm, None, [-170.]+[0]*5, np.full(6, 175.))[1][5] == 190
    assert ps.solve(arm, None, [-100.]+[0]*5, np.full(6, 175.))[1][5] == -100      # WRIST_MAX를 넘기지 않는다.


def test_answer_that_falls_short_is_not_reachable(monkeypatch):
    """2026-12-31 15:27: 닿지 않는 X 507을 물으니 로봇이 20 mm 못 미친 관절을 답해, 거기까지 가서 멈췄다."""
    import assistant_robot.pen_real as real
    monkeypatch.setattr(real, 'reach', lambda arm, home, pose: np.array([min(pose[0], 487.), 0, 90, 0, 90, 0], float))
    monkeypatch.setattr(ps, 'camera_pose', lambda spot, *_: np.r_[np.asarray(spot, float), 0, 0, 0])
    monkeypatch.setattr(ps, 'path_between', lambda *_: [[0, 0, 999.]])
    arm = SimpleNamespace(call=lambda name, kind, pos, ref: SimpleNamespace(conv_posx=[pos[0], -417., ps.LOOK_Z, 0, 0, 0]))
    with pytest.raises(ValueError, match='닿지 않는'):
        ps.solve(arm, None, [507., -417., ps.LOOK_Z, 0, 0, 0])
    home = dict(home_tcp_base_mm_deg=[0]*6, home_joints_deg=[0]*6)
    target = ps.look_target(arm, home, (np.zeros(6), np.zeros(6)), (507., -417.), CAMERA)
    assert target[0][:2].tolist() == [487., -417.]           # 갈 수 있는 자리까지 당겨서 본다.


def test_camera_is_flipped_for_a_column_beside_the_cup(monkeypatch):
    book, _ = with_columns()
    book['view'] = 1
    spot = np.zeros(6), np.zeros(6)
    monkeypatch.setattr(ps, 'solve', lambda *_: spot)
    monkeypatch.setattr(ps, 'way_home', lambda *_: [('J', spot, '', None)])

    def legs(arm, home, here, ends, key, *_):
        if key == ('left', 1, '') and book['columns'][key]['view'] == 1:
            raise ValueError('연필꽂이와 가까워짐')
        return [('L', spot, '', key)], 30.
    monkeypatch.setattr(ps, 'column_legs', legs)
    ps.make_route(None, None, spot, book, ('left',), LENS, 720, CAMERA, 0., 96., None)
    assert [book['columns']['left', n, '']['view'] for n in (1, 2)] == [-1, 1]


def finding(monkeypatch, tmp_path, answers):
    """look이 answers를 차례로 내놓게 하고, 본 자리와 HOME으로 갔는지를 모은다."""
    spots, homes = [], []

    def look(arm, home, eye, finder, camera, start, middle, turn, seen):
        spots.append((*np.round(middle), turn))
        seen['here'] = f'자리 {len(spots)}'
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return (*answer, 90.)
    monkeypatch.setattr(ps, 'look', look)
    monkeypatch.setattr(ps, 'ask', lambda _: None)
    monkeypatch.setattr(ps.ev, 'go_home', lambda *a: homes.append(a[2]))
    monkeypatch.setattr(ps, 'PHOTOS', tmp_path)
    monkeypatch.setattr(ps, 'LAST', tmp_path/'last.json')
    home = dict(home_tcp_base_mm_deg=[0]*6, home_joints_deg=[0]*6)
    return spots, homes, lambda: ps.find_book(None, home, None, None, None)


def test_missing_book_is_looked_for_elsewhere_then_centred(monkeypatch, tmp_path):
    book = dict(xy=np.array([200., -430.]))
    spots, homes, find = finding(monkeypatch, tmp_path, [ps.NotSeen('없음'), (None, np.array([200., -430.])), (book, book['xy'])])
    assert find()[0] is book and not homes
    assert spots == [(*ps.BOOK_XY, 0.), (*ps.MORE_SPOTS[0], 0.), (200., -430., 90.)]
    assert np.allclose(ps.last_place()[0], book['xy']) and abs(ps.last_place()[1]) == 90  # 다음에는 여기부터 본다.


@pytest.mark.parametrize('answers', [[ps.NotSeen('없음')]*2, [(None, np.array([200., -430.]))]*ps.LOOKS, [ps.WrongSize('다름')]])
def test_book_that_cannot_be_measured_ends_at_home(monkeypatch, tmp_path, answers):
    count = len(answers)
    spots, homes, find = finding(monkeypatch, tmp_path, list(answers))
    with pytest.raises(ValueError):
        find()
    assert len(spots) == count and homes == [f'자리 {count}']


def test_each_page_gets_sixty_photos():
    shooter = ps.Shooter.__new__(ps.Shooter)
    shooter.shots = None
    assert [shooter.count(k) for k in (('left', 1, ''), ('left', 2, 'a'), ('left', 2, 'b'), ('right', 1, ''))] == [30, 15, 15, 30]


@pytest.mark.parametrize('box, wanted', [((300, 400, 500, 700), 'NotSeen'), ((0, 300, 0, 500), 'cut')])
def test_small_patch_is_the_book_only_at_the_edge(monkeypatch, box, wanted):
    points = np.dstack([*np.meshgrid(np.linspace(100, 700, 1280), np.linspace(-600, -250, 720)), np.zeros((720, 1280))])
    mask = np.zeros((720, 1280), bool)
    mask[box[0]:box[1], box[2]:box[3]] = True
    import assistant_grasp.locate as locate
    monkeypatch.setattr(locate, 'cloud', lambda *_: points)
    monkeypatch.setattr(locate, 'steady', lambda depths: depths)
    monkeypatch.setattr(ps, 'solve', lambda *_: (np.zeros(6), np.zeros(6)))
    monkeypatch.setattr(ps, 'path_between', lambda *_: [[0, 0, 999.]])
    monkeypatch.setattr(ps.ev, 'keep', lambda *_, **__: None)
    arm = SimpleNamespace(cfg=dict(tcp='t'), ready=lambda _: None, check_joints=lambda _: None, joint=lambda *_: None)
    eye = SimpleNamespace(shoot=lambda _: (np.zeros((720, 1280, 3), np.uint8), [], LENS, np.zeros(6)))
    home = dict(home_tcp_base_mm_deg=[0]*6, home_joints_deg=[0]*6)

    def go():
        return ps.look(arm, home, eye, lambda _: [SimpleNamespace(name='math_book', mask=mask)], CAMERA, (np.zeros(6), np.zeros(6)), (400., -385.), 0., {})
    if wanted == 'cut':
        assert go()[0] is None
    else:
        with pytest.raises(ps.NotSeen):
            go()


def looking(monkeypatch, limit):
    """X가 limit보다 먼 곳은 갈 수 없는 팔을 흉내 낸다."""
    def solve(arm, home, pose, near=None):
        if pose[0] > limit:
            raise ValueError('팔이 닿지 않는 위치')
        return np.asarray(pose, float), np.zeros(6)
    monkeypatch.setattr(ps, 'camera_pose', lambda spot, *_: np.r_[np.asarray(spot, float), 0, 0, 0])
    monkeypatch.setattr(ps, 'solve', solve)
    monkeypatch.setattr(ps, 'path_between', lambda *_: [[0, 0, 999.]])
    home = dict(home_tcp_base_mm_deg=[0]*6, home_joints_deg=[0]*6)
    return lambda middle: ps.look_target(None, home, (np.zeros(6), np.zeros(6)), middle, CAMERA)[0][:2].tolist()


def test_far_book_is_seen_from_the_nearest_reachable_spot(monkeypatch):
    go = looking(monkeypatch, 440)
    assert go((400., -400.)) == [400, -400]          # 갈 수 있으면 그대로 가운데를 본다.
    assert go((472., -470.)) == [432, -470]          # 2026-12-30 17:35에 멈춘 자리


def test_book_that_cannot_be_viewed_tells_which_way_to_move_it(monkeypatch):
    with pytest.raises(ValueError, match='왼쪽으로 8 cm, 위.* 9 cm|왼쪽으로 8 cm, 위.* 8 cm'):
        looking(monkeypatch, 300)((472., -470.))


def test_same_view_is_not_repeated_for_a_cut_book(monkeypatch):
    looking(monkeypatch, 440)
    home = dict(home_tcp_base_mm_deg=[0]*6, home_joints_deg=[0]*6)
    here = np.r_[432., -470., ps.LOOK_Z, 0, 0, 0], np.zeros(6)
    with pytest.raises(ValueError, match='다 담을 수 없음'):
        ps.look(None, home, None, None, CAMERA, here, (472., -470.), 0., dict(mask=1))
