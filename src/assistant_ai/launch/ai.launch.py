"""AI 노드를 config/ai.yaml 설정으로 /assistant 네임스페이스에 실행한다.

voice:=true를 주면 마이크·스피커·GPU를 쓰는 음성 노드도 함께 실행한다.
"""
from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.conditions import IfCondition
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node


def generate_launch_description():
    """ai_node와 선택한 경우 voice_node를 띄우는 실행 구성을 반환한다."""
    common = {'package': 'assistant_ai', 'namespace': 'assistant', 'output': 'screen',
              'parameters': [get_package_share_directory('assistant_ai') + '/config/ai.yaml']}
    return LaunchDescription([
        DeclareLaunchArgument('voice', default_value='false', description='음성 노드 실행 여부'),
        Node(executable='ai_node', name='ai_worker', **common),
        Node(executable='voice_node', name='input_adapter',
             condition=IfCondition(LaunchConfiguration('voice')), **common)])
