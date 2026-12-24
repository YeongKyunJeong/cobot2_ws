"""Run the existing pen CLI in its own ROS context, one request at a time."""
import os
from pathlib import Path
import subprocess
import threading
import yaml
from std_srvs.srv import Trigger

import rclpy
from ament_index_python.packages import get_package_prefix
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import MultiThreadedExecutor, ExternalShutdownException
from assistant_interfaces.srv import PenCommand
from .pen_path import POINTS
from .pen_real import STAGES


def arguments(req):
    if req.command in ('check', 'camera', 'grip_status', 'open_grip', *STAGES) and not req.point and not req.lines:
        return ['--'+req.command]
    if req.command == 'record' and req.point in POINTS and not req.lines:
        return ['--record', req.point]
    if req.command in ('plan', 'preflight', 'air', 'write', 'air_pen', 'write_pen') and not req.point and req.lines:
        return ['--'+req.command, '--', *req.lines]
    raise ValueError('check | record + point | plan/air/write + lines')


TRIGGERS = {**{key: key for key in STAGES}, 'check': 'check', 'grip_status': 'grip_status', 'open_grip': 'open_grip',
            'check_camera': 'camera', 'check_write': 'preflight',
            'air_pen': 'air_pen', 'write_pen': 'write_pen',
            'plan_write': 'plan', 'air_write': 'air', 'write': 'write'}


def from_file(command):
    lines = []
    if command in ('plan', 'preflight', 'air', 'write', 'air_pen', 'write_pen'):
        path = Path('scripts/board_lines.yaml')
        if not path.is_file():
            path = Path('src/assistant_robot/config/cycle_example.yaml')
        cfg = yaml.safe_load(path.read_text())
        lines = cfg.get('board_lines') if isinstance(cfg, dict) else None
        if not isinstance(lines, list) or not lines or not all(
                isinstance(s, str) and s.strip() and s.splitlines() == [s] for s in lines):
            raise ValueError('invalid board_lines')
    return PenCommand.Request(command=command, lines=lines)


class Server:
    def __init__(self):
        self.lock = threading.Lock()
        self.program = Path(get_package_prefix('assistant_robot'))/'lib/assistant_robot/pen_real'

    def trigger(self, command):
        def callback(request, response):
            try:
                return self.handle(from_file(command), response)
            except (ValueError, OSError, yaml.YAMLError) as error:
                response.message = str(error)
                return response
        return callback

    def handle(self, req, res):
        if not self.lock.acquire(blocking=False):
            res.message = 'BUSY'
            return res
        try:
            result = subprocess.run([str(self.program), *arguments(req)],
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    text=True, stdin=subprocess.DEVNULL)
            res.success = result.returncode == 0
            res.message = result.stdout.strip() or f'exit {result.returncode}'
        except (ValueError, OSError) as exc:
            res.message = str(exc)
        finally:
            self.lock.release()
        return res


def main():
    if os.getenv('ROS_DOMAIN_ID') != '50' or not Path('src/assistant_robot/config/pen_real.yaml').exists():
        raise SystemExit('Run from ~/cobot2_ws with ROS_DOMAIN_ID=50')
    rclpy.init()
    node = rclpy.create_node('pen_server')
    server = Server()
    node.create_service(PenCommand, '/assistant/pen', server.handle,
                        callback_group=ReentrantCallbackGroup())
    for name, command in TRIGGERS.items():
        node.create_service(Trigger, '/pen_server/'+name, server.trigger(command),
                            callback_group=ReentrantCallbackGroup())
    executor = MultiThreadedExecutor(num_threads=3)
    executor.add_node(node)
    node.get_logger().info('/assistant/pen ready')
    try:
        executor.spin()
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        executor.shutdown()
        node.destroy_node()
        rclpy.try_shutdown()
