"""HMI 없이 음성·텍스트 요청으로 로봇이 물건을 옮기게 하는 전체 구성을 실행한다.

작업 관리자, AI 노드, 로봇 서버를 /assistant 네임스페이스에 띄운다. 다른 곳에서 이미 실행 중인
AI와 로봇 서버는 ai:=false, robot_server:=false로 뺀다. 설정이 잘못되면 아무 노드도 띄우지 않는다.
"""
from ament_index_python.packages import get_package_share_directory
from assistant_robot.robot_modes import choose_modes, load_settings
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, IncludeLaunchDescription, OpaqueFunction
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue

ARGUMENTS = {
    'robot_mode': ('sim', 'off는 로봇 없이 해석만, sim은 모의 로봇, real은 실제 로봇'),
    'control_mode': ('', 'vision 또는 grasp. 비우면 robot_server.yaml의 값'),
    'voice': ('false', '음성 노드로 듣고 말할지 여부'),
    'grade': ('false', '이 PC에서 페이지 채점 노드를 띄울지 여부. ai:=true, voice:=true와 함께 쓴다'),
    'ai': ('true', '이 PC에서 AI 노드를 띄울지 여부. Docker 등에서 이미 실행 중이면 false'),
    'robot_server': ('true', '이 PC에서 로봇 서버를 띄울지 여부. 로봇 PC에서 실행 중이면 false')}


def include(package, name, **arguments):
    """다른 패키지의 launch 파일을 인자와 함께 포함하는 구성을 반환한다."""
    path = f'{get_package_share_directory(package)}/launch/{name}'
    return IncludeLaunchDescription(
        PythonLaunchDescriptionSource(path), launch_arguments=arguments.items())


def start(context):
    """인자를 모두 검사한 뒤 띄울 구성을 반환한다."""
    values = {name: LaunchConfiguration(name).perform(context) for name in ARGUMENTS}
    for name in ('voice', 'grade', 'ai', 'robot_server'):
        if values[name] not in ('true', 'false'):
            raise ValueError(f'{name}는 true 또는 false여야 합니다. 받은 값: "{values[name]}"')
    if values['grade'] == 'true' and 'false' in (values['ai'], values['voice']):
        raise ValueError('grade:=true는 ai:=true, voice:=true와 함께 써야 합니다.')
    robot_mode = values['robot_mode']
    control_mode = choose_modes(robot_mode, values['control_mode'], load_settings(
        get_package_share_directory('assistant_robot')))
    actions = [Node(
        package='assistant_manager', executable='task_manager', name='task_manager',
        namespace='assistant', output='screen', parameters=[
            get_package_share_directory('assistant_manager') + '/config/manager.yaml', {
                'use_mock': False, 'use_hybrid': False, 'use_book_test': False,
                'use_speak': values['voice'] == 'true',
                'robot_mode': ParameterValue(robot_mode, value_type=str)}])]
    if values['ai'] == 'true':
        actions.append(include('assistant_ai', 'ai.launch.py', voice=values['voice'],
                               grade=values['grade']))
    if values['robot_server'] == 'true':
        actions.append(include('assistant_robot', 'robot_server.launch.py',
                               robot_mode=robot_mode, control_mode=control_mode))
    return actions


def generate_launch_description():
    """실행 인자와 전체 실행 구성을 반환한다."""
    return LaunchDescription([
        *(DeclareLaunchArgument(name, default_value=default, description=text)
          for name, (default, text) in ARGUMENTS.items()),
        OpaqueFunction(function=start)])
