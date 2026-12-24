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


@pytest.mark.parametrize('contact,z', [(False, 105), (True, 100)])
def test_cycle(contact, z):
    steps = generate(CFG, HOME, ['x=5'], contact)
    assert all(p[2] == z for label, p in steps if label == 'stroke')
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
                                    ['2x + 5 = 15', '2x = 10', 'x = 5'], ['-1']])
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


def test_air_write_same_xy_and_order():
    import numpy as np
    air = generate(CFG, HOME, ['123'])
    write = generate(CFG, HOME, ['123'], contact=True)
    assert len(air) == len(write)
    for (stage, a), (other, b) in zip(air, write):
        assert stage == other
        if a is not None:
            assert np.allclose(a-b, [0, 0, 5 if stage == 'stroke' else 0, 0, 0, 0])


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
        generate(dict(cfg, contact=None), HOME, text, True)
    steps = generate(cfg, HOME, text, True)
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
    assert events[2:5] == [tuple(cfg['pick']), ('wait', 2.), ('grip', True)]
    assert events[-5] == tuple(cfg['pick'])
    assert events[-4] == ('wait', 3.)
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


@pytest.mark.parametrize('contact', [True, False])
def test_held_board_only(contact):
    from assistant_robot.pen_real import board_only
    steps = board_only(generate(CFG, HOME, ['123'], contact))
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
    full = generate(CFG, HOME, ['123'], True)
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
    assert generate(cfg, HOME, ['123'], contact=True)
    del cfg['held_mm']
    assert generate(cfg, HOME, ['123'])
    for field in ('contact', 'minimum', 'maximum'):
        with pytest.raises(ValueError, match=field):
            generate({**cfg, field: None}, HOME, ['1'], contact=True)
