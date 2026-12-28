"""작업 관리자를 config/manager.yaml 설정으로 /assistant 네임스페이스에 실행한다.

mock:=true를 주면 장비와 AI 없이 YAML의 모의 결과로 작업을 진행한다.
"""
from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue


def generate_launch_description():
    """task_manager 하나를 띄우는 실행 구성을 반환한다."""
    config = get_package_share_directory('assistant_manager') + '/config/manager.yaml'
    use_mock = ParameterValue(LaunchConfiguration('mock'), value_type=bool)
    return LaunchDescription([
        DeclareLaunchArgument('mock', default_value='false', choices=['true', 'false'],
                              description='모의 결과로 작업을 진행할지 여부'),
        Node(package='assistant_manager', executable='task_manager', name='task_manager',
             namespace='assistant', parameters=[config, {'use_mock': use_mock}],
             output='screen')])
