"""팀의 bringup에서 RViz 창과 RG2 노드를 빼고 켠다.

RViz 대신 관리자 앱의 카메라 화면을 쓴다. RG2에는 한 프로그램만 연결할 수 있는데 모드 1과 모드 2가 직접
연결하므로, 로봇 담당의 pen_bringup.launch.py와 같이 RG2 노드를 뺀다.
"""
import runpy

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch_ros.actions import Node

SKIPPED = ('rviz2', 'onrobot_rg_control')


def generate_launch_description():
    """팀의 실행 구성에서 SKIPPED의 노드만 뺀 구성을 반환한다."""
    folder = get_package_share_directory('m0609_rg2_bringup')
    team = runpy.run_path(folder + '/launch/bringup.launch.py')['generate_launch_description']()
    return LaunchDescription([action for action in team.entities
                              if not (isinstance(action, Node) and action.node_package in SKIPPED)])
