"""복구 프로그램이 HOME까지 고르는 길을 저장한 자세와 고정물로 계산해 검사한다. 장비를 쓰지 않는다."""
import sys
from pathlib import Path

import numpy as np
import pytest
import yaml

REPO = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(REPO / 'scripts'), str(REPO / 'src/assistant_grasp')]
import recover_home  # noqa: E402

HOME, POSES = (yaml.safe_load((recover_home.CONFIG / name).read_text())
               for name in ('m0609_home.yaml', 'taught_poses.yaml'))
STOPS = [name for name, item in POSES.items()
         if isinstance(item, dict) and 'tcp_base_mm_deg' in item]


@pytest.mark.parametrize('name', STOPS)
def test_way_home_is_clear(name):
    """저장한 어느 자세에서 멈췄어도 홈으로 갈 수 있고, 가는 길이 고정물에 닿지 않는지 확인한다."""
    import eraser_route
    from route_run import gaps, line_path
    joints = np.array(POSES[name]['joints_deg'], float)
    pose = np.array(POSES[name]['tcp_base_mm_deg'], float)
    top, path = recover_home.plan(joints, pose, HOME), [np.radians(joints)]
    if top is None:
        assert pose[2] >= HOME['home_tcp_base_mm_deg'][2] - 1
    else:
        assert top[2] > pose[2] and np.allclose(np.delete(top, 2), np.delete(pose, 2))
        path += list(line_path(joints, [top]))
    path += list(np.linspace(path[-1], np.radians(HOME['home_joints_deg']), 60))
    assert gaps(eraser_route.fixed_boxes(), np.array(path), 96.).min() > 5


def test_low_way_is_refused():
    """가는 길이 책상 가까이 내려가면 움직이지 않는지 확인한다."""
    with pytest.raises(ValueError, match='너무 낮음'):
        recover_home.plan([0, 60, 110, 0, 10, 0], np.array([500., 0, 300, 0, 180, 0]), HOME)
