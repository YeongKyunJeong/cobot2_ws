import pytest
from assistant_robot.writing_test import sequence, interpolate, HOME


def test_virtual_pen():
    path = sequence('123')
    assert path[-1] == ('HOME', HOME)
    assert [s for s, p in path][:7] == [
        'OPEN', 'APPROACH', 'DESCEND', 'GRIP', 'MOCK_GRIP_CHECK', 'LIFT', 'MOVEJ_PLACEHOLDER']
    assert path[1][1][2] == HOME[2]
    assert path[1][1][:2] == path[2][1][:2] == path[5][1][:2]
    assert path[5][1][2] - path[2][1][2] == 50
    assert sum(s == 'WRITE' for s, p in path) == 12
    for stage, (x, y, z) in path:
        if stage == 'WRITE':
            assert 30 <= x <= 210 and 30 <= y <= 150 and z == 0
    assert interpolate(HOME, (1,2,3), 1.1) == (1,2,3)


@pytest.mark.parametrize('text', ['1234567890123', '3/4', '', '1\n2\n3\n4\n5'])
def test_bad_request(text):
    with pytest.raises(ValueError):
        sequence(text)


def test_pick_plan():
    from assistant_robot.pick_plan import inspect_plan
    cfg = dict(home_tcp=None, pen_pick=[442.21,301.42,169.53,31.73,-179.49,31.88], lift_mm=50)
    p = inspect_plan(cfg)
    assert p['approach'][2] is None and 'home_tcp' in p['missing']
    assert p['lift'] == [442.21,301.42,219.53,31.73,-179.49,31.88]
    cfg['home_tcp'] = [0,0,300,0,0,0]
    assert inspect_plan(cfg)['approach'][2] == 300
    cfg['home_tcp'][2] = 120
    with pytest.raises(ValueError, match='HOME_NOT_ABOVE_PICK'):
        inspect_plan(cfg)


def test_quadratic():
    from assistant_robot.writing_planner import plan
    eq = 'x^2 +3x + 4 = 42'
    assert plan([eq]) == plan([eq.replace('^2','²')])
    strokes = plan([eq])
    assert strokes[2][0][1] < strokes[0][0][1]
    assert all(30 <= x <= 210 and 30 <= y <= 150
               for s, (x,y,z) in sequence(eq) if s == 'WRITE')
    with pytest.raises(ValueError):
        plan(['^2'])


def test_cube():
    from assistant_robot.writing_planner import plan
    assert plan(['r^3 = 125']) == plan(['r³ = 125'])
    assert len(plan(['r^3'])) == len(plan(['r'])) + len(plan(['3']))
    for bad in ('^3', 'x^2^3', '+^3', 'x^4'):
        with pytest.raises(ValueError, match='UNSUPPORTED_GLYPH'):
            plan([bad])
