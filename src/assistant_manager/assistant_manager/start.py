"""student_web.launch.py와 robot_system.launch.py가 함께 쓰는 통신 설정과 시작 전 검사. 노드가 아니다."""
import os
import subprocess
from pathlib import Path

from launch.actions import ExecuteProcess, SetEnvironmentVariable, UnsetEnvironmentVariable

# mode: (도메인, 탐색 범위). 터미널의 설정이 달라 서로 못 찾는 일을 막으려고 launch가 직접 정한다
NETWORKS = {'real': ('50', 'SUBNET'), 'sim': ('52', 'LOCALHOST')}
# PC 안에서만 통신하게 하거나 다른 통신 방식을 고르는 설정. 남아 있으면 프로그램끼리 보이지 않을 수 있다
CLEARED = ('CYCLONEDDS_URI', 'ROS_LOCALHOST_ONLY', 'ROS_DISCOVERY_SERVER', 'ROS_SUPER_CLIENT')
# 이미 켜져 있는지 찾는 이름. {화면에 보일 이름: pgrep 표현식}
WEB = {'웹 서버': r'assistant_hmi\.server'}
ROBOT = {'로봇 드라이버': r'ros2_control_node.*/dsr01', '카메라': 'realsense2_camera_node',
         '로봇 서버': 'assistant_robot/robot_server ', '작업 관리자': 'assistant_manager/task_manager ',
         'AI 노드': 'assistant_ai/ai_node ', '채점 노드': 'assistant_ai/grade_node ', '음성': '--name cobot2-voice ',
         '페이지 촬영': r'scripts/page_scan_wait\.py'}


def find_workspace():
    """이 파일이 들어 있는 작업공간(cobot2_ws)의 경로를 반환한다. install에서 실행해도 찾는다."""
    for folder in Path(__file__).resolve().parents:
        if (folder / 'scripts/run_part.bash').is_file():
            return folder
    raise RuntimeError('scripts/run_part.bash가 있는 작업공간을 찾지 못했습니다.')


def read_choice(context, name, choices):
    """launch 인자를 읽고 choices에 있는 값인지 확인해 반환한다."""
    value = context.launch_configurations[name]
    if value not in choices:
        raise ValueError(f'{name}는 {", ".join(choices)} 중 하나여야 합니다. 받은 값: "{value}"')
    return value


def refuse_running(programs):
    """이미 켜진 프로그램이 있으면 이름을 알리고 시작하지 않는다. 설정이 다른 것과 섞이거나 두 번 켜지 않게 한다."""
    found = [name for name, pattern in programs.items()
             if subprocess.run(['pgrep', '-f', '--', pattern], capture_output=True).returncode == 0]
    if found:
        raise RuntimeError(f'이미 켜져 있습니다: {", ".join(found)}. 먼저 끄고 다시 실행하세요.')


def network(mode):
    """mode에 맞는 ROS 통신 설정을 launch 동작의 목록으로 반환한다."""
    domain, discovery = NETWORKS[mode]
    values = {'ROS_DOMAIN_ID': domain, 'ROS_AUTOMATIC_DISCOVERY_RANGE': discovery,
              'RMW_IMPLEMENTATION': 'rmw_cyclonedds_cpp'}
    return [*map(UnsetEnvironmentVariable, CLEARED),
            *(SetEnvironmentVariable(name, value) for name, value in values.items())]


def part(root, name, *command, kind='plain'):
    """scripts/run_part.bash로 프로그램 하나를 켜는 동작을 반환한다. kind는 그 파일의 설명을 본다."""
    return ExecuteProcess(
        cmd=['bash', str(root / 'scripts/run_part.bash'), kind, *map(str, command)],
        name=name, cwd=str(root), output='screen', additional_env={'PYTHONUNBUFFERED': '1'},
        sigterm_timeout='60', sigkill_timeout='15')  # 로봇 프로그램이 멈출 시간을 준다


def enter(root):
    """작업공간으로 옮긴다. 사진 폴더처럼 실행한 폴더를 기준으로 읽는 설정이 있다."""
    os.chdir(root)
