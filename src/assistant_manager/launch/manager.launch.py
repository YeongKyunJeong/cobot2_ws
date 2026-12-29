"""작업 관리자를 config/manager.yaml 설정으로 /assistant 네임스페이스에 실행한다.

mock:=true는 모든 단계를 YAML의 모의 결과로 진행한다. hybrid:=true는 해석과 풀이를 AI 노드에
요청하고 관측과 판서만 모의로 진행한다. speak:=true를 더하면 질문을 음성으로도 읽게 한다.
book_test:=true를 더하면 시험용 관측·로봇 서버를 함께 띄워 물품 준비·정리를 모의로 진행한다.
"""
from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.conditions import IfCondition
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue


def generate_launch_description():
    """task_manager와, 교재 시험이면 시험용 서버까지 띄우는 실행 구성을 반환한다."""
    folder = get_package_share_directory('assistant_manager') + '/config/'
    config = folder + 'manager.yaml'
    modes = {'mock': '모든 단계를 모의로 진행할지 여부',
             'hybrid': '해석과 풀이를 AI 노드에 요청할지 여부',
             'speak': 'hybrid에서 질문을 음성으로도 읽게 할지 여부',
             'book_test': '물품 준비·정리를 시험용 관측·로봇 서버로 진행할지 여부'}
    return LaunchDescription([
        *(DeclareLaunchArgument(name, default_value='false', choices=['true', 'false'],
                                description=text) for name, text in modes.items()),
        Node(package='assistant_manager', executable='book_test', name='book_test',
             namespace='assistant', parameters=[config, folder + 'book_test.yaml'],
             condition=IfCondition(LaunchConfiguration('book_test')), output='screen'),
        Node(package='assistant_manager', executable='task_manager', name='task_manager',
             namespace='assistant', parameters=[config, {
                 'use_' + name: ParameterValue(LaunchConfiguration(name), value_type=bool)
                 for name in modes}],
             output='screen')])
