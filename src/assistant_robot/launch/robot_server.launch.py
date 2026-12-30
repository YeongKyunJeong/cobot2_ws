"""로봇 액션 서버를 /assistant 네임스페이스에 실행한다.

robot_mode:=sim은 모의 실행부, real은 실기 실행부를 쓰고 off는 서버를 띄우지 않는다.
control_mode:=vision 또는 grasp로 제어 방식을 고른다. 설정이 잘못되면 노드를 띄우기 전에 멈춘다.
"""
from ament_index_python.packages import get_package_share_directory
from assistant_robot.robot_modes import choose_modes, load_settings
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, OpaqueFunction
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue


def start(context):
    """인자를 검사한 뒤 띄울 노드 목록을 반환한다."""
    folder = get_package_share_directory('assistant_robot')
    robot_mode, control_mode = (LaunchConfiguration(name).perform(context)
                                for name in ('robot_mode', 'control_mode'))
    control_mode = choose_modes(robot_mode, control_mode, load_settings(folder))
    if robot_mode == 'off':
        return []
    return [Node(package='assistant_robot', executable='robot_server', name='robot_server',
                 namespace='assistant', output='screen',
                 parameters=[folder + '/config/robot_server.yaml',
                             {
                                 'robot_mode': ParameterValue(robot_mode, value_type=str),
                                 'control_mode': ParameterValue(control_mode, value_type=str)}])]


def generate_launch_description():
    """실행 인자와 로봇 서버의 실행 구성을 반환한다."""
    return LaunchDescription([
        DeclareLaunchArgument('robot_mode', default_value='sim', description='off, sim, real'),
        DeclareLaunchArgument('control_mode', default_value='',
                              description='vision 또는 grasp. 비우면 robot_server.yaml의 값'),
        OpaqueFunction(function=start)])
