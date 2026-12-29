"""촬영 순서, 정지 요청, 카메라 보정, 손끝 계산을 시험한다. 실제 로봇과 카메라는 쓰지 않는다."""
import json
import os
import pty
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np
import pytest

from assistant_grasp.erase import make_wave
from assistant_grasp.finger_test import measure
from assistant_grasp.gripper import closing_push, fingertip
from assistant_grasp.hand_eye import calibrate, solve, turn_angle
from assistant_grasp.guide import ask
from assistant_grasp.programs import Program, link_problem
from assistant_grasp.record import load_config
from assistant_grasp.tour import check, lift, make_plan
from assistant_hmi.arm import frames

HERE = Path(__file__).parent


def test_fingertip_moves_forward_when_closing():
    """활짝 열었다 닫으면 손끝이 크게 나오고, 책 두께보다 조금만 열면 거의 그대로다."""
    assert closing_push(96.2, 0) == pytest.approx(39, abs=1.5) and closing_push(25, 5) < 3
    assert closing_push(96, 5, {0: 0, 50: -8, 96: -28}) == pytest.approx(27.2)
    for width, height in ((96.2, 215), (49.4, 184), (24.2, 179.5), (9.4, 176), (3.9, 175.5)):   # 자로 잰 실물
        assert fingertip(width) == pytest.approx(175.7 - height, abs=1.5)
    with pytest.raises(ValueError):
        fingertip(130)
    with pytest.raises(ValueError):
        fingertip(100, {0: 0, 96: -28})


def test_plan_is_reachable_and_returns_home():
    """보정에 충분한 자세가 있고, 모든 이동이 회전량과 높이 제한을 지키며 HOME으로 끝난다."""
    config = load_config()
    route, _ = make_plan(config)
    assert len(route) >= 10 and route[0] == route[-1] == ('home', config['move']['home'])
    for (_, start), (_, goal) in zip(route, route[1:]):
        assert not check(start, goal, config['move'])


def test_low_or_long_moves_are_refused():
    """손끝이 낮아지거나 한 번에 많이 도는 이동은 이유를 알리며 거절한다."""
    limits = load_config()['move']
    assert '내려' in check(limits['home'], [0, 40, 90, 0, 60, 0], limits)
    assert '돕니다' in check(limits['home'], [120, 0, 90, 0, 90, 0], limits)
    assert not check(limits['home'], [0, 0, 90, 0, 90, 265], limits)      # 6번은 270도까지 된다.
    assert '6번' in check(limits['home'], [0, 0, 90, 0, 90, 275], limits)


def test_low_start_is_lifted_straight_up_first():
    """12월 29일 실기에서 멈춘 자세(손끝 117mm, 6번 125도)에서 위로 똑바로 올린 뒤 HOME으로 간다."""
    limits, now = load_config()['move'], np.array([-53.1, 35.7, 57.8, -1.9, 81.2, 125.0])
    path = [now, *lift(now, np.array(limits['home'], float), limits)]
    dense = np.concatenate([np.linspace(a, b, 20) for a, b in zip(path, path[1:])])
    tips = np.array([frames(np.radians(joints))[-1][:3, 3] * 1000 for joints in dense])
    assert np.abs(tips[:, :2] - tips[0, :2]).max() < 2 and np.diff(tips[:, 2]).min() > -.01
    assert not check(path[-1], limits['home'], limits)


def test_hand_eye_needs_enough_photos():
    """사진이 모자라면 계산하지 않는다."""
    with pytest.raises(ValueError, match='이상'):
        solve([np.eye(4)] * 3, [np.eye(4)] * 3, load_config()['board'])


def test_finger_test_saves_measured_heights(tmp_path):
    """폭마다 잰 높이로 손끝 표를 남기고, 낮은 곳이나 거절했을 때는 그리퍼를 움직이지 않는다."""
    config, moved = load_config(), []
    home = config['move']['home']

    def move(_, width):
        moved.append(width)
        return {'width_mm': float(width), 'gripped': False}
    heights = iter(['', '210', '', '188', '', '182.5', '', '181', '', 'x', '180.5', '', '180', ''])
    assert measure(home, config, tmp_path, lambda _: next(heights), lambda _: None, move)
    saved = json.loads((tmp_path / 'fingertip.json').read_text())['fingertip']
    assert saved["0"] == 0 if "0" in saved else saved["0.0"] == 0 and saved['96.0'] == -30 and moved == [*config['gripper']['widths'], 96]
    moved.clear()
    assert measure(home, config, tmp_path, lambda _: 'n', None, move) is False
    with pytest.raises(RuntimeError, match='낮습니다|아래'):
        measure([0, 20, 100, 0, 60, 0], config, tmp_path, lambda _: '', None, move)
    assert not moved


SCRIPT = '''
import sys, rclpy
from fake_robot import DRIVER, TOPICS
from assistant_grasp.record import Recorder, load_config
from assistant_grasp.tour import Arm, make_plan, tour
config = {**load_config(), 'driver': DRIVER, 'topics': TOPICS, 'gripper': {'host': '127.0.0.1', 'port': 1}}
rclpy.init()
node = rclpy.create_node('capture_test')
route, _ = make_plan(config)
asked = []
try:
    tour(Arm(node, config), Recorder(node, 'calibration', config, sys.argv[1]), route, lambda t: asked.append(t) or '')
    print('done', len(asked), len(route))
except RuntimeError as error:
    print('refused', error)
node.destroy_node()
rclpy.shutdown()
'''


HOME_SCRIPT = '''
import rclpy
from fake_robot import DRIVER
from assistant_grasp.record import load_config
from assistant_grasp.tour import Arm, go_home
config = {{**load_config(), 'driver': DRIVER}}
rclpy.init()
arm = Arm(rclpy.create_node('home_test'), config)
go_home(arm, config, lambda text: '{key}')
print('at', round(arm.joints()[0]))
arm.node.destroy_node()
rclpy.shutdown()
'''


def run(tmp_path, *options, script=SCRIPT, keys=''):
    """가짜 로봇을 켜고 촬영을 한 번 돌려 (촬영 출력, 로봇이 받은 요청)을 반환한다."""
    pytest.importorskip('dsr_msgs2')
    env = {**os.environ, 'ROS_DOMAIN_ID': '52', 'ROS_AUTOMATIC_DISCOVERY_RANGE': 'LOCALHOST',
           'PYTHONPATH': f'{HERE}:{os.environ.get("PYTHONPATH", "")}'}
    env.pop('ROS_DISCOVERY_SERVER', None)
    robot = subprocess.Popen([sys.executable, HERE / 'fake_robot.py', *options], env=env, text=True,
                             stdout=subprocess.PIPE)
    try:
        assert robot.stdout.readline().strip() == 'ready'
        result = subprocess.run([sys.executable, '-c', script, tmp_path / 'shots'], env=env, text=True,
                                capture_output=True, timeout=60, input=keys)
        assert result.returncode == 0, result.stderr
    finally:
        robot.terminate()
    return result.stdout, robot.communicate(timeout=10)[0].split('\n')


@pytest.mark.parametrize('options, word', [((), '체커보드'), (('papers',), '무늬')])
def test_tour_photos_recover_the_camera(tmp_path, options, word):
    """가짜 로봇으로 찍은 사진만으로, 체커보드가 있든 없든 카메라의 진짜 위치를 2mm, 0.3도 안으로 찾는다."""
    from fake_robot import TRUE
    out, asked = run(tmp_path, *options)
    route, _ = make_plan(load_config())
    assert f'done {len(route) - 1} {len(route)}' in out          # 이동마다 한 번씩 물었다.
    assert asked.count('move 10') == len(route) - 1 and 'stop' not in asked
    folder = tmp_path / 'shots'
    for path in folder.glob('*.json'):
        assert json.loads(path.read_text())['gripper'] is None
        assert np.load(path.with_suffix('.npz'))['depth_mm'].shape[0] == 10
    camera, info = calibrate(folder, load_config())
    turn = turn_angle(camera[:3, :3] @ TRUE[:3, :3].T)
    print(options, (camera[:3, 3] - TRUE[:3, 3]).round(2), round(turn, 3), info)
    assert word in info['method'] and info['photos'] >= 8
    assert np.linalg.norm(camera[:3, 3] - TRUE[:3, 3]) < 2 and turn < .3 and info['spread_mm'] < 4


@pytest.mark.parametrize('key, moves', [('', 1), ('s', 0), ('q', 0)])
def test_capture_goes_home_only_when_asked(tmp_path, key, moves):
    """HOME 밖에서 시작하면 묻고, 빈 Enter일 때만 HOME으로 간다."""
    out, asked = run(tmp_path, 'away', script=HOME_SCRIPT.format(key=key))
    assert asked.count('move 10') == moves and f'at {0 if moves else 20}' in out


ERASE_SCRIPT = '''
import rclpy
from fake_robot import DRIVER
from assistant_grasp.erase import erase, make_wave
from assistant_grasp.record import load_config
from assistant_grasp.tour import Arm
config = {{**load_config(), 'driver': DRIVER}}
rclpy.init()
arm = Arm(rclpy.create_node('erase_test'), config)
print('moved', erase(arm, make_wave(config), lambda text: '{key}'), 'at', round(arm.joints()[0]))
arm.node.destroy_node()
rclpy.shutdown()
'''


@pytest.mark.parametrize('key', ['', 'q'])
def test_air_erase_stays_high_and_returns(tmp_path, key):
    """휘적거리는 동안 HOME보다 낮아지지 않고, 빈 Enter일 때만 움직이며 HOME으로 끝난다."""
    config = load_config()
    route = make_wave(config)
    heights = [frames(np.radians(q))[-1][2, 3] * 1000 for _, q in route]
    assert route[0] == route[-1] and min(heights) > 214 and min(heights[1:-1]) > 290
    out, asked = run(tmp_path, script=ERASE_SCRIPT.format(key=key))
    assert f'moved {not key} at 0' in out and asked.count('move 10') == (0 if key else len(route) - 1)


GUIDE_SCRIPT = '''
import sys
from pathlib import Path
from fake_robot import DRIVER, TOPICS
import assistant_grasp.guide as guide
config = {**guide.load_config(), 'driver': DRIVER, 'topics': TOPICS, 'gripper': {'host': '127.0.0.1', 'port': 1},
          'robot_host': None}
guide.load_config, guide.ROOT = lambda: config, Path(sys.argv[1])
guide.Guide.__init__.__defaults__ = (Path(sys.argv[1]),)
sys.argv = ['guide']
guide.main()
'''


def test_guide_leads_from_home_to_photos(tmp_path):
    """켜진 로봇을 찾아 HOME으로 가고, 장면을 바꾸며 찍고, 거절한 이동은 하지 않고, 화면 기록을 남긴다."""
    keys = '\n\nx\nn\n책장\ne\nno\n12\nl\nq\n'
    out, asked = run(tmp_path, 'away', script=GUIDE_SCRIPT, keys=keys)
    assert '이미 켜져 있어' in out and '모르는 명령' in out and '이 장면은 다 찍었습니다' in out and '1/6장' in out
    assert '장면 12/12' in out
    assert asked.count('move 10') == 1                          # HOME으로 한 번만 움직였다.
    shots = sorted((tmp_path / 'shots' / 'records').glob('*/*.json'))
    assert [json.loads(path.read_text())['note'] for path in shots] == ['', '책장']
    assert '전체 배치' in next((tmp_path / 'shots').rglob('guide.log')).read_text()


def test_guide_switches_hand_teaching(tmp_path):
    """직접교시를 켜면 수동 모드가 되고, 그 상태에서도 찍히며, 움직이기 전에 손을 뗐는지 묻고 자동으로 바꾼다."""
    out, asked = run(tmp_path, 'away', script=GUIDE_SCRIPT, keys='no\nd\n손으로 옮김\nh\nno\nh\n\n\nq\n')
    assert '직접교시를 켰습니다' in out and '그만뒀습니다' in out
    assert [line for line in asked if line] == ['mode 0', 'mode 1', 'move 10']
    assert len(list((tmp_path / 'shots' / 'records').glob('*/*.json'))) == 1


VIEW_SCRIPT = '''
import time, rclpy
from PyQt5.QtWidgets import QApplication
from fake_robot import TOPICS
from assistant_grasp.viewer import Viewer
rclpy.init()
node = rclpy.create_node('view_test')
app = QApplication([])
window = Viewer(node, TOPICS['color'])
window.show()
end = time.time() + 5
while window.pixmap is None and time.time() < end:
    app.processEvents()
print('size', window.pixmap.width(), window.pixmap.height(), window.status.text())
window.last -= 10
window.message = None
node.destroy_subscription(next(iter(node.subscriptions)))
app.processEvents()
window.tick()
print(window.status.text())
window.timer.stop()
node.destroy_node()
rclpy.shutdown()
'''


def test_viewer_shows_camera_and_warns(tmp_path, monkeypatch):
    """창에 카메라 영상이 나오고, 끊기면 알린다."""
    monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    out, _ = run(tmp_path, script=VIEW_SCRIPT)
    assert 'size 1280 720 1280×720' in out and '멈춰 있습니다' in out


def test_waiting_for_an_answer_keeps_watching(monkeypatch):
    """묻기 전에 눌린 키는 버리고, 기다리는 동안 연결을 살핀다."""
    keyboard, screen = pty.openpty()
    monkeypatch.setattr(sys, 'stdin', os.fdopen(screen, 'r'))
    os.write(keyboard, '미리 누름\n'.encode())
    time.sleep(.1)
    seen = []
    threading.Timer(2.5, lambda: os.write(keyboard, b'n\n')).start()
    assert ask('', lambda: seen.append(1)) == 'n' and seen


def test_link_problem():
    """이 PC 안의 주소는 이어진 것으로, 공유기를 거치는 주소는 랜선이 빠진 것으로 본다."""
    assert link_problem(None) == '' and link_problem('127.0.0.1') == ''
    assert link_problem('198.51.100.1')


def test_programs_report_failure_and_stop(tmp_path):
    """스스로 꺼진 프로그램은 이유를 알 수 있고, 켠 프로그램은 자식까지 꺼진다."""
    bad = Program('a', ['bash', '-c', 'echo 이유; exit 1'], tmp_path / 'a.log')
    good = Program('b', ['bash', '-c', 'sleep 300 & echo $!; wait'], tmp_path / 'b.log')
    bad.start()
    good.start()
    time.sleep(.5)
    assert bad.dead() and bad.last_lines() == ['이유'] and not good.dead()
    child = good.last_lines()[0]
    good.stop()
    state = Path(f'/proc/{child}/stat')
    assert not state.exists() or state.read_text().split()[2] == 'Z'


def test_failed_move_asks_to_stop_and_ends(tmp_path):
    """이동이 실패하면 정지를 요청하고 다음 자세로 가지 않는다."""
    out, asked = run(tmp_path, 'broken')
    assert 'refused' in out and [line for line in asked if line] == ['move 10', 'move 10', 'stop']
