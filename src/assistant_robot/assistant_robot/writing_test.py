"""Standalone ROS 2 virtual pen. No device clients, commands or TF."""
from pathlib import Path
import yaml
from ament_index_python.packages import get_package_share_directory
from .pick_plan import inspect_plan
import json
import math
import time

import rclpy
from rclpy.node import Node
from std_msgs.msg import String
from .writing_planner import plan

PREFIX = '/assistant/test/'
# Screen coordinates only, not Base or joint positions.
HOME = (260, 45, 70)
HOLDER = (260, 120, 0)
APPROACH = (*HOLDER[:2], HOME[2])
ABOVE = (260, 120, 50)


def sequence(text):
    if len(text) > 100:
        raise ValueError('OUT_OF_BOARD')
    strokes = plan(text.split('\n'))
    # Local mock workspace, writing area [30,210] x [30,150] mm.
    paths = [[(30+(x-15)*5/6, 30+(y-15)*5/6, 0)
              for x, y in stroke] for stroke in strokes]
    if any(x > 210 or y > 150 for line in paths for x, y, _ in line):
        raise ValueError('OUT_OF_BOARD')
    moves = [('OPEN', HOME), ('APPROACH', APPROACH), ('DESCEND', HOLDER),
             ('GRIP', HOLDER), ('MOCK_GRIP_CHECK', HOLDER), ('LIFT', ABOVE),
             # A stage label only. Do not interpolate a fictional movej path.
             ('MOVEJ_PLACEHOLDER', ABOVE)]
    for line in paths:
        x, y, _ = line[0]
        moves.extend([('TRAVEL', (x, y, 50)), ('DOWN', line[0])])
        moves.extend(('WRITE', p) for p in line[1:])
        x, y, _ = line[-1]
        moves.append(('UP', (x, y, 50)))
    moves.extend([('RETURN', APPROACH), ('LOWER', HOLDER),
                  ('RELEASE', HOLDER), ('CLEAR', APPROACH), ('HOME', HOME)])
    return moves


def interpolate(start, end, fraction):
    t = min(1., max(0., fraction))
    s = t*t*(3-2*t)
    return tuple(a+(b-a)*s for a, b in zip(start, end))


class Simulator(Node):
    def __init__(self):
        super().__init__('writing_test')
        config = Path(get_package_share_directory('assistant_robot'))/'config/pick_plan.yaml'
        targets = inspect_plan(yaml.safe_load(config.read_text()))
        self.get_logger().info('OFFLINE BASE TARGETS ONLY: '+json.dumps(targets))
        self.status = self.create_publisher(String, PREFIX+'status', 10)
        self.frames = self.create_publisher(String, PREFIX+'frame', 1)
        self.create_subscription(String, PREFIX+'write', self.receive, 1)
        self.create_subscription(String, PREFIX+'cancel', self.cancel, 1)
        self.moves = []
        self.pos = HOME
        self.grip = False
        self.gui = None
        if self.declare_parameter('gui', False).value:
            import tkinter as tk
            self.gui = tk.Tk()
            self.gui.title('두산냥이 | 가상 판서 · 실기 연결 없음')
            self.gui.protocol('WM_DELETE_WINDOW', self.close)
            self.canvas = tk.Canvas(self.gui, width=900, height=600, bg='#edf4f3')
            self.canvas.pack()
            self.canvas.create_rectangle(36, 36, 690, 540, fill='white')
            self.canvas.create_rectangle(90, 90, 630, 450, dash=(5, 5), outline='#109580')
            self.canvas.create_text(350, 500, text='아래쪽 사용 제한  ·  P2', fill='#a15133')
            self.canvas.create_oval(755, 335, 805, 385, fill='#ffd691')
            self.canvas.create_text(780, 410, text='펜 거치대')
            self.render('IDLE', HOME)
        self.create_timer(.025, self.tick)
        self.notify('IDLE')

    def close(self):
        self.gui.destroy()
        self.gui = None
        rclpy.try_shutdown()

    def notify(self, stage):
        self.get_logger().info('SIM ONLY | '+stage)
        self.status.publish(String(data=stage))

    def receive(self, msg):
        if self.moves:
            self.notify('BUSY')
            return
        try:
            self.moves = sequence(msg.data)
        except ValueError as exc:
            self.notify(str(exc))
            return
        if self.gui:
            self.canvas.delete('ink')
        self.begin()

    def begin(self):
        stage, target = self.moves[0]
        self.origin = self.pos
        self.start = time.monotonic()
        self.duration = max(.12, math.dist(self.pos, target)/330)
        if stage in ('GRIP', 'RELEASE'):
            self.grip = stage == 'GRIP'
            self.duration = .4
        self.notify(stage)

    def cancel(self, msg):
        if self.moves and msg.data == 'CANCEL':
            self.moves.clear()
            self.pos, self.grip = HOME, False
            self.render('CANCELED', HOME)
            self.notify('CANCELED')

    def render(self, stage, prev):
        x, y, z = self.pos
        self.frames.publish(String(data=json.dumps(dict(
            simulation=True, stage=stage, xyz_mm=self.pos, grip=self.grip))))
        if not self.gui:
            return
        c = self.canvas
        c.delete('pointer')
        if stage == 'WRITE':
            c.create_line(prev[0]*3, prev[1]*3, x*3, y*3, width=4,
                          fill='#164c59', tags='ink', capstyle='round')
        c.create_oval(x*3-8, y*3-8, x*3+8, y*3+8, tags='pointer',
                      fill='#ea7235' if self.grip else '#109580')
        c.create_text(450, 570, tags='pointer', font=('Sans', 14),
                      text=f'SIM ONLY     {stage}      Z {z:.1f} mm    RG2 {"CLOSED" if self.grip else "OPEN"}')

    def tick(self):
        if self.gui:
            self.gui.update()
        if not self.moves or not rclpy.ok():
            return
        stage, target = self.moves[0]
        t = (time.monotonic()-self.start)/self.duration
        prev = self.pos
        self.pos = interpolate(self.origin, target, t)
        self.render(stage, prev)
        if t >= 1:
            self.moves.pop(0)
            if self.moves:
                self.begin()
            else:
                self.render('DONE', self.pos)
                self.notify('DONE')


def main():
    rclpy.init()
    node = Simulator()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        rclpy.try_shutdown()
