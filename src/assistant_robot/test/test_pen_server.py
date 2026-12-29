import pytest
from assistant_interfaces.srv import PenCommand
from assistant_robot.pen_server import arguments, Server


def test_service_args():
    assert arguments(PenCommand.Request(command='check')) == ['--check']
    assert arguments(PenCommand.Request(command='record', point='p0')) == ['--record', 'p0']
    assert arguments(PenCommand.Request(command='plan', lines=['--write'])) == [
        '--plan', '--', '--write']
    for req in [dict(command='record', point='p2'), dict(command='write'), dict(command='record', point='home'),
                dict(command='write', point='p1', lines=['1']), dict(command='bad')]:
        with pytest.raises(ValueError):
            arguments(PenCommand.Request(**req))


def test_busy():
    server = Server()
    with server.lock:
        result = server.handle(PenCommand.Request(command='write', lines=['1']), PenCommand.Response())
    assert not result.success and result.message == 'BUSY'


def test_trigger_file(tmp_path, monkeypatch):
    from assistant_robot.pen_server import from_file
    monkeypatch.chdir(tmp_path)
    (tmp_path/'scripts').mkdir()
    path = tmp_path/'scripts/board_lines.yaml'
    path.write_text("board_lines: ['123', 'x=9']")
    assert arguments(from_file('write')) == ['--write', '--', '123', 'x=9']
    path.write_text("board_lines: []")
    with pytest.raises(ValueError):
        from_file('write')


def test_bringup_has_one_camera_and_no_rg2_server():
    import runpy
    from pathlib import Path
    from launch_ros.actions import Node
    path = Path(__file__).resolve().parents[1]/'launch/pen_bringup.launch.py'
    launch = runpy.run_path(str(path))['generate_launch_description']()
    packages = [x.node_package for x in launch.entities if isinstance(x, Node)]
    assert packages.count('realsense2_camera') == 1
    assert 'onrobot_rg_control' not in packages
    assert 'controller_manager' in packages


@pytest.mark.parametrize('stage', ['check_pick', 'pick_pen', 'lift_pen', 'return_pen'])
def test_pen_triggers(stage):
    from assistant_robot.pen_server import TRIGGERS, from_file
    assert arguments(from_file(TRIGGERS[stage])) == ['--'+stage]
