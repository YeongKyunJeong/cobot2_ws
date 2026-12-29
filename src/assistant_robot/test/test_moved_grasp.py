"""잡는 곳이 바뀌었을 때 위치 1과 2를 바르게 만드는지 확인한다."""
from pathlib import Path
import sys

import numpy as np
import pytest
from scipy.spatial.transform import Rotation
import yaml

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT/'scripts'))
import moved_grasp  # noqa: E402

POSES = yaml.safe_load((ROOT/'src/assistant_robot/config/taught_poses.yaml').read_text())


def test_grasp_moves_with_lift():
    before = yaml.safe_dump(POSES)
    new = moved_grasp.moved(POSES, 'eraser_grasp', 'eraser_lift', [470, -150, 120])
    low, high = (np.array(new['eraser_'+k]['tcp_base_mm_deg']) for k in ('grasp', 'lift'))
    old = np.array(POSES['eraser_grasp']['tcp_base_mm_deg'])
    assert low[:3].tolist() == [470, -150, old[2]]
    assert np.allclose(high-low, [0, 0, POSES['eraser_lift']['tcp_base_mm_deg'][2]-old[2], 0, 0, 0])
    a, b = (Rotation.from_euler('ZYZ', p[3:], degrees=True) for p in (old, low))
    assert np.allclose((b*a.inv()).as_rotvec(degrees=True), [0, 0, -60])  # 120도는 -60도와 같은 집게 방향
    assert new['eraser_carry'] is POSES['eraser_carry'] and yaml.safe_dump(POSES) == before


@pytest.mark.parametrize('at', [[1.], [1, 2, 3, 4], [float('nan'), 0]])
def test_bad_position(at):
    with pytest.raises(ValueError):
        moved_grasp.moved(POSES, 'eraser_grasp', 'eraser_lift', at)


def test_holder_gap():
    points = [('L', (np.array([0., 100, 0]), None), (np.array([200., 100, 0]), None)),
              ('J', (None, np.zeros(2)), (None, np.array([40., 0])))]
    assert np.allclose(moved_grasp.gap(points, [100, 0], lambda q: q), [100, 60])
