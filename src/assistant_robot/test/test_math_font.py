from unittest.mock import Mock
import numpy as np
import pytest
from assistant_robot.math_font import GLYPHS, write_math
from assistant_robot.pen_path import generate, waypoints
from assistant_robot.pen_real import Arm, execute
from test_pen_real import CFG, HOME

MATH = dict(CFG, font='math', font_size=24, font_min_size=14)


def points(lines, **kw):
    return np.array([p for stroke in write_math(lines, **kw) for s in stroke for p in s])


def test_all_glyphs_are_continuous_and_inside():
    for char in GLYPHS:
        for stroke in write_math([char]):
            for a, b in zip(stroke, stroke[1:]):
                assert np.allclose(a[-1], b[0])
            assert all(np.linalg.norm(np.subtract(s[0], s[1])) > 0 for s in stroke)
    p = points([r'x = \frac{-b \pm \sqrt{b^2-4ac}}{2a}', r'\sin^2 x + \cos^2 x = 1', 'y_1 = 30^\\circ'])
    assert p.min() >= 0 and p[:, 0].max() <= 300 and p[:, 1].max() <= 240


def test_long_text_shrinks_then_fails():
    small, big = points(['1+2+3+4+5+6+7+8+9']), points(['1+2'])
    assert np.ptp(small[:, 1]) < np.ptp(big[:, 1])
    with pytest.raises(ValueError, match='OUT_OF_BOARD'):
        write_math(['5'*40])


@pytest.mark.parametrize('text', ['^2', 'x^', 'x^2^3', r'\frac{1}', '{x', 'x}', r'\unknown x', '가', '{}', '=^2', '1 & 2',
                                  r'\sqrt[3{x}', r'\left(x', r'x \right)', r'\begin{cases} x', r'a \\ b',
                                  r'\begin{matrix} \end{matrix}', r'\begin{cases} x \end{matrix}'])
def test_bad_expression(text):
    with pytest.raises(ValueError):
        write_math([text])


def test_equivalent_input():
    assert write_math(['x²']) == write_math(['x^2']) == write_math(['x^{2}'])


FORMULAS = [
    r'\int_0^1 x^2 \, dx = \frac{1}{3}', r'\sum_{k=1}^{n} k = \frac{n(n+1)}{2}', r'\lim_{x \to \infty} \frac{1}{x} = 0',
    "f'(x) = 3x^2", r'\alpha + \beta = \Delta', r'\triangle ABC \backsim \triangle DEF', r'\vec{a} \perp \overline{AB}',
    r'A \cap B \subset \{x \mid x \in A\}', r'\begin{cases} x+y=3 \\ 2x-y=0 \end{cases}',
    r'\begin{pmatrix} 1 & 2 \\ 3 & 4 \end{pmatrix}', r'\binom{n}{r} = {}_{n}C_{r} = _nC_r',
    r'\left[ \frac{x^3}{3} \right]_0^1', r'\begin{aligned} 2x+1 &= 5 \\ x &= 2 \end{aligned}', r'50\% \approx \sec x']


@pytest.mark.parametrize('text', FORMULAS)
def test_formulas_can_be_sent_to_robot(text):
    p = points([text])
    assert p.min() >= 0 and p[:, 0].max() <= 285 and p[:, 1].max() <= 240
    steps = generate(MATH, HOME, [text])
    assert all(len(q) < 100 for name, q in steps if name == 'curve')


def test_root_index_and_arrow_are_not_letters():
    # 3이 루트 안이 아니라 왼쪽 위에 있어야 한다.
    root, body, index = write_math([r'\sqrt[3]{1}'])
    xy = lambda stroke: np.array([p for s in stroke for p in s])
    assert xy(index)[:, 0].max() < xy(body)[:, 0].min()
    assert xy(index)[:, 1].max() < xy(root)[:, 1].max()
    assert write_math([r'x \leftrightarrow y']) == write_math(['x ↔ y'])


def test_layout_positions():
    def box(stroke):
        p = np.array([p for s in stroke for p in s])
        return p.min(axis=0), p.max(axis=0)
    total, low, high = (box(s) for s in write_math([r'\sum_{1}^{1}']))
    assert low[0][1] > total[1][1] or high[0][1] > total[1][1]
    assert min(low[1][1], high[1][1]) < total[0][1]
    # 행렬 괄호는 안의 숫자를 모두 감싼다.
    strokes = [box(s) for s in write_math([r'\begin{pmatrix} 1 \\ 1 \end{pmatrix}'])]
    left, right, digits = strokes[0], strokes[-1], strokes[1:-1]
    assert all(left[0][1] < d[0][1] and d[1][1] < left[1][1] for d in digits)
    assert all(left[1][0] < d[0][0] and d[1][0] < right[0][0] for d in digits)


def test_curves_stay_on_plane():
    steps = generate(MATH, HOME, ['x^2 = 9'])
    curves = [p for name, p in steps if name == 'curve']
    assert curves and all(np.allclose(p[:, 2], 100) and len(p) < 100 for p in curves)
    assert len(waypoints(steps)) > len(steps)
    with pytest.raises(ValueError, match='TCP limits'):
        generate(dict(MATH, maximum=[500, 400, 350]), HOME, ['x^2 = 9'])


def test_execute_sends_whole_curve(monkeypatch):
    monkeypatch.setattr('assistant_robot.pen_real.time.sleep', lambda _: None)
    steps = generate(MATH, HOME, ['8'])
    arm = Mock()
    execute(arm, Mock(), MATH, HOME, steps, joints=[0]*6)
    arm.curve.assert_called_once()
    curve = arm.curve.call_args.args[0]
    assert any(np.array_equal(c.args[0], curve[-1]) for c in arm.check_pose.call_args_list)
    real = Arm(Mock(), dict(MATH, curve_speed_mm_s=30, curve_acc_mm_s2=200))
    real.motion, real.check_pose = Mock(), Mock()
    real.curve(curve)
    sent = real.motion.call_args.kwargs
    assert sent['pos_cnt'] == len(sent['pos']) == len(curve)
    assert np.allclose(sent['pos'][0].data, curve[0])


def test_contact_lift_only_changes_writing_height():
    cfg = dict(MATH, contact_lift_mm=.5)
    steps = generate(cfg, HOME, ['x=2'])
    inked = np.vstack([p for name, p in steps if name in ('stroke', 'curve')])
    assert np.allclose(inked[:, 2], 100.5)
    for bad in (-.1, 4):
        with pytest.raises(ValueError, match='contact_lift_mm'):
            generate(dict(MATH, contact_lift_mm=bad), HOME, ['1'])


@pytest.mark.parametrize('verified', [True, False])
def test_write_needs_only_verified(verified, tmp_path, monkeypatch):
    import sys
    import yaml
    from assistant_robot import pen_real
    folder = tmp_path/'src/assistant_robot/config'
    folder.mkdir(parents=True)
    (tmp_path/'build').mkdir()
    speeds = {k: 1. for k in ('joint_speed_deg_s', 'joint_acc_deg_s2', 'line_speed_mm_s', 'line_acc_mm_s2',
                              'touch_speed_mm_s', 'curve_speed_mm_s', 'curve_acc_mm_s2',
                              'write_speed_mm_s', 'write_acc_mm_s2', 'place_speed_mm_s',
                              'long_line_speed_mm_s')}
    cfg = dict(MATH, **speeds, verified=verified)
    (folder/'pen_real.yaml').write_text(yaml.safe_dump(cfg))
    (folder/'m0609_home.yaml').write_text(yaml.safe_dump(HOME))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv('ROS_DOMAIN_ID', '50')
    monkeypatch.setattr(sys, 'argv', ['pen_real', '--write_pen', '8'])
    ran = Mock()
    monkeypatch.setattr(pen_real, 'run', ran)
    monkeypatch.setattr(pen_real, 'rclpy', Mock())
    if verified:
        pen_real.cli()
        ran.assert_called_once()
    else:
        with pytest.raises(ValueError, match='verify'):
            pen_real.cli()
        ran.assert_not_called()


@pytest.mark.parametrize('bump,ok', [(0, True), (4, False)])
def test_probed_tilt_is_followed(bump, ok, monkeypatch):
    """오른쪽으로 갈수록 높아지는 가상 보드. bump는 한 귀퉁이만 튀어나온 높이다."""
    from types import SimpleNamespace as N
    from assistant_robot.pen_real import probe_surface
    monkeypatch.setattr('assistant_robot.pen_real.time.sleep', lambda _: None)
    cfg = dict(MATH, writing_angle_deg=80, writing_angle_tolerance_deg=3, probe_force_n=4,
               probe_step_mm=.5, probe_stiffness=[3000]*3+[200]*3, contact_lift_mm=.5, via=None)
    now = [np.array([530, 20, 150, 0, 170, 0.])]
    start = now[0]

    def surface(p):
        return 100+.01*(p[0]-530)+(bump if p[0] > 560 and p[1] > 40 else 0)

    def call(name, kind, **kw):
        if name.endswith('ikin'):
            return N(conv_posj=[0, 20, 60, 0, 90, 0])
        return N(tool_force=[0, 0, 3*max(0., surface(now[0])-now[0][2]), 0, 0, 0])

    def pose():
        p = now[0].copy()
        p[2] = max(p[2], surface(p))
        return p
    arm = Mock()
    arm.call.side_effect, arm.pose.side_effect = call, pose
    # 순응 제어 중에는 실물처럼 명령보다 1.3 mm 위에 멈추고, 끈 뒤에도 그대로 남는다.
    arm.motion.side_effect = lambda *a, pos, **k: now.__setitem__(0, np.array(pos)+[0, 0, 1.3, 0, 0, 0])
    arm.line.side_effect = lambda target, slow: now.__setitem__(0, np.array(target))
    arm.check_pose = lambda target: Arm.check_pose(arm, target)
    if not ok:
        with pytest.raises(ValueError, match='평면에서'):
            probe_surface(arm, Mock(), cfg, dict(HOME, solution_space=2), start)
        assert np.allclose(now[0], start)
        return
    contact, points = probe_surface(arm, Mock(), cfg, dict(HOME, solution_space=2), start)
    assert np.allclose(now[0], start) and len(points) == 5
    steps = generate(dict(cfg, contact=contact.tolist(), surface=np.array(points).tolist()), HOME, ['x=0'])
    inked = np.vstack([p for name, p in steps if name in ('stroke', 'curve')])
    assert np.allclose(inked[:, 2]-[surface(p) for p in inked], .5, atol=.02)


def test_fast_speed_only_over_board(monkeypatch):
    monkeypatch.setattr('assistant_robot.pen_real.time.sleep', lambda _: None)
    steps = generate(dict(MATH, pen_up_mm=5), HOME, ['x=1'])
    assert all(np.isclose(p[2], 105) for name, p in steps if name == 'clear')
    arm, used = Mock(), []
    arm.line.side_effect = lambda target, slow: used.append((arm.zone == 'write', float(target[2])))
    execute(arm, Mock(), MATH, HOME, steps, joints=[0]*6)
    assert all(z <= 105 for fast, z in used if fast) and sum(fast for fast, _ in used) > 5
    assert not used[-1][0] and not used[-2][0]
    with pytest.raises(ValueError, match='pen_up_mm'):
        generate(dict(MATH, pen_up_mm=1), HOME, ['1'])


@pytest.mark.parametrize('clock,top', [(3, [-1, 0]), (10.5, [.707, -.707]), (12, [0, -1])])
def test_pen_leans_away_from_tip(clock, top):
    from assistant_robot.pen_board import Board
    from assistant_robot.pen_path import board_ready_pose, check_writing_angle
    from scipy.spatial.transform import Rotation
    cfg = dict(MATH, writing_angle_deg=80, writing_angle_tolerance_deg=3, pen_tip_clock=clock)
    board = Board(np.array([cfg[f'p{i}'] for i in range(4)], dtype=float), cfg)
    pose = board_ready_pose(cfg, board)
    turn = Rotation.from_euler('ZYZ', pose[3:], degrees=True)*Rotation.from_euler('ZYZ', cfg['pick'][3:], degrees=True).inv()
    assert np.allclose(turn.apply([0, 0, 1])[:2]/np.sin(np.radians(10)), top, atol=.01)
    assert check_writing_angle(cfg, pose, board.normal) == pytest.approx(80)
    with pytest.raises(ValueError, match='펜촉 방향'):
        check_writing_angle(dict(cfg, pen_tip_clock=(clock+6) % 12), pose, board.normal)


def test_page_right_limits_text():
    formula = [r'x = \frac{-b \pm \sqrt{b^2-4ac}}{2a}']
    assert points(formula, right=205)[:, 0].max() <= 205
    with pytest.raises(ValueError, match='OUT_OF_BOARD'):
        write_math(['1+2+3+4+5+6+7+8+9'], right=205)


def test_unreachable_route_is_rejected():
    from types import SimpleNamespace as N
    from assistant_robot.pen_real import check_reach
    steps = generate(MATH, HOME, ['x'])
    arm = Mock()

    def call(name, kind, pos, **kw):
        arm.at = pos if name.endswith('ikin') else arm.at
        return N(conv_posj=[0, 20, elbow, 0, 90, 0], conv_posx=arm.at)
    arm.call.side_effect = call
    elbow = 60
    check_reach(arm, dict(HOME, solution_space=2), steps)
    elbow = 5
    with pytest.raises(ValueError, match='닿지 않는'):
        check_reach(arm, dict(HOME, solution_space=2), steps)
    arm.line.assert_not_called()


def test_pen_is_released_slowly_above_holder(monkeypatch):
    from assistant_robot.pen_real import recover, stage_steps
    monkeypatch.setattr('assistant_robot.pen_real.time.sleep', lambda _: None)
    cfg = dict(MATH, place_lift_mm=1.5)
    for steps, stage in ((stage_steps('return_pen', cfg, HOME), 'return_pen'), (generate(cfg, HOME, ['1']), None)):
        arm, moves = Mock(), []
        arm.line.side_effect = lambda target, slow: moves.append((arm.zone, float(target[2])))
        execute(arm, Mock(), cfg, HOME, steps, stage=stage, joints=[0]*6)
        assert moves[-2:] == [('place', 151.5), ('line', 200.)]
    arm = Mock()
    for z, ok in ((150, True), (151.5, True), (160, False)):
        now = np.array([350, 300, z, 0, 180, 0.])
        arm.pose.side_effect = lambda: now
        arm.check_pose = lambda target: Arm.check_pose(arm, target)
        if ok:
            recover('release_at_pick', arm, Mock(), cfg, HOME, [0]*6)
        else:
            with pytest.raises(ValueError, match='TCP pose'):
                recover('release_at_pick', arm, Mock(), cfg, HOME, [0]*6)


def test_release_by_hand_only_above_holder():
    from assistant_robot.pen_path import pickup_top
    from assistant_robot.pen_real import release_by_hand
    arm, hand = Mock(), Mock()
    release_by_hand(arm, hand, CFG)
    assert np.allclose(arm.check_pose.call_args.args[0], pickup_top(CFG))
    hand.command.assert_called_once_with(False)
    arm.line.assert_not_called()
    arm.check_pose.side_effect = ValueError('unexpected TCP pose')
    with pytest.raises(ValueError):
        release_by_hand(arm, hand, CFG)
    hand.command.assert_called_once()


@pytest.mark.parametrize('width,ok', [(14.9, True), (24.5, False)])
def test_crooked_grip_is_rejected(width, ok, monkeypatch):
    from assistant_robot.pen_real import RG2, stage_steps
    monkeypatch.setattr('assistant_robot.pen_real.time.sleep', lambda _: None)
    hand = RG2.__new__(RG2)
    hand.cfg, hand.command = dict(CFG, held_mm=15.), Mock()
    held = []
    hand.command.side_effect = lambda grip, **kw: held.append(grip)
    hand.read = lambda: (0, 1, width) if held and held[-1] else (0, 0, float(CFG['open_mm']))
    steps = stage_steps('pick_pen', CFG, HOME)
    if ok:
        execute(Mock(), hand, hand.cfg, HOME, steps, stage='pick_pen', joints=[0]*6)
    else:
        with pytest.raises(ValueError, match='width'):
            execute(Mock(), hand, hand.cfg, HOME, steps, stage='pick_pen', joints=[0]*6)


def test_straight_strokes_are_dragged():
    from assistant_robot.pen_route import pen_strokes
    text = [r'\frac{1}{2} - \sqrt{16} = 4']
    plain = pen_strokes(text, MATH)
    for clock, sign in ((1.5, -1), (3, -1), (10.5, 1)):
        turned = pen_strokes(text, dict(MATH, pen_tip_clock=clock))
        assert len(turned) == len(plain)
        for old, new in zip(plain, turned):
            # 방향만 바뀌고 획의 모양과 연결은 같아야 한다.
            assert sorted(p for s in old for p in s) == sorted(p for s in new for p in s)
            assert all(a[-1] == b[0] for a, b in zip(new, new[1:]))
            (x0, y0), (x1, y1) = new[0][0], new[-1][-1]
            if all(len(s) == 2 for s in new) and abs(y1-y0) < 1e-6:
                assert (x1-x0)*sign > 0
    root = max(pen_strokes([r'\sqrt{16}'], dict(MATH, pen_tip_clock=1.5)), key=len)
    assert root[0][0][0] > root[-1][-1][0]


def test_only_long_lines_are_slow(monkeypatch):
    monkeypatch.setattr('assistant_robot.pen_real.time.sleep', lambda _: None)
    cfg = dict(MATH, long_line_mm=20, pen_tip_clock=None)
    steps = generate(cfg, HOME, [r'\sqrt{123456} - 1'])
    arm, moves = Mock(), []
    arm.line.side_effect = lambda target, slow: moves.append((arm.zone, np.array(target[:3])))
    arm.curve.side_effect = lambda targets: moves.append(('curve', np.array(targets[-1][:3])))
    execute(arm, Mock(), cfg, HOME, steps, joints=[0]*6)
    lengths = [(zone, np.linalg.norm(b-a)) for (_, a), (zone, b) in zip(moves, moves[1:])]
    slow = [n for zone, n in lengths if zone == 'long_line']
    assert slow and min(slow) >= 20
    assert any(zone == 'write' and n < 20 for zone, n in lengths)
