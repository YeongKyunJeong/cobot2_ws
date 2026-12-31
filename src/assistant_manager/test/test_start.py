"""한 번에 켜는 launch 파일의 구성, 통신 설정, 거절 조건과 끄는 순서를 검사한다. 로봇, 카메라, 마이크를 켜지 않는다."""
import importlib.util
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest
from assistant_manager import start
from launch import LaunchContext
from launch.actions import ExecuteProcess, GroupAction, SetEnvironmentVariable

PACKAGE = Path(__file__).resolve().parents[1]
ROOT = PACKAGE.parents[1]
DEFAULTS = {'mode': 'real', 'voice': 'true', 'web_pc': '', 'grade': 'true', 'operator': 'true'}


def load(name):
    """launch 폴더의 파일 하나를 모듈로 불러온다."""
    spec = importlib.util.spec_from_file_location(name, PACKAGE / f'launch/{name}.launch.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def system(monkeypatch):
    """robot_system의 구성을 만들어 {프로그램 이름: 명령}과 전체 동작을 반환하는 함수를 준다."""
    monkeypatch.chdir('/')
    monkeypatch.setattr(start, 'refuse_running', lambda programs: None)
    module = load('robot_system')
    monkeypatch.setattr(module, 'check_real', lambda *_: None)

    def build(**changes):
        """인자를 바꿔 구성을 만든다. 실행하지는 않는다."""
        context = LaunchContext()
        context.launch_configurations.update({**DEFAULTS, **changes})
        actions = module.open_system(context)
        parts = {item.process_description._Executable__name[0].text:
                 [word[0].text for word in item.cmd][2:]
                 for item in actions if type(item) is ExecuteProcess}
        return parts, actions
    return build


def test_real_parts(system):
    """로봇 서버는 입력받을 창에서, 드라이버는 마지막에 끄는 방식으로 켜는지 확인한다."""
    parts, actions = system(web_pc='student@pc')
    assert {name: command[0] for name, command in parts.items()} == {
        'operator': 'app', 'robot_driver': 'last', 'camera': 'plain', 'robot_server': 'window',
        'voice': 'plain', 'page_scan': 'plain'}
    assert parts['voice'][-2:] == ['run', 'student@pc']
    assert sum(isinstance(item, GroupAction) for item in actions) == 2
    assert Path.cwd() == ROOT


def test_grade_needs_voice(system):
    """채점을 끌 수 있고, 음성 없이는 켜지 않는지 확인한다."""
    assert 'page_scan' not in system(grade='false')[0]
    with pytest.raises(ValueError, match='voice:=true'):
        system(voice='false')
    with pytest.raises(ValueError, match='mode'):
        system(mode='fake')


def test_grade_setup(monkeypatch, tmp_path):
    """채점 환경이나 모델이 없으면 무엇이 없는지 알리고, 채점을 끄면 묻지 않는지 확인한다."""
    module = load('robot_system')
    (tmp_path / 'cobot2_ws').mkdir()
    monkeypatch.setenv('HOME', str(tmp_path))
    monkeypatch.setenv('HF_HOME', str(tmp_path / 'models'))
    root = tmp_path / 'cobot2_ws'
    module.check_real(root, False)
    with pytest.raises(RuntimeError, match='venv-vlm.*PaddleOCR.*grade:=false'):
        module.check_real(root, True)
    for path in (root / '.venv-vlm/bin/python', tmp_path / 'models' / module.GRADE_MODEL):
        path.mkdir(parents=True)
    module.check_real(root, True)


def test_sim_has_no_device(system):
    """모의에서는 장비 프로그램을 켜지 않고 실제 로봇과 다른 도메인을 쓰는지 확인한다."""
    parts, actions = system(mode='sim')
    assert list(parts) == ['operator']
    values = {item.name[0].text: item.value[0].text for item in actions
              if isinstance(item, SetEnvironmentVariable)}
    assert values['ROS_DOMAIN_ID'] == '52'
    assert values['ROS_AUTOMATIC_DISCOVERY_RANGE'] == 'LOCALHOST'


def test_refuse_running():
    """이미 켜져 있는 프로그램의 이름을 알리고 시작하지 않는지 확인한다."""
    start.refuse_running({'없는 것': 'no-such-program-[0-9]{9}'})
    with pytest.raises(RuntimeError, match='시험 중'):
        start.refuse_running({'시험 중': 'pytest'})


def test_driver_stops_last(tmp_path):
    """로봇을 움직이는 프로그램이 끝난 뒤에 드라이버가 꺼지는지 확인한다."""
    folder = tmp_path / 'scripts'
    folder.mkdir()
    log = tmp_path / 'log'
    code = ('import signal, sys, time\n'
            f'log = open({str(log)!r}, "a", buffering=1)\n'
            'def stop(*_):\n    time.sleep(float(sys.argv[2])); print(sys.argv[1], file=log); sys.exit()\n'
            'signal.signal(signal.SIGINT, stop)\nprint("on", file=log)\nwhile True: time.sleep(0.05)\n')
    for name in ('action_bridge.py', 'driver.py'):
        (folder / name).write_text(code)
    mover = subprocess.Popen([sys.executable, str(folder / 'action_bridge.py'), 'robot', '1'])
    driver = subprocess.Popen(['bash', str(ROOT / 'scripts/run_part.bash'), 'last', sys.executable,
                               str(folder / 'driver.py'), 'driver', '0'])
    try:
        end = time.monotonic() + 10
        while not log.exists() or log.read_text().count('on') < 2:
            assert time.monotonic() < end
            time.sleep(0.05)
        for process in (driver, mover):
            os.kill(process.pid, signal.SIGINT)
        assert driver.wait(30) == 0
    finally:
        mover.kill()
        driver.kill()
    assert log.read_text().split()[2:] == ['robot', 'driver']
