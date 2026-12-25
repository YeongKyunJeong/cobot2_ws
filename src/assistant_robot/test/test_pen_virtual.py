from types import SimpleNamespace as N
from unittest.mock import Mock
import numpy as np
import pytest
from assistant_robot import pen_virtual as pv
from assistant_robot.pen_path import generate
from assistant_robot.pen_real import execute
from test_pen_real import CFG, HOME


@pytest.mark.parametrize('env', [{}, dict(ROS_DOMAIN_ID='50', ROS_AUTOMATIC_DISCOVERY_RANGE='LOCALHOST'),
                                 dict(ROS_DOMAIN_ID='197')])
def test_only_isolated_domain(env):
    with pytest.raises(ValueError, match='가상 전용'):
        pv.check_environment(env)


def test_real_robot_is_rejected_before_motion():
    arm = pv.VirtualArm(Mock(), CFG)
    arm.call = Mock(return_value=N(robot_system=0))
    with pytest.raises(ValueError, match='가상 로봇이 아님'):
        pv.setup(arm, CFG, HOME)
    with pytest.raises(ValueError, match='가상 로봇이 아님'):
        arm.ready('test')
    assert {c.args[0] for c in arm.call.call_args_list} == {'system/get_robot_system'}


def test_full_cycle_and_drawing(monkeypatch):
    monkeypatch.setattr('assistant_robot.pen_real.time.sleep', lambda _: None)
    steps = generate(CFG, HOME, ['123'], contact=True)
    arm, hand = Mock(), pv.VirtualRG2(CFG)
    execute(arm, hand, CFG, HOME, steps, joints=[0]*6)
    assert hand.read() == (0, 0, 30.)
    points = [np.array(p[:3]) for _, p in steps if p is not None]
    strokes = [name for name, _ in steps]
    expected = sum(a == b == 'stroke' for a, b in zip(strokes, strokes[1:]))
    assert pv.drawing(CFG, points).count('<line') == expected


def test_tcp_offset_is_recovered():
    flange = np.array([368., 6., 425., 10, 180, 10])
    offset = np.linalg.inv(pv.pose_matrix(flange)) @ pv.pose_matrix(np.array([368., 6, 215, 10, 180, 10]))
    assert np.allclose(offset[:3, 3], [0, 0, 210])
