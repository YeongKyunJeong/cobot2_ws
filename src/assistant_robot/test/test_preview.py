import pytest
import numpy as np
from assistant_robot.board_calibration import board_frame, residual
from assistant_robot.writing_planner import plan, svg
from assistant_robot.marker_control import MarkerControl


def test_strokes():
    assert len(plan(['1', 'x='])) == 6
    assert svg(plan(['123'])).count('polyline') == 12


@pytest.mark.parametrize('lines,code', [
    ([], 'EMPTY_LINE'), (['1', ' '], 'EMPTY_LINE'), (['3/4'], 'UNSUPPORTED_GLYPH'),
    (['5'*16], 'OUT_OF_BOARD'), (['2']*7, 'OUT_OF_BOARD')])
def test_reject(lines, code):
    with pytest.raises(ValueError, match=code):
        plan(lines)


def test_frame():
    p = dict(p0=[0, 0, 0], p1=[3, 0, 0], p2=[0, -2, 0], p3=[3, -2, 0])
    with pytest.raises(ValueError, match='UNVERIFIED_TCP'):
        board_frame(p)
    p.update(tcp='MARKER', verified=True)
    _, u, v = board_frame(p)
    assert np.allclose(u, [1, 0, 0]) and np.allclose(v, [0, -1, 0])
    p['p1'][2] = 50
    assert residual(p) == 50
    with pytest.raises(ValueError, match='NONPLANAR'):
        board_frame(p)


def test_disabled():
    with pytest.raises(NotImplementedError):
        MarkerControl().pick()
