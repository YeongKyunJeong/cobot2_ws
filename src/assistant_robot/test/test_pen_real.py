from unittest.mock import Mock
import pytest
from assistant_robot.pen_path import generate
from assistant_robot.pen_real import RG2, execute

HOME = dict(home_joints_deg=[0, 0, 90, 0, 90, 0], tcp_name='test', home_tcp_base_mm_deg=[300, 200, 250, 0, 180, 0])
CFG = dict(contact=[530, 20, 100, 0, 180, 0], tcp='test', minimum=[100, -300, 0], maximum=[750, 400, 350],
           pick=[350, 300, 150, 0, 180, 0], above=[350, 300, 200, 0, 180, 0],
           via=[350, 150, 220, 0, 180, 0], open_mm=30, close_mm=10, held_mm=15,
           force_n=8, p0=[350, 150, 100, 0, 180, 0], p1=[670, 150, 100, 0, 180, 0],
           p2=[350, -120, 100, 0, 180, 0], p3=[670, -120, 100, 0, 180, 0])


def test_cycle():
    steps = generate(CFG, HOME, ['x=5'])
    assert all(p[2] == 100 for label, p in steps if label == 'stroke')
    assert [k for k, p in steps if p is None] == ['open', 'grip', 'release']
    assert steps[-1][0] == 'home'


@pytest.mark.parametrize('changes', [dict(pick=None), dict(force_n=41), dict(open_mm=14),
                                     dict(p1=[670, 150, 50, 0, 180, 0]),
                                     dict(maximum=[500, 400, 350]), dict(tcp='wrong')])
def test_block(changes):
    with pytest.raises(ValueError):
        generate({**CFG, **changes}, HOME, ['1'])


def test_failed_grip_no_lift():
    arm, hand = Mock(), Mock()
    hand.command.side_effect = [None, RuntimeError('no grip')]
    with pytest.raises(RuntimeError):
        execute(arm, hand, CFG, HOME, generate(CFG, HOME, ['1']), joints=[0]*6)
    assert arm.line.call_count == 1
    arm.joint.assert_called_once()


def test_status_bits():
    g = RG2.__new__(RG2)
    g.client = Mock()
    result = g.client.read_holding_registers.return_value
    result.isError.return_value = False
    result.registers = [0]*10 + [2] + [123]*6 + [150]
    assert g.read() == (0, 1, 15.)
    result.registers[10] = 4
    with pytest.raises(ValueError):
        g.read()


@pytest.mark.parametrize('lines', [['123'], ['0123456789'], ['8'], ['x^2 +3x = 42'],
                                    ['2x + 5 = 15', '2x = 10', 'x = 5'], ['-1'],
                                    ['one-shot', 'cycle', 'script']])
def test_shorter_route_preserves_edges(lines):
    from collections import Counter
    from assistant_robot.pen_route import optimize, travel
    from assistant_robot.writing_planner import plan

    def edges(paths):
        return Counter(tuple(sorted(pair)) for s in paths for pair in zip(s, s[1:]))

    raw, route = plan(lines), optimize(lines)
    assert edges(raw) == edges(route)
    assert raw[0][0] == route[0][0]
    for lift in (5, 10):
        assert travel(route, lift) <= travel(raw, lift) + 1e-6
    if lines == ['123']:
        assert len(route) == 4
        assert travel(route, 10) < 0.6 * travel(raw, 10)


def test_segment_entering_p2_is_blocked():
    import numpy as np
    from assistant_robot.pen_board import Board
    board = Board(np.array([CFG[f'p{i}'] for i in range(4)]), CFG)
    with pytest.raises(ValueError, match='P2'):
        board.guard(board.p2-[100, 0, 0], board.p2+[100, 0, 0])


def test_supplied_board_and_cycle(monkeypatch):
    import numpy as np
    from assistant_robot.pen_board import Board
    corners = [[443.51, 309.44, 176.36, 5.57, 179.2, 5.01],
               [688.58, 240.77, 174.45, 14.35, 170.7, 29.36],
               [358.51, -50.1, 173.02, 4.49, 175.79, 48.47],
               [698.88, -28.93, 172.9, 140.74, -172.34, 176.34]]
    cfg = dict(CFG, above=None, via=None, pick=[442.21,301.42,169.53,31.73,-179.49,31.88],
               **{f'p{i}': p for i, p in enumerate(corners)})
    board = Board(np.array(corners), cfg)
    assert board.error == pytest.approx(.413, abs=.001)
    text = ['3x-2=2x+7', '3x-2x=7+2', 'x=9']
    with pytest.raises(ValueError, match='contact'):
        generate(dict(cfg, contact=None), HOME, text)
    steps = generate(cfg, HOME, text)
    for label, pose in steps:
        if label == 'stroke':
            assert np.all(board.A @ pose[:2] <= board.b + 1e-6)
            assert abs((pose[:3]-cfg['contact'][:3]) @ board.normal) < 1e-6
    events = []
    arm, hand = Mock(), Mock()
    monkeypatch.setattr('assistant_robot.pen_real.time.sleep', lambda s: events.append(('wait', s)))
    arm.line.side_effect = lambda p, slow: events.append(tuple(p))
    hand.command.side_effect = lambda held: events.append(('grip', held))
    arm.joint.side_effect = lambda q, p: events.append(tuple(p))
    execute(arm, hand, cfg, HOME, steps, joints=[0]*6)
    assert events[2:5] == [tuple(cfg['pick']), ('wait', .5), ('grip', True)]
    assert events[-5] == tuple(cfg['pick'])
    assert events[-4] == ('wait', .5)
    assert events[-3] == ('grip', False)
    assert events[-1] == tuple(HOME['home_tcp_base_mm_deg'])


def test_joint_approach_and_vertical_lift():
    steps = generate(dict(CFG, above=None), HOME, ['123'])
    assert steps[1][1][2] == CFG['pick'][2]+50
    assert steps[1][1][:2].tolist() == CFG['pick'][:2]
    assert steps[4][1][2] == CFG['pick'][2]+50
    assert steps[-2][1][2] == CFG['pick'][2]+50


def test_contact_rejects_home_and_empty_gripper(monkeypatch):
    import numpy as np
    from assistant_robot.pen_real import contact_width
    monkeypatch.setattr('assistant_robot.pen_real.time.sleep', lambda _: None)
    hand = Mock()
    with pytest.raises(ValueError, match='outside'):
        contact_width(CFG, np.array(HOME['home_tcp_base_mm_deg']), hand)
    hand.read.return_value = (0, 0, 30.)
    with pytest.raises(ValueError, match='held pen'):
        contact_width(CFG, np.array(CFG['contact']), hand)
    hand.read.return_value = (0, 1, 15.)
    assert contact_width(CFG, np.array(CFG['contact']), hand) == 15.


@pytest.mark.parametrize('held,values', [(False, [200, 960, 16]), (True, [400, 150, 16])])
def test_separate_forces(held, values, monkeypatch):
    monkeypatch.setattr('assistant_robot.pen_real.time.sleep', lambda _: None)
    g = RG2.__new__(RG2)
    g.cfg = dict(open_mm=96., close_mm=15., force_n=40., open_force_n=20., held_mm=18.)
    g.node = Mock()
    g.node.count_services.return_value = 0
    g.client = Mock()
    g.client.write_registers.return_value.isError.return_value = False
    g.read = Mock(return_value=(0, int(held), 18. if held else 96.))
    g.command(held)
    g.client.write_registers.assert_called_once_with(address=0, values=values, slave=65)


def test_stage_calls_without_board_calibration(monkeypatch):
    from assistant_robot.pen_real import stage_steps
    cfg = dict(CFG, contact=None, held_mm=None, minimum=None, maximum=None)
    arm, hand = Mock(), Mock()
    monkeypatch.setattr('assistant_robot.pen_real.time.sleep', lambda _: None)
    for stage in ('pick_pen', 'lift_pen', 'return_pen'):
        execute(arm, hand, cfg, HOME, stage_steps(stage, cfg, HOME),
                stage=stage, joints=[0]*6)
    assert [c.args[0] for c in hand.command.call_args_list] == [False, True, False]
    assert arm.joint.call_count == 2
    assert [c.args[0][2] for c in arm.line.call_args_list] == [150, 200, 150, 200]


def test_no_release_from_wrong_pose():
    from assistant_robot.pen_real import stage_steps
    arm, hand = Mock(), Mock()
    arm.check_pose.side_effect = ValueError('wrong pose')
    with pytest.raises(ValueError):
        execute(arm, hand, CFG, HOME, stage_steps('return_pen', CFG, HOME),
                stage='return_pen', joints=[0]*6)
    hand.command.assert_not_called()
    arm.line.assert_not_called()


def test_check_pick_rejects_low_sweep():
    from assistant_robot.pen_real import pickup_joints
    arm = Mock()
    arm.call.return_value.conv_posj = HOME['home_joints_deg']
    arm.call.return_value.conv_posx = CFG['pick']
    with pytest.raises(ValueError, match='low MoveJ'):
        pickup_joints(arm, dict(CFG, p2_path_radius_mm=60), dict(HOME, solution_space=2))


def test_empty_recovery():
    from assistant_robot.pen_real import recover
    arm, hand = Mock(), Mock()
    arm.pose.return_value = CFG['pick']
    recover('release_at_pick', arm, hand, CFG, HOME, [0]*6)
    hand.command.assert_called_once_with(False)
    arm.line.assert_not_called()
    hand.verify.side_effect = ValueError('not open')
    with pytest.raises(ValueError):
        recover('retract_empty', arm, hand, CFG, HOME, [0]*6)
    arm.line.assert_not_called()
    hand.verify.side_effect = None
    recover('retract_empty', arm, hand, CFG, HOME, [0]*6)
    assert arm.line.call_args.args[0][2] == 200
    arm.joint.assert_not_called()
    recover('home_empty', arm, hand, CFG, HOME, [0]*6)
    arm.joint.assert_called_once()
    arm.check_home.assert_called_once_with(HOME)


@pytest.mark.parametrize('bit', [0, 1])
def test_pick_only_and_lift_interlock(bit, monkeypatch):
    monkeypatch.setattr('assistant_robot.pen_real.time.sleep', lambda _: None)
    g = RG2.__new__(RG2)
    g.cfg = dict(open_mm=96., close_mm=15., force_n=40., held_mm=None)
    g.node = Mock()
    g.node.count_services.return_value = 0
    g.client = Mock()
    g.client.write_registers.return_value.isError.return_value = False
    g.read = Mock(return_value=(0, bit, 14.9))
    g.command(True, close_only=True)
    if bit:
        g.verify(True)
    else:
        with pytest.raises(ValueError, match='grip signal'):
            g.verify(True)
    for status in [(1, bit, 15.), (0, bit, 96.)]:
        g.read.return_value = status
        with pytest.raises(RuntimeError, match='closing motion'):
            g.command(True, close_only=True)


def test_held_board_only():
    from assistant_robot.pen_real import board_only
    steps = board_only(generate(CFG, HOME, ['123']))
    assert steps[0][0] == 'transfer'
    assert steps[-1][1].tolist() == CFG['above']
    assert any(name == 'stroke' for name, _ in steps)
    arm, hand = Mock(), Mock()
    execute(arm, hand, CFG, HOME, steps, stage='board', joints=[0]*6)
    arm.check_home.assert_not_called()
    arm.joint.assert_not_called()
    hand.command.assert_not_called()
    assert arm.line.call_count == len(steps)


def test_five_stages_match_cycle(monkeypatch):
    from assistant_robot.pen_real import board_only, stage_steps
    import numpy as np
    monkeypatch.setattr('assistant_robot.pen_real.time.sleep', lambda _: None)
    full = generate(CFG, HOME, ['123'])
    combined = []
    for stage in ('go_pen', 'grip_pen', 'board', 'place_pen'):
        if stage == 'board':
            route = stage_steps('lift_pen', CFG, HOME) + board_only(full)
        else:
            route = stage_steps(stage, CFG, HOME)
        arm, hand = Mock(), Mock()
        execute(arm, hand, CFG, HOME, route, stage=stage, joints=[0]*6)
        combined.extend(route)
        if stage == 'board':
            hand.command.assert_not_called()
            assert np.allclose(arm.check_pose.call_args_list[0].args[0], CFG['pick'])
    combined.append(('home', np.array(HOME['home_tcp_base_mm_deg'])))
    assert len(combined) == len(full)
    for (label, pos), (expected, target) in zip(combined, full):
        assert label == expected and np.array_equal(pos, target)


def test_optional_pen_width_for_board():
    cfg = dict(CFG, close_mm=15., held_mm=None)
    assert generate(cfg, HOME, ['123'])
    del cfg['held_mm']
    assert generate(cfg, HOME, ['123'])
    for field in ('contact', 'minimum', 'maximum'):
        with pytest.raises(ValueError, match=field):
            generate({**cfg, field: None}, HOME, ['1'])


@pytest.mark.parametrize('tilt,ok', [(10, True), (12.9, True), (0, False), (14, False)])
def test_writing_angle(tilt, ok):
    from assistant_robot.pen_path import writing_angle
    cfg = dict(CFG, via=None, writing_angle_deg=80, writing_angle_tolerance_deg=3,
               contact=[530, 20, 100, 0, 180-tilt, 0])
    assert writing_angle(cfg, cfg['contact'], [0, 0, 1]) == pytest.approx(90-tilt)
    if ok:
        assert generate(cfg, HOME, ['1'])
    else:
        with pytest.raises(ValueError, match='필기 각도'):
            generate(cfg, HOME, ['1'])


@pytest.mark.parametrize('stage', ['pick_pen', 'grip_pen'])
def test_grip_without_signal_fails(stage, monkeypatch):
    from assistant_robot.pen_real import stage_steps
    monkeypatch.setattr('assistant_robot.pen_real.time.sleep', lambda _: None)
    arm, hand = Mock(), Mock()

    def verify(held, initial=False):
        if held:
            raise ValueError('grip signal')
    hand.verify.side_effect = verify
    with pytest.raises(ValueError, match='grip signal'):
        execute(arm, hand, CFG, HOME, stage_steps(stage, CFG, HOME), stage=stage, joints=[0]*6)
    assert False not in [c.args[0] for c in hand.command.call_args_list[-1:]]


def test_configured_speeds_and_slow_touch():
    from assistant_robot.pen_real import Arm
    import numpy as np
    cfg = dict(CFG, joint_speed_deg_s=50, joint_acc_deg_s2=50, line_speed_mm_s=50,
               line_acc_mm_s2=100, touch_speed_mm_s=5)
    arm = Arm(Mock(), cfg)
    arm.motion, arm.check_pose, arm.check_joints = Mock(), Mock(), Mock()
    arm.line(np.zeros(6), False)
    assert arm.motion.call_args.kwargs['vel'] == [50., 30.]
    arm.line(np.zeros(6), True)
    assert arm.motion.call_args.kwargs['vel'] == [5., 5.]
    arm.joint(np.zeros(6), np.zeros(6))
    assert arm.motion.call_args.kwargs['vel'] == 50.


def test_only_board_descent_is_slow():
    from assistant_robot.pen_real import board_only
    steps = board_only(generate(CFG, HOME, ['123']))
    arm = Mock()
    execute(arm, Mock(), CFG, HOME, steps, stage='board', joints=[0]*6)
    for i, c in enumerate(arm.line.call_args_list):
        assert c.args[1] == (steps[i][0] == 'stroke' and steps[i-1][0] == 'clear')


def test_release_at_pick_while_holding(monkeypatch):
    from assistant_robot.pen_real import recover
    monkeypatch.setattr('assistant_robot.pen_real.time.sleep', lambda _: None)
    g = RG2.__new__(RG2)
    g.cfg, g.node, g.client = dict(CFG), Mock(), Mock()
    g.node.count_services.return_value = 0
    g.client.write_registers.return_value.isError.return_value = False
    state = [(0, 1, 15.1)]
    g.read = lambda: state[0]

    def write(**_):
        state[0] = (0, 0, float(CFG['open_mm']))
        return Mock(isError=lambda: False)
    g.client.write_registers.side_effect = write
    arm = Mock()
    arm.pose.return_value = CFG['pick']
    recover('release_at_pick', arm, g, CFG, HOME, [0]*6)
    g.client.write_registers.assert_called_once()
    arm.check_pose.assert_called_once()
    arm.line.assert_not_called()
    state[0] = (1, 1, 15.1)
    with pytest.raises(ValueError, match='busy'):
        recover('release_at_pick', arm, g, CFG, HOME, [0]*6)
    g.client.write_registers.assert_called_once()


def test_board_ready_and_back(monkeypatch):
    import numpy as np
    from assistant_robot.pen_path import pickup_top, writing_angle
    from assistant_robot.pen_real import board_move, board_route
    cfg = dict(CFG, writing_angle_deg=80, writing_angle_tolerance_deg=3)
    home = dict(HOME, solution_space=2)
    arm, hand = Mock(), Mock()
    arm.call.return_value.conv_posj = [30, 20, 60, 0, 90, 0]
    top = pickup_top(cfg)
    board_move('board_ready', arm, hand, cfg, home, [0]*6, top)
    ready = arm.line.call_args.args[0]
    board, _ = board_route('board_ready', cfg, top)
    assert ready[2] == pytest.approx(150)
    assert writing_angle(cfg, ready, board.normal) == pytest.approx(80)
    arm.line.reset_mock()
    touch = np.r_[ready[:2], 100, ready[3:]]
    board_move('board_back', arm, hand, cfg, home, [0]*6, touch)
    first, last = [c.args[0] for c in arm.line.call_args_list]
    assert np.allclose(first-touch, [0, 0, 50, 0, 0, 0]) and np.allclose(last, top)
    hand.command.assert_not_called()
    arm.line.reset_mock()
    with pytest.raises(ValueError, match='not over'):
        board_move('board_back', arm, hand, cfg, home, [0]*6, top)
    hand.verify.side_effect = ValueError('no pen')
    with pytest.raises(ValueError, match='no pen'):
        board_move('board_ready', arm, hand, cfg, home, [0]*6, top)
    arm.line.assert_not_called()


def test_contact_rejects_hover(monkeypatch):
    import numpy as np
    from assistant_robot.pen_real import contact_width
    monkeypatch.setattr('assistant_robot.pen_real.time.sleep', lambda _: None)
    hand = Mock()
    hand.read.return_value = (0, 1, 15.)
    with pytest.raises(ValueError, match='떨어짐'):
        contact_width(CFG, np.array([530, 20, 150, 0, 180, 0.]), hand)
    assert contact_width(CFG, np.array([530, 20, 104, 0, 180, 0.]), hand) == 15.


@pytest.mark.parametrize('surface,drift,ok', [(3, 0, True), (-4, 0, True), (12.3, 0, True),
                                               (-30, 0, False), (-30, 5, False)])
def test_probe_contact_with_spring_board(surface, drift, ok, monkeypatch):
    """강성 3 N/mm인 가상 보드. drift는 접촉 없이 생긴 일정한 힘 오차다."""
    import numpy as np
    from types import SimpleNamespace as N
    from assistant_robot.pen_real import probe_contact
    monkeypatch.setattr('assistant_robot.pen_real.time.sleep', lambda _: None)
    cfg = dict(CFG, writing_angle_deg=80, writing_angle_tolerance_deg=3, probe_force_n=4,
               probe_step_mm=.5, probe_stiffness=[3000]*3+[200]*3)
    start = np.array([530, 20, 150, 0, 170, 0.])
    z, calls = [150.], []

    def call(name, kind, **kw):
        calls.append(name)
        if name.endswith('ikin'):
            return N(conv_posj=[0, 20, 60, 0, 90, 0])
        depth = max(0., 100+surface-z[0])
        return N(tool_force=[0, 0, 3*depth+1+(drift if z[0] < 140 else 0), 0, 0, 0])
    arm, hand = Mock(), Mock()
    arm.call.side_effect = call
    arm.motion.side_effect = lambda *a, pos, **k: (calls.append('move'), z.__setitem__(0, pos[2]))
    arm.pose.side_effect = lambda: np.r_[start[:2], max(z[0], 100+surface), start[3:]]
    if ok:
        found = probe_contact(arm, hand, cfg, dict(HOME, solution_space=2), start)
        assert found[2] == pytest.approx(100+surface) and np.allclose(found[3:], start[3:])
        lowest = min(c.kwargs['pos'][2] for c in arm.motion.call_args_list)
        assert 100+surface-lowest <= 2.5
    else:
        with pytest.raises(ValueError, match='접촉'):
            probe_contact(arm, hand, cfg, dict(HOME, solution_space=2), start)
        assert min(c.kwargs['pos'][2] for c in arm.motion.call_args_list) >= 92
    assert z[0] == 150 and calls[-2:] == ['move', 'force/release_compliance_ctrl']


def test_probe_accepts_force_that_stops_rising_but_rejects_slip(monkeypatch):
    """실물 로그처럼 힘이 더 커지지 않는 접촉은 받고, 두 높이가 다르면 거부한다."""
    import numpy as np
    from types import SimpleNamespace as N
    from assistant_robot.pen_real import probe_contact
    monkeypatch.setattr('assistant_robot.pen_real.time.sleep', lambda _: None)
    cfg = dict(CFG, writing_angle_deg=80, writing_angle_tolerance_deg=3, probe_force_n=4,
               probe_step_mm=.5, probe_stiffness=[3000]*3+[200]*3)
    start = np.array([530, 20, 150, 0, 170, 0.])
    for slip in (0, 3):
        z, surface = [150.], [100.]

        def move(*a, pos, **k):
            if pos[2] > z[0] and z[0] < 110:
                surface[0] = 100.-slip
            z[0] = pos[2]

        def call(name, kind, **kw):
            if name.endswith('ikin'):
                return N(conv_posj=[0, 20, 60, 0, 90, 0])
            return N(tool_force=[0, 0, 6.3 if z[0] < surface[0]-1 else 0, 0, 0, 0])
        arm = Mock()
        arm.call.side_effect, arm.motion.side_effect = call, move
        arm.pose.side_effect = lambda: np.r_[start[:2], max(z[0], surface[0]), start[3:]]
        if slip:
            with pytest.raises(ValueError, match='높이가 다름'):
                probe_contact(arm, Mock(), cfg, dict(HOME, solution_space=2), start)
        else:
            assert probe_contact(arm, Mock(), cfg, dict(HOME, solution_space=2), start)[2] == pytest.approx(100)
        assert z[0] == 150


def test_lift_clear_only_above_holder():
    import numpy as np
    from assistant_robot.pen_path import pickup_top
    from assistant_robot.pen_real import lift_clear
    arm, hand = Mock(), Mock()
    middle = np.array(CFG['pick'], dtype=float)
    middle[2] += 25
    lift_clear(arm, hand, CFG, [0]*6, middle)
    assert np.allclose(arm.line.call_args.args[0], pickup_top(CFG))
    hand.command.assert_not_called()
    arm.line.reset_mock()
    for shift in ([10, 0, 0, 0, 0, 0], [0, 0, 60, 0, 0, 0], [0, 0, 0, 0, 5, 0]):
        with pytest.raises(ValueError, match='거치대'):
            lift_clear(arm, hand, CFG, [0]*6, middle+shift)
    arm.line.assert_not_called()


def test_hop_travel_and_touch_speed():
    """펜을 든 이동과 내리기만 빨라지고, 새 설정이 없으면 전과 같다."""
    from assistant_robot.pen_real import Arm
    import numpy as np
    cfg = dict(CFG, line_speed_mm_s=50, line_acc_mm_s2=100, write_speed_mm_s=80, write_acc_mm_s2=200, touch_speed_mm_s=12)
    fast = dict(cfg, touch_acc_mm_s2=80, hop_speed_mm_s=150, hop_acc_mm_s2=500, travel_speed_mm_s=100, travel_acc_mm_s2=200)

    def sent(values, zone, slow=False):
        arm = Arm(Mock(), values)
        arm.motion, arm.check_pose, arm.zone = Mock(), Mock(), zone
        arm.line(np.zeros(6), slow)
        return [arm.motion.call_args.kwargs[k][0] for k in ('vel', 'acc')]
    assert [sent(fast, z) for z in ('hop', 'travel', 'write', 'line')] == [[150, 500], [100, 200], [80, 200], [50, 100]]
    assert [sent(cfg, z) for z in ('hop', 'travel')] == [[80, 200], [50, 100]]
    assert sent(fast, 'write', True) == [12, 80] and sent(cfg, 'write', True) == [12, 20]


def test_waits_until_the_arm_settles(monkeypatch):
    """빨리 도착해 잠깐 어긋나 있으면 기다리고, 끝내 한도 밖이면 얼마나 어긋났는지 알리며 멈춘다."""
    import numpy as np
    import pytest
    from assistant_robot import pen_real
    clock = [0.]
    monkeypatch.setattr(pen_real.time, 'monotonic', lambda: clock[0])
    monkeypatch.setattr(pen_real.time, 'sleep', lambda s: clock.__setitem__(0, clock[0]+s))
    arm, target = pen_real.Arm(None, {}), np.array([750., -58., 363., 0., 140., 0.])
    gaps = iter([.9, .6, .3])
    arm.pose = lambda: target+[next(gaps), 0, 0, 0, 0, 0]
    arm.arrive(target)
    assert clock[0] == pytest.approx(.2)
    arm.pose = lambda: target+[.8, 0, 0, 0, 0, 0]
    with pytest.raises(ValueError, match='0.80 mm'):
        arm.arrive(target)
