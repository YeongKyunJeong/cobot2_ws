"""AI 노드를 config/ai.yaml 설정으로 /assistant 네임스페이스에 실행한다.

voice:=true를 주면 마이크·스피커·GPU를 쓰는 음성 노드도 함께 실행한다.
log_heard:=true를 더하면 음성 노드가 들은 말을 모두 글자로 로그에 남긴다. 시험할 때만 쓴다.
vision:=true를 주면 손목 카메라와 GPU를 쓰는 물건 찾기 노드도 함께 실행한다.
grade:=true를 주면 로봇이 찍은 페이지를 GPU로 읽고 채점하는 노드도 함께 실행한다. 문장으로 된 문제를 풀 때만 인쇄된 글을 OpenAI에 보낸다.
"""
from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.conditions import IfCondition
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue


def generate_launch_description():
    """ai_node와 선택한 경우 voice_node, vision_node, grade_node를 띄우는 실행 구성을 반환한다."""
    common = {'package': 'assistant_ai', 'namespace': 'assistant', 'output': 'screen',
              'parameters': [get_package_share_directory('assistant_ai') + '/config/ai.yaml']}
    return LaunchDescription([
        DeclareLaunchArgument('voice', default_value='false', description='음성 노드 실행 여부'),
        DeclareLaunchArgument('log_heard', default_value='false', description='들은 말을 모두 로그에 남길지 여부'),
        DeclareLaunchArgument('vision', default_value='false', description='물건 찾기 노드 실행 여부'),
        DeclareLaunchArgument('vision_python', default_value='.venv-vision/bin/python',
                              description='비전 라이브러리를 설치한 Python. 실행한 폴더 기준'),
        DeclareLaunchArgument('grade', default_value='false', description='페이지 채점 노드 실행 여부'),
        DeclareLaunchArgument('grade_python', default_value='.venv-vlm/bin/python',
                              description='글자를 읽는 라이브러리를 설치한 Python. 실행한 폴더 기준'),
        Node(executable='ai_node', name='ai_worker', **common),
        Node(executable='voice_node', name='input_adapter',
             condition=IfCondition(LaunchConfiguration('voice')), **{**common, 'parameters': [
                 *common['parameters'],
                 {'log_heard': ParameterValue(LaunchConfiguration('log_heard'), value_type=bool)}]}),
        Node(executable='vision_node', name='vision_worker',
             prefix=LaunchConfiguration('vision_python'),
             condition=IfCondition(LaunchConfiguration('vision')), **common),
        Node(executable='grade_node', name='grade_worker',
             prefix=LaunchConfiguration('grade_python'),
             additional_env={'HF_HUB_OFFLINE': '1'},
             condition=IfCondition(LaunchConfiguration('grade')), **common)])
