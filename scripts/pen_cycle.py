#!/usr/bin/env python3
"""Read the team's board_lines YAML. Default to an offline plan."""
import argparse
from pathlib import Path
import subprocess
import yaml

parser = argparse.ArgumentParser()
parser.add_argument('mode', nargs='?', default='plan', choices=['plan', 'air', 'write'])
team = Path('scripts/board_lines.yaml')
example = Path('src/assistant_robot/config/cycle_example.yaml')
parser.add_argument('--file', type=Path, default=team if team.exists() else example)
args = parser.parse_args()
if not args.file.is_file():
    parser.error('missing board lines file')
content = args.file.read_text()
lines = yaml.safe_load(content)['board_lines']
if not isinstance(lines, list) or not lines or not all(isinstance(x, str) and x.strip()
                                                       and x.splitlines() == [x] for x in lines):
    parser.error('invalid board_lines')
if args.mode == 'plan':
    raise SystemExit(subprocess.call(['ros2', 'run', 'assistant_robot', 'pen_real', '--plan', '--', *lines]))
import os
if os.getenv('ROS_DOMAIN_ID') != '50':
    parser.error('ROS_DOMAIN_ID=50 required')
import rclpy
from assistant_interfaces.srv import PenCommand

rclpy.init(args=[])
node = rclpy.create_node('pen_cycle_client')
try:
    client = node.create_client(PenCommand, '/assistant/pen')
    if not client.wait_for_service(timeout_sec=5) or node.count_services('/assistant/pen') != 1:
        parser.error('expected one /assistant/pen server')
    future = client.call_async(PenCommand.Request(command=args.mode, lines=lines))
    rclpy.spin_until_future_complete(node, future)
    result = future.result()
    print(result.message)
    raise SystemExit(0 if result.success else 1)
finally:
    node.destroy_node()
    rclpy.try_shutdown()
