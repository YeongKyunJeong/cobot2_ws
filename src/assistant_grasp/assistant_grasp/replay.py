"""Gazebo에서 시험한 동작을 창으로 다시 본다. 실제 로봇과 ROS에는 접근하지 않는다.

사용: ./run.sh sim eraser | board_eraser | pen | book, 뒤에 back을 붙이면 정리하는 동작이다.
계획과 시험을 먼저 계산한 뒤 결과를 재생한다. 창을 닫거나 Ctrl+C를 누르면 끝난다.
"""
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path


from .choose import load_scene
from .mission import simple
from .stage import play, verdict

TASKS = {('eraser', 0): ('eraser_tray', 'desk_eraser'), ('eraser', 1): ('desk_eraser', 'eraser_tray'),
         ('board_eraser', 0): ('board_eraser_home', 'board_start'), ('board_eraser', 1): ('board_start', 'board_eraser_home'),
         ('pen', 0): ('cup_pen', 'desk_pen'), ('pen', 1): ('desk_pen', 'cup_drop')}


def plan(name, back):
    """물건 이름과 정리인지에 맞는 동작을 계산한다."""
    if name == 'book':
        from .book_task import prepare, tidy
        return (tidy if back else prepare)()
    return simple(*TASKS[name, back])


def camera():
    """Gazebo의 기본 창 설정에서 보는 자리만 책상 쪽으로 바꾼 파일을 만든다."""
    found = [path for root in os.environ.get('AMENT_PREFIX_PATH', '/opt/ros/jazzy').split(':')
             for path in Path(root).glob('opt/gz_sim_vendor/share/gz/gz-sim8/gui/gui.config')]
    text = re.sub('<camera_pose>.*?</camera_pose>', '<camera_pose>1.7 -1.5 1.1 0 0.5 2.35</camera_pose>', found[0].read_text())
    file = Path(tempfile.gettempdir()) / f'grasp_view_{os.getpid()}.config'
    file.write_text(text)
    return str(file)


def main():
    """계획, 시험, 재생을 차례로 한다."""
    name = sys.argv[1] if len(sys.argv) > 1 else ''
    if name not in ('eraser', 'board_eraser', 'pen', 'book'):
        sys.exit(__doc__)
    back = int('back' in sys.argv[2:])
    print('잡는 방법과 길을 계산합니다...', flush=True)
    mission, config = plan(name, back), load_scene()
    if name == 'book':
        config['boxes'].pop('desk_book')                             # 옮기는 책이 바로 그 책이다.
    print('화면 없이 한 번 시험합니다...', flush=True)
    good, reason, *_ = verdict(mission, config, play((mission, config, 0, None)))
    print(f'시험 결과: {reason}. 창을 엽니다. 끝내려면 창을 닫으세요.', flush=True)
    os.environ.update(GZ_PARTITION=f'grasp_view_{os.getpid()}', GZ_IP='127.0.0.1')
    view = camera()
    # 같은 시험을 실제 시간 속도로 한 번 더 돌리면서 창에 보여 준다.
    window = subprocess.Popen(['gz', 'sim', '-g', '--gui-config', view], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        play((mission, config, 0, None), window)
        window.wait()
    except KeyboardInterrupt:
        pass
    finally:
        window.terminate()
        Path(view).unlink(missing_ok=True)


if __name__ == '__main__':
    main()
