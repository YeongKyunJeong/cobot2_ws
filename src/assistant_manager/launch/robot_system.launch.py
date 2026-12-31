"""학생 웹을 뺀 나머지(로봇, 카메라, 작업 관리자, AI, 음성, 채점, 관리자 앱)를 한 번에 켠다.

mode:=real이면 요청이 올 때 **실제 로봇이 움직인다.** 로봇 서버는 새 창에서 열린다.
움직이기 전에 Enter를 기다릴지는 robot_server.yaml의 real.ask가 정한다. 페이지 촬영은 언제나 기다리지 않는다.
Ctrl+C로 끄면 로봇 서버가 로봇을 멈추고 끝난 뒤에 드라이버를 끈다. 비상정지를 대신하지 않는다.
mode:=sim은 이 PC 안에서 모의 로봇만 켠다. 음성, 카메라, 채점은 켜지 않는다.
"""
import os
from pathlib import Path

from ament_index_python.packages import get_package_share_directory
from assistant_manager import start
from launch import LaunchDescription
from launch.actions import (DeclareLaunchArgument, GroupAction, IncludeLaunchDescription, LogInfo,
                            OpaqueFunction)
from launch.launch_description_sources import PythonLaunchDescriptionSource

ARGUMENTS = {
    'mode': ('real', 'real은 실제 로봇, sim은 모의 로봇'),
    'voice': ('true', '음성 노드(Docker)를 켤지 여부. sim에서는 켜지 않는다'),
    'web_pc': ('', "마이크와 스피커를 쓸 다른 PC. '사용자@주소'. 비우면 이 PC의 것을 쓴다"),
    'grade': ('true', '채점 노드와 페이지 촬영을 켤지 여부. 촬영은 Enter 없이 로봇이 움직인다'),
    'operator': ('true', '관리자 앱을 켤지 여부. 웹 서버가 다른 PC에 있으면 false')}
FLAGS = 'true', 'false'
GRADE_MODEL = 'hub/models--PaddlePaddle--PaddleOCR-VL-1.6'  # 채점 노드가 여는 모델. 실행 중에는 내려받지 않는다


def include(package, name, **arguments):
    """다른 launch 파일을 포함하는 구성을 반환한다. 넘긴 인자가 다른 launch 파일에 섞이지 않게 묶는다.

    이 파일의 인자 중 이름이 같은 voice, grade는 그대로 전달되므로 arguments에 항상 적는다.
    """
    path = f'{get_package_share_directory(package)}/launch/{name}'
    return GroupAction([IncludeLaunchDescription(
        PythonLaunchDescriptionSource(path), launch_arguments=arguments.items())])


def check_real(root, grade):
    """실제 로봇에 필요한 것이 없으면 고치는 방법을 알리고 시작하지 않는다."""
    if Path('~/cobot2_ws').expanduser().resolve() != root:
        raise RuntimeError(f'로봇 스크립트가 ~/cobot2_ws를 씁니다. 먼저 실행하세요: ln -s {root} ~/cobot2_ws')
    models = Path(os.environ.get('HF_HOME', '~/.cache/huggingface')).expanduser()
    lost = [str(path) for path in (root / '.venv-vlm/bin/python', models / GRADE_MODEL)
            if not path.exists()]
    if grade and lost:
        raise RuntimeError(f'채점에 필요한 {", ".join(lost)}이(가) 없습니다. assistant_ai README의 '
                           '"채점 환경 설치"를 먼저 하거나, 채점 없이 켜려면 grade:=false를 붙이세요.')


def open_system(context):
    """인자를 모두 검사한 뒤 띄울 구성을 반환한다."""
    mode = start.read_choice(context, 'mode', ('real', 'sim'))
    voice, grade, operator = (start.read_choice(context, name, FLAGS) == 'true'
                              for name in ('voice', 'grade', 'operator'))
    web_pc = context.launch_configurations['web_pc']
    root = start.find_workspace()
    start.enter(root)
    start.refuse_running(start.ROBOT)
    actions = start.network(mode)
    if operator:
        actions.append(start.part(root, 'operator', 'bash', 'src/assistant_hmi/run_operator.sh',
                                  kind='app'))
    if mode == 'sim':
        return [LogInfo(msg='모의 로봇입니다. 실제 로봇은 움직이지 않습니다.'), *actions, include(
            'assistant_manager', 'voice_robot.launch.py', robot_mode='sim', control_mode='vision',
            voice='false', grade='false')]
    check_real(root, grade)
    if grade and not voice:
        raise ValueError('채점은 물러나 달라고 말해야 하므로 voice:=true와 함께 써야 합니다. '
                         '음성 없이 켜려면 grade:=false도 붙이세요.')
    hmi = 'bash', 'scripts/hmi.bash'
    actions += [
        LogInfo(msg='실제 로봇에 연결합니다. 요청이 오면 로봇이 바로 움직일 수 있습니다.'),
        start.part(root, 'robot_driver', *hmi, 'robot', kind='last'),
        start.part(root, 'camera', *hmi, 'camera'),
        start.part(root, 'robot_server', *hmi, 'server', kind='window'),
        include('assistant_manager', 'voice_robot.launch.py', robot_mode='real',
                control_mode='vision', robot_server='false', ai='false',
                voice=str(voice).lower(), grade='false'),
        include('assistant_ai', 'ai.launch.py', voice='false', grade=str(grade).lower())]
    if voice:
        actions.append(start.part(root, 'voice', 'bash', 'scripts/cobot2-voice.sh', 'run',
                                  *filter(None, [web_pc])))
    if grade:
        actions.append(start.part(
            root, 'page_scan', 'bash', '-c',
            'source scripts/pen_env.bash && exec .venv/bin/python scripts/page_scan_wait.py'))
    return actions


def generate_launch_description():
    """실행 인자와 로봇 쪽 전체의 실행 구성을 반환한다."""
    return LaunchDescription([
        *(DeclareLaunchArgument(name, default_value=value, description=text)
          for name, (value, text) in ARGUMENTS.items()),
        OpaqueFunction(function=open_system)])
