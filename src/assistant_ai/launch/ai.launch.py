"""AI 노드를 config/ai.yaml 설정으로 /assistant 네임스페이스에 실행한다."""
from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch_ros.actions import Node


def generate_launch_description():
    """ai_node 하나를 띄우는 실행 구성을 반환한다."""
    config = get_package_share_directory('assistant_ai') + '/config/ai.yaml'
    return LaunchDescription([Node(
        package='assistant_ai', executable='ai_node', name='ai_worker',
        namespace='assistant', parameters=[config], output='screen')])
