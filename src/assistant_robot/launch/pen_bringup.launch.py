"""Team bringup with a single Modbus owner (the pen controller)."""
from pathlib import Path
import runpy

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch_ros.actions import Node


def generate_launch_description():
    launch_file = Path(get_package_share_directory('m0609_rg2_bringup'))/'launch/bringup.launch.py'
    original = runpy.run_path(str(launch_file))['generate_launch_description']()
    drivers = [a for a in original.entities if isinstance(a, Node)
               and a.node_package == 'onrobot_rg_control']
    if len(drivers) != 1 or drivers[0].node_executable != 'OnRobotRGControllerServer':
        raise RuntimeError('Unexpected RG2 bringup layout. Verify Modbus ownership.')
    return LaunchDescription([a for a in original.entities if a is not drivers[0]])
