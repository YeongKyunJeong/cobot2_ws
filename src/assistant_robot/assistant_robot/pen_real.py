"""Explicit operator CLI for the M0609 and one dedicated RG2."""
import argparse
import fcntl
import logging
import sys
import os
from pathlib import Path
import time

import numpy as np
import rclpy
from rclpy.signals import SignalHandlerOptions
import yaml
from dsr_msgs2 import srv
from .pen_board import Board, segment_distance
from .pen_path import POINTS, angle, generate, pickup_top, require, vector

LOG = logging.getLogger('pen_cycle')
BASE = '/dsr01/dsr_controller2/'


class Arm:
    def __init__(self, node):
        self.node = node
        self.clients = {}

    def call(self, name, kind, **args):
        if name not in self.clients:
            self.clients[name] = self.node.create_client(kind, BASE+name)
        client = self.clients[name]
        require(client.wait_for_service(timeout_sec=4), 'unavailable: '+name)
        require(self.node.count_services(BASE+name) == 1, 'ambiguous: '+name)
        request = kind.Request(**args)
        if kind in (srv.MoveJoint, srv.MoveLine, srv.MoveStop):
            LOG.info('dispatch %s', name)
        f = client.call_async(request)
        rclpy.spin_until_future_complete(self.node, f, timeout_sec=70 if kind in (srv.MoveLine, srv.MoveJoint) else 4)
        require(f.done() and f.result().success, 'failed/timeout: '+name)
        return f.result()

    def pose(self):
        result = self.call('aux_control/get_current_posx', srv.GetCurrentPosx, ref=0)
        return vector(result.task_pos_info[0].data[:6], 6)

    def ready(self, tcp):
        require(self.call('system/get_robot_system', srv.GetRobotSystem).robot_system == 0,
                'not real')
        require(self.call('system/get_robot_state', srv.GetRobotState).robot_state == 1,
                'not standby')
        require(self.call('tcp/get_current_tcp', srv.GetCurrentTcp).info == tcp, 'TCP mismatch')

    def check_pose(self, target):
        now = self.pose()
        require(np.linalg.norm(now[:3]-target[:3]) < .5 and angle(now, target) < .3,
                'unexpected TCP pose')

    def check_home(self, home):
        joints = self.call('aux_control/get_current_posj', srv.GetCurrentPosj).pos
        require(np.max(abs(vector(joints, 6)-vector(home['home_joints_deg'], 6))) < .5,
                'not at HOME')
        self.check_pose(vector(home['home_tcp_base_mm_deg'], 6))

    def check_joints(self, target):
        q = self.call('aux_control/get_current_posj', srv.GetCurrentPosj).pos
        require(np.max(abs(vector(q, 6)-target)) < .5, 'unexpected joint configuration')

    def joint(self, joints, target):
        self.motion('motion/move_joint', srv.MoveJoint, pos=joints.tolist(),
                    vel=5., acc=10., mode=0, sync_type=0)
        self.check_joints(joints)
        self.check_pose(target)

    def line(self, target, slow):
        self.motion('motion/move_line', srv.MoveLine, pos=target.tolist(),
                    vel=[5. if slow else 15., 5.], acc=[20., 10.],
                    ref=0, mode=0, sync_type=0)
        self.check_pose(target)

    def motion(self, name, kind, **kwargs):
        try:
            self.call(name, kind, **kwargs)
        except BaseException:
            try:
                self.call('motion/move_stop', srv.MoveStop, stop_mode=1)
            except BaseException:
                print('STOP 응답 없음. 현장 정지 상태 확인 필요')
            raise


class RG2:
    # OnRobot RG2: status is a bit field in 268, offset width is 275.
    def __init__(self, node, cfg):
        from pymodbus.client import ModbusTcpClient
        self.node, self.cfg = node, cfg
        self.client = ModbusTcpClient('192.168.1.1', port=502, retries=0, timeout=1)
        require(self.client.connect(), 'RG2 192.168.1.1:502 연결 실패')

    def read(self):
        result = self.client.read_holding_registers(address=258, count=18, slave=65)
        require(not result.isError() and len(result.registers) == 18, 'RG2 read failed')
        r = result.registers
        status = r[10]
        require(not status & ~3, f'RG2 safety/status error: {status:#x}')
        require(r[17] <= 1100, 'RG2 invalid width')
        return status & 1, (status >> 1) & 1, r[17]/10

    def verify(self, held, initial=False):
        busy, grip, width = self.read()
        require(not busy, 'RG2 busy')
        require(grip == int(held), f'RG2 grip signal {grip}, expected {int(held)}')
        if not initial:
            require(self.matches(held, width), 'RG2 width mismatch')

    def matches(self, held, actual):
        expected = self.cfg.get('held_mm') if held else self.cfg['open_mm']
        if held and expected is None:
            # No calibrated pen width: rely on the grip bit in verify().
            return True
        return abs(actual-expected) <= 1

    def command(self, held, *, close_only=False):
        require(not self.node.count_services('/onrobot/sendCommand'), 'RG2 driver conflict')
        width = self.cfg['close_mm' if held else 'open_mm']
        force = self.cfg['force_n'] if held else self.cfg.get('open_force_n', 20.)
        require(3 <= force <= 40 and 0 <= width <= 110, 'invalid RG2 command')
        values = [round(force*10), round(width*10), 16]
        result = self.client.write_registers(address=0, values=values, slave=65)
        require(not result.isError(), 'RG2 write failed')
        moved = False
        idle = 0
        for _ in range(50):
            time.sleep(.1)
            busy, grip, actual = self.read()
            if held and close_only:
                moved = moved or bool(busy) or actual < self.cfg['open_mm']-1
                idle = idle+1 if moved and not busy else 0
                if idle >= 3:
                    return
                continue
            if not busy and grip == int(held):
                if self.matches(held, actual):
                    time.sleep(.2)
                    self.verify(held)
                    return
        if close_only:
            raise RuntimeError('RG2 closing motion not confirmed')
        raise RuntimeError('RG2 grip/release not confirmed')


RECOVERY = ('release_at_pick', 'retract_empty', 'home_empty')
STAGES = (*RECOVERY, 'go_pen', 'grip_pen', 'place_pen', 'check_pick', 'pick_pen', 'lift_pen', 'return_pen')


def pickup_joints(arm, cfg, home):
    """Check the saved HOME branch, sampled MoveJ sweep and pickup column."""
    require(cfg['tcp'] == home['tcp_name'], 'HOME TCP mismatch')
    start = vector(home['home_tcp_base_mm_deg'], 6)
    q0 = vector(home['home_joints_deg'], 6)
    pick = vector(cfg['pick'], 6)
    top = pickup_top(cfg)
    p2 = vector(cfg['p2'], 6)[:3]
    radius = float(cfg['p2_path_radius_mm'])
    require(radius >= 60 and .5 <= cfg.get('pick_wait_s', 2.) <= 10, 'invalid pickup config')
    require(0 <= cfg['close_mm'] < cfg['open_mm']-3 <= 107 and
            3 <= cfg['force_n'] <= 40 and 3 <= cfg.get('open_force_n', 20) <= 40,
            'invalid gripper config')
    q1 = vector(arm.call('motion/ikin', srv.Ikin, pos=top.tolist(),
                         sol_space=home['solution_space'], ref=0).conv_posj, 6)
    delta = max(abs(q1-q0))
    require(delta <= 90, 'unexpected IK branch')
    previous = start
    for q in np.linspace(q0, q1, int(np.ceil(delta))+2):
        pos = vector(arm.call('motion/fkin', srv.Fkin, pos=q.tolist(), ref=0).conv_posx, 6)
        require(pos[2] >= min(start[2], top[2])-.5, 'low MoveJ sweep')
        require(segment_distance(previous[:3], pos[:3], p2) > radius+2, 'MoveJ near P2')
        for key, sign in [('minimum', 1), ('maximum', -1)]:
            if cfg.get(key) is not None:
                bound = vector(cfg[key], 3)
                require(np.all((pos[:3]-bound)*sign >= 0) and
                        np.all((pick[:3]-bound)*sign >= 0), 'pickup outside TCP limits')
        previous = pos
    require(np.linalg.norm(previous[:3]-top[:3]) < .5 and angle(previous, top) < .3,
            'IK/FK mismatch')
    require(segment_distance(top[:3], pick[:3], p2) > radius+2, 'pickup near P2')
    print('MoveJ above pick', q1.round(3), 'MoveL pick', pick)
    return q1


def recover(stage, arm, hand, cfg, home, joints):
    pick = vector(cfg['pick'], 6)
    top = pickup_top(cfg)
    arm.ready(cfg['tcp'])
    arm.check_pose(top if stage == 'home_empty' else pick)
    if stage == 'release_at_pick':
        # Only requested by the operator after confirming holder support.
        hand.verify(False, initial=True)
        hand.command(False)
    elif stage == 'retract_empty':
        hand.verify(False)
        arm.line(top, True)
        arm.check_joints(joints)
    elif stage == 'home_empty':
        arm.check_joints(joints)
        hand.verify(False)
        arm.joint(vector(home['home_joints_deg'], 6), vector(home['home_tcp_base_mm_deg'], 6))
        arm.check_home(home)
    else:
        raise ValueError('unknown recovery stage')
    hand.verify(False)
    print(stage, 'OK')


def stage_steps(stage, cfg, home):
    pick, top = vector(cfg['pick'], 6), pickup_top(cfg)
    if stage == 'go_pen':
        return stage_steps('pick_pen', cfg, home)[:-1]
    if stage == 'grip_pen':
        return [('grip', None)]
    if stage == 'place_pen':
        return stage_steps('return_pen', cfg, home)[:-1]
    if stage == 'pick_pen':
        return [('open', None), ('joint approach', top), ('pick', pick), ('grip', None)]
    if stage == 'lift_pen':
        return [('lift', top)]
    require(stage == 'return_pen', 'unknown stage')
    return [('replace', pick), ('release', None), ('lift', top),
            ('home', vector(home['home_tcp_base_mm_deg'], 6))]


def board_only(steps):
    labels = [name for name, _ in steps]
    route = steps[labels.index('transfer'):labels.index('replace')]
    require(route and route[-1][0] == 'approach' and
            all(p is not None for _, p in route), 'invalid board segment')
    return route


def execute(arm, hand, cfg, home, steps, *, stage=None, joints=None):
    arm.ready(cfg['tcp'])
    held = stage in ('lift_pen', 'return_pen', 'place_pen', 'board')
    if stage == 'grip_pen':
        previous = vector(cfg['pick'], 6)
        arm.check_pose(previous)
        hand.verify(False)
    elif held:
        at_pick = stage == 'lift_pen' or (stage == 'board' and steps[0][0] == 'lift')
        previous = vector(cfg['pick'], 6) if at_pick else pickup_top(cfg)
        arm.check_pose(previous)
        hand.verify(True)
    else:
        arm.check_home(home)
        previous = vector(home['home_tcp_base_mm_deg'], 6)
    if joints is None:
        joints = pickup_joints(arm, cfg, home)
    if stage == 'board' and steps[0][0] != 'lift':
        arm.check_joints(joints)
    for i, (label, target) in enumerate(steps):
        if label in ('grip', 'release'):
            delay = cfg.get('pick_wait_s', 2.) if label == 'grip' else 3.
            print(label, 'wait', delay, flush=True)
            time.sleep(delay)
        arm.ready(cfg['tcp'])
        arm.check_pose(previous)
        hand.verify(held, initial=label == 'open')
        LOG.info('stage %s', label)
        print(label, flush=True)
        if target is None:
            held = label == 'grip'
            if stage in ('pick_pen', 'grip_pen') and held:
                hand.command(True, close_only=True)
                print('닫힘 동작 완료. 펜 파지 여부 미판정. 상승 전 육안 확인 필요.')
                return
            hand.command(held)
            continue
        if label == 'joint approach':
            arm.check_home(home)
            arm.joint(joints, target)
        elif label == 'home':
            arm.check_joints(joints)
            arm.joint(vector(home['home_joints_deg'], 6), target)
        else:
            arm.line(target, label in ('pick', 'replace', 'stroke', 'clear', 'lift'))
        previous = target
    hand.verify(held)
    if stage in ('board', 'place_pen'):
        arm.check_joints(joints)
    if not held and stage not in ('go_pen', 'place_pen'):
        arm.check_home(home)
    print(stage or 'HOME', '완료', hand.read())


def contact_width(cfg, pose, hand):
    corners = np.array([vector(cfg[f'p{i}'], 6) for i in range(4)])
    board = Board(corners, cfg)
    board.calibrate(pose)
    board.guard(pose, pose)
    samples = []
    for _ in range(3):
        busy, grip, width = hand.read()
        require(not busy and grip == 1, 'contact requires a stationary held pen')
        samples.append(width)
        time.sleep(.1)
    return round(float(np.median(samples)), 1)


def check_camera(node):
    from sensor_msgs.msg import Image
    from rclpy.qos import qos_profile_sensor_data
    frames = {}
    def receive(name, msg):
        if msg.width and msg.height and len(msg.data) >= msg.step*msg.height and msg.step:
            frames[name] = (msg.width, msg.height)
    for name in ('color', 'aligned_depth_to_color'):
        node.create_subscription(Image, '/camera/'+name+'/image_raw',
                                 lambda msg, name=name: receive(name, msg), qos_profile_sensor_data)
    end = time.monotonic()+6
    while len(frames) < 2 and time.monotonic() < end:
        rclpy.spin_once(node, timeout_sec=.2)
    require(len(frames) == 2 and frames['color'] == frames['aligned_depth_to_color'],
            f'RGB/aligned depth missing or size mismatch: {frames}')
    print('camera OK', frames)


def run(args, cfg, home, path, node, steps):
    if args.camera:
        return check_camera(node)
    arm = Arm(node)
    arm.ready(cfg['tcp'])
    pose = arm.pose()
    print('TCP', cfg['tcp'], pose.tolist())
    if args.record:
        if args.record == 'contact':
            hand = RG2(node, cfg)
            try:
                print('observed width (mm)', contact_width(cfg, pose, hand))
            finally:
                hand.client.close()
        arm.check_pose(pose)
        cfg.update({args.record: pose.tolist()}, verified=False, air_test_passed=False)
        tmp = path.with_suffix('.tmp')
        tmp.write_text(yaml.safe_dump(cfg, sort_keys=False))
        tmp.replace(path)
        print('기록 완료', args.record)
        return
    hand = RG2(node, cfg)
    try:
        print('RG2 (busy, grip, mm)', hand.read())
        stage = next((key for key in STAGES if getattr(args, key)), None)
        if stage:
            require(not node.count_services('/onrobot/sendCommand'), 'RG2 driver conflict')
            require(arm.call('system/get_robot_mode', srv.GetRobotMode).robot_mode == 1,
                    'not autonomous')
            if stage in ('go_pen', 'pick_pen', 'check_pick'):
                arm.check_home(home)
                hand.verify(False, initial=True)
            joints = pickup_joints(arm, cfg, home)
            if stage in RECOVERY:
                return recover(stage, arm, hand, cfg, home, joints)
            if stage == 'check_pick':
                print('검사만 완료. 이동 명령 없음. 실제 픽업 서비스는 /pen_server/pick_pen')
                return
            execute(arm, hand, cfg, home, stage_steps(stage, cfg, home), stage=stage, joints=joints)
        elif args.open_grip:
            arm.check_home(home)
            hand.verify(False, initial=True)
            hand.command(False)
            print('RG2 opened at HOME')
        elif args.air or args.write or args.preflight:
            require(not node.count_services('/onrobot/sendCommand'), 'RG2 driver conflict')
            require(arm.call('system/get_robot_mode', srv.GetRobotMode).robot_mode == 1,
                    'not autonomous')
            if args.preflight:
                arm.check_home(home)
                hand.verify(False, initial=True)
                pickup_joints(arm, cfg, home)
                print('HOME, RG2 and configured path OK')
                return
            if args.air_pen or args.write_pen:
                route = board_only(steps)
                if np.linalg.norm(pose[:3]-vector(cfg['pick'], 6)[:3]) < .5:
                    route = stage_steps('lift_pen', cfg, home) + route
                execute(arm, hand, cfg, home, route, stage='board')
            else:
                execute(arm, hand, cfg, home, steps)
        elif args.check:
            arm.check_home(home)
            print('HOME OK')
    finally:
        hand.client.close()


def cli():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--record', choices=POINTS)
    for key in ('air_pen', 'write_pen', 'check', 'plan', 'air', 'write', 'preflight', 'camera', 'grip_status', 'open_grip', *STAGES):
        mode.add_argument('--'+key, action='store_true')
    parser.add_argument('lines', nargs='*')
    args = parser.parse_args()
    args.air = args.air or args.air_pen
    args.write = args.write or args.write_pen
    path = Path('src/assistant_robot/config/pen_real.yaml')
    if not path.exists():
        parser.error('cd ~/cobot2_ws')
    with Path('build/pen_real.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        cfg = yaml.safe_load(path.read_text())
        home = yaml.safe_load(path.with_name('m0609_home.yaml').read_text())
        steps = []
        if args.plan or args.air or args.write or args.preflight:
            steps = generate(cfg, home, args.lines, contact=not args.air, preview=args.plan)
            if args.plan:
                targets = [p[:3] for _, p in steps if p is not None]
                distance = np.linalg.norm(np.diff([targets[-1], *targets], axis=0), axis=1).sum()
                print(f'TCP waypoint chord length {distance:.1f} mm')
                for label, target in steps:
                    print(label, '' if target is None else target.round(3))
                return
            require(cfg['verified'] is True, 'verify measured setup first')
            require(not args.write or cfg['air_test_passed'] is True, 'air test required')
        require(os.getenv('ROS_DOMAIN_ID') == '50', 'ROS_DOMAIN_ID=50 required')
        proof = Path('build/pen_board_air.yaml' if args.air_pen or args.write_pen else 'build/pen_air.yaml')
        trial = dict(route_version=5, config={k: v for k, v in cfg.items() if k != 'air_test_passed'},
                     home=home, lines=args.lines)
        if args.write:
            require(proof.exists() and yaml.safe_load(proof.read_text()) == trial,
                    'run --air with identical settings and text first')
        if args.air or args.record:
            proof.unlink(missing_ok=True)
        rclpy.init(args=[], signal_handler_options=SignalHandlerOptions.NO)
        node = rclpy.create_node('pen_real')
        try:
            run(args, cfg, home, path, node, steps)
            if args.air:
                proof.write_text(yaml.safe_dump(trial))
        finally:
            node.destroy_node()
            rclpy.shutdown()


def main():
    if Path('log').is_dir():
        handler = logging.FileHandler('log/pen_cycle.log', encoding='utf-8')
        handler.setFormatter(logging.Formatter('%(asctime)s %(process)d %(message)s'))
        LOG.addHandler(handler)
        LOG.setLevel(logging.INFO)
    command = sys.argv[1:2]
    LOG.info('request %s', command)
    try:
        cli()
        LOG.info('completed %s', command)
    except (ValueError, RuntimeError, OSError, ImportError, yaml.YAMLError) as error:
        LOG.error('blocked %s: %s', command, error)
        raise SystemExit(f'pen_real 중단: {error}') from error
    except Exception:
        LOG.exception('failed %s', command)
        raise
