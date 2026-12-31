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
from scipy.spatial.transform import Rotation, Slerp
from std_msgs.msg import Float64MultiArray
from .pen_board import Board, segment_distance
from .pen_path import POINTS, angle, board_ready_pose, check_writing_angle, generate, pickup_top, place_pose, require, vector, waypoints

LOG = logging.getLogger('pen_cycle')
BASE = '/dsr01/dsr_controller2/'
MOVES = (srv.MoveJoint, srv.MoveLine, srv.MoveSplineTask)


class Arm:
    zone = 'line'  # 속도 구분: line 이송, write 보드 위 필기, long_line 긴 직선,
    # hop 펜을 들고 다음 획으로, travel 거치대와 보드 사이, place 거치대로 내려놓기

    def __init__(self, node, cfg):
        self.node = node
        self.cfg = cfg
        self.clients = {}

    def call(self, name, kind, /, **args):
        if name not in self.clients:
            self.clients[name] = self.node.create_client(kind, BASE+name)
        client = self.clients[name]
        require(client.wait_for_service(timeout_sec=4), 'unavailable: '+name)
        require(self.node.count_services(BASE+name) == 1, 'ambiguous: '+name)
        request = kind.Request(**args)
        if kind in (*MOVES, srv.MoveStop):
            LOG.info('dispatch %s', name)
        f = client.call_async(request)
        rclpy.spin_until_future_complete(self.node, f, timeout_sec=70 if kind in MOVES else 4)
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

    def arrive(self, target, limit=3.):
        """이동이 끝난 뒤 target에 자리 잡았는지 본다. 어긋남의 한도는 check_pose와 같고 기다리는 시간만 준다.

        빨리 도착하면 1~2초 동안 조금씩 움직이며 자리를 잡는다(2026-12-30 책 앞에서 0.5 mm를 넘어 멈췄다).
        limit초가 지나도 한도 밖이면 얼마나 어긋났는지 알리며 멈춘다.
        """
        end = time.monotonic()+limit
        while True:
            try:
                return self.check_pose(target)
            except ValueError as error:
                if time.monotonic() >= end:
                    now = self.pose()
                    gap = np.linalg.norm(now[:3]-target[:3])
                    raise ValueError(f'{error}: {gap:.2f} mm, {angle(now, target):.2f}도 어긋남') from None
            time.sleep(.1)

    def check_home(self, home):
        joints = self.call('aux_control/get_current_posj', srv.GetCurrentPosj).pos
        require(np.max(abs(vector(joints, 6)-vector(home['home_joints_deg'], 6))) < .5,
                'not at HOME')
        self.check_pose(vector(home['home_tcp_base_mm_deg'], 6))

    def check_joints(self, target):
        q = self.call('aux_control/get_current_posj', srv.GetCurrentPosj).pos
        require(np.max(abs(vector(q, 6)-target)) < .5, 'unexpected joint configuration')

    def joint(self, joints, target, radius=0.):
        # radius(mm)를 주면 목표에서 그만큼 남았을 때 돌아온다. 바로 다음 명령을 주면 멈추지 않고 이어진다.
        self.motion('motion/move_joint', srv.MoveJoint, pos=joints.tolist(),
                    vel=float(self.cfg['joint_speed_deg_s']),
                    acc=float(self.cfg['joint_acc_deg_s2']), radius=float(radius), mode=0, sync_type=0)
        if radius:
            return
        self.check_joints(joints)
        self.arrive(target)

    def line(self, target, slow, radius=0.):
        # slow는 펜촉이 보드로 내려가는 구간에만 쓴다. 단위는 mm/s, 회전은 deg/s다.
        # hop과 travel 값이 설정에 없으면 전처럼 write와 line 값을 쓴다.
        base = {'hop': 'write', 'travel': 'line'}.get(self.zone, self.zone)
        speed = float(self.cfg['touch_speed_mm_s'] if slow else
                      self.cfg.get(self.zone+'_speed_mm_s', self.cfg.get(base+'_speed_mm_s')))
        acc = float(self.cfg.get(self.zone+'_acc_mm_s2',
                                 self.cfg['write_acc_mm_s2' if base == 'write' else 'line_acc_mm_s2']))
        self.motion('motion/move_line', srv.MoveLine, pos=target.tolist(),
                    vel=[speed, 5. if slow else 30.],
                    acc=[float(self.cfg.get('touch_acc_mm_s2', 20.)), 10.] if slow else [acc, 60.],
                    radius=float(radius), ref=0, mode=0, sync_type=0)
        if not radius:
            self.arrive(target)

    def curve(self, targets):
        """현재 위치에서 targets(N x 6, mm와 도)를 멈추지 않고 지나 마지막 점에 선다."""
        self.motion('motion/move_spline_task', srv.MoveSplineTask,
                    pos=[Float64MultiArray(data=p.tolist()) for p in targets], pos_cnt=len(targets),
                    vel=[float(self.cfg['curve_speed_mm_s']), 30.],
                    acc=[float(self.cfg['curve_acc_mm_s2']), 60.], ref=0, mode=0, opt=0, sync_type=0)
        self.check_pose(targets[-1])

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

    def verify_idle(self):
        """거치대에서 펜을 놓기 전에 RG2가 정지했고 오류가 없는지 확인한다."""
        require(not self.read()[0], 'RG2 busy')

    def verify(self, held, initial=False):
        busy, grip, width = self.read()
        require(not busy, 'RG2 busy')
        require(grip == int(held), f'RG2 grip signal {grip}, expected {int(held)}')
        if not initial:
            require(self.matches(held, width),
                    f'RG2 width mismatch: 폭 {width} mm. 펜이 비뚤게 잡혔는지 확인하세요')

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
BOARD_MOVES = ('board_ready', 'board_back')
STAGES = (*RECOVERY, *BOARD_MOVES, 'touch_contact', 'lift_clear', 'release_by_hand', 'go_pen', 'grip_pen', 'place_pen', 'check_pick', 'pick_pen', 'lift_pen', 'return_pen')


def pickup_joints(arm, cfg, home):
    """Check the saved HOME branch, sampled MoveJ sweep and pickup column."""
    require(cfg['tcp'] == home['tcp_name'], 'HOME TCP mismatch')
    start = vector(home['home_tcp_base_mm_deg'], 6)
    q0 = vector(home['home_joints_deg'], 6)
    pick = vector(cfg['pick'], 6)
    top = pickup_top(cfg)
    p2 = vector(cfg['p2'], 6)[:3]
    radius = float(cfg['p2_path_radius_mm'])
    require(radius >= 60 and .5 <= cfg.get('pick_wait_s', .5) <= 10, 'invalid pickup config')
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
    if stage == 'home_empty':
        arm.check_pose(top)
    else:
        # 집은 높이와 조금 위의 놓는 높이 사이에서 멈춘 경우를 모두 받는다.
        level = pick.copy()
        level[2] = np.clip(arm.pose()[2], pick[2], place_pose(cfg)[2])
        arm.check_pose(level)
    if stage == 'release_at_pick':
        # Only requested by the operator after confirming holder support.
        # 펜을 잡은 상태에서도 열 수 있어야 하므로 파지 신호는 보지 않는다.
        hand.verify_idle()
        hand.command(False)
    elif stage == 'retract_empty':
        hand.verify(False)
        arm.line(top, False)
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


def reach(arm, home, pose):
    """자세의 관절각(도)을 구하고, 팔이 닿지 않거나 거의 다 펴지는 자세를 거부한다. 이동 명령은 없다."""
    q = vector(arm.call('motion/ikin', srv.Ikin, pos=pose.tolist(),
                        sol_space=home['solution_space'], ref=0).conv_posj, 6)
    require(max(abs(q)) < 350 and 20 < abs(q[2]) < 150, f'팔이 닿지 않는 위치 {np.round(pose[:3]).tolist()}')
    require(abs(q[4]) > 10, 'near wrist singularity')
    return q


def check_reach(arm, home, steps):
    """판서 경로의 모든 점에 팔이 닿고 관절이 갑자기 바뀌지 않는지 쓰기 전에 검사한다."""
    print('팔이 닿는지 검사 중 (이동 없음)', flush=True)
    previous = None
    # 곡선 점은 1.4 mm 간격으로 촘촘하므로 네 점마다 하나와 끝점만 본다.
    route = [(label, target[3::4]) if label == 'curve' else (label, target) for label, target in board_only(steps)]
    ends = [(label, target[-1]) for label, target in steps if label == 'curve']
    for pose in waypoints(route)+waypoints(ends):
        q = reach(arm, home, pose)
        back = vector(arm.call('motion/fkin', srv.Fkin, pos=q.tolist(), ref=0).conv_posx, 6)
        require(np.linalg.norm(back[:3]-pose[:3]) < 1, f'팔이 닿지 않는 위치 {np.round(pose[:3]).tolist()}')
        near = previous is not None and np.linalg.norm(pose[:3]-previous[0][:3]) < 30
        require(not near or max(abs(q-previous[1])) < 20, 'IK jump')
        previous = pose, q


def check_line(arm, cfg, home, board, start, end):
    """MoveLine 전에 P2, TCP 범위, 역기구학 연속성을 표본 검사한다. 이동 명령은 없다."""
    board.guard(start, end)
    turn = Slerp([0, 1], Rotation.from_euler('ZYZ', [start[3:], end[3:]], degrees=True))
    previous = None
    for t in np.linspace(0, 1, 13):
        pose = np.r_[start[:3]+t*(end[:3]-start[:3]), turn(t).as_euler('ZYZ', degrees=True)]
        for key, sign in (('minimum', 1), ('maximum', -1)):
            require(cfg.get(key) is not None, '미측정: '+key)
            require(np.all((pose[:3]-vector(cfg[key], 3))*sign >= 0), 'outside TCP limits')
        q = reach(arm, home, pose)
        require(previous is None or max(abs(q-previous)) < 15, 'IK jump')
        previous = q


def board_route(stage, cfg, pose):
    """거치대 위와 보드 위 50 mm 사이의 경유점을 반환한다. 접촉 기록 준비에만 쓴다."""
    board = Board(np.array([vector(cfg[f'p{i}'], 6) for i in range(4)]), cfg)
    if stage == 'board_ready':
        return board, [board_ready_pose(cfg, board)]
    require(np.all(board.A @ pose[:2] <= board.b+1e-5), 'not over the board')
    height = (pose[:3]-board.center) @ board.normal
    require(-15 <= height <= 80, 'unexpected height over board')
    up = pose.copy()
    up[:3] += max(0., 50-height)*board.normal
    return board, [up, pickup_top(cfg)]


def board_move(stage, arm, hand, cfg, home, joints, pose):
    """펜을 잡은 채 보드 위로 가거나, 보드에서 띄운 뒤 거치대 위로 돌아온다."""
    hand.verify(True)
    if stage == 'board_ready':
        arm.check_pose(pickup_top(cfg))
        arm.check_joints(joints)
    board, route = board_route(stage, cfg, pose)
    for start, end in zip([pose, *route], route):
        check_line(arm, cfg, home, board, start, end)
    previous = pose
    for target in route:
        arm.ready(cfg['tcp'])
        arm.check_pose(previous)
        hand.verify(True)
        LOG.info('stage %s', stage)
        arm.line(target, False)
        previous = target
    if stage == 'board_back':
        arm.check_joints(joints)
    hand.verify(True)
    print(stage, 'OK')


def probe_contact(arm, hand, cfg, home, start, near=20.):
    """순응 제어로 보드 법선 방향으로 조금씩 내려가 펜촉 접촉 자세(mm, 도)를 측정한다.

    힘 증가가 probe_force_n을 넘으면 4 mm 들어 힘이 빠지는지 보고, 다시 내려 한 번 더 잰다.
    두 높이의 차이가 1 mm 이내일 때만 평균을 접촉 높이로 쓴다.
    near(mm)보다 높으면 2 mm씩, 그 아래는 probe_step_mm씩 내린다.
    성공하거나 접촉이 없으면 시작 높이로 올라온 뒤 순응 제어를 끝낸다.
    """
    board = Board(np.array([vector(cfg[f'p{i}'], 6) for i in range(4)]), cfg)
    n = board.normal
    require(np.all(board.A @ start[:2] <= board.b+1e-5), 'not over the board')
    top = float((start[:3]-board.center) @ n)
    require(20 <= top <= 80, f'보드 추정면 위 20~80 mm에서 시작해야 함. 현재 {top:.1f} mm')
    check_writing_angle(cfg, start, n)
    bottom = -8.
    step, limit = float(cfg['probe_step_mm']), float(cfg['probe_force_n'])
    require(0 < step <= 1 and 2 <= limit <= 10, 'invalid probe settings')
    hand.verify(True)

    def at(height):
        return np.r_[start[:3]+(height-top)*n, start[3:]]

    def push():
        """보드가 펜을 미는 힘(N). 세 번 읽은 중앙값이다."""
        values = [vector(arm.call('aux_control/get_tool_force', srv.GetToolForce, ref=0).tool_force, 6)[:3] @ n
                  for _ in range(3) if time.sleep(.05) is None]
        return float(np.median(values))

    def move(height, speed):
        arm.ready(cfg['tcp'])
        arm.motion('motion/move_line', srv.MoveLine, pos=at(height).tolist(), vel=[speed, 5.],
                   acc=[40., 10.], ref=0, mode=0, sync_type=0)

    check_line(arm, cfg, home, board, start, at(bottom))
    arm.call('force/task_compliance_ctrl', srv.TaskComplianceCtrl,
             stx=[float(v) for v in cfg['probe_stiffness']], ref=0, time=.5)
    try:
        time.sleep(.7)
        base, height, touches, reason = push(), top, [], '보드 접촉을 확인하지 못함'
        while height > bottom and len(touches) < 2:
            # 첫 접촉 뒤에는 이미 아는 높이 근처이므로 계속 작은 걸음으로 내린다.
            height = max(bottom, height-(2. if not touches and height-2 >= near else step))
            move(height, 5.)
            force = push()-base
            actual = float((arm.pose()[:3]-board.center) @ n)
            LOG.info('probe command=%.2f actual=%.2f force=%.2f', height, actual, force)
            print(f'목표 {height:.1f} mm, 실제 {actual:.1f} mm, 힘 {force:.1f} N', flush=True)
            if force < limit:
                continue
            height += 4.
            move(height, 5.)
            released = push()-base
            LOG.info('probe released force=%.2f', released)
            if released > force*.4:
                reason = f'4 mm 들어도 힘이 남음 ({force:.1f} -> {released:.1f} N). 접촉이 아님'
                break
            touches.append(actual)
        # 눌린 채로 순응 제어를 끄지 않도록 먼저 시작 높이로 올라온다.
        move(top, 20.)
    finally:
        arm.call('force/release_compliance_ctrl', srv.ReleaseComplianceCtrl)
    LOG.info('probe touches=%s', touches)
    hand.verify(True)
    require(len(touches) == 2, reason)
    require(abs(touches[0]-touches[1]) <= 1, f'두 접촉 높이가 다름: {np.round(touches, 2).tolist()} mm. 펜 고정을 확인하세요')
    found = float(np.mean(touches))
    print(f'접촉 높이: 추정 보드면 기준 {found:+.2f} mm')
    return at(found)


def probe_surface(arm, hand, cfg, home, start):
    """페이지 중앙과 네 귀퉁이의 접촉 높이를 재고 시작 자세로 돌아온다. (중앙 자세, 접촉점 5개)를 반환한다."""
    contact = probe_contact(arm, hand, cfg, home, start)
    points = [contact[:3]]
    board = Board(np.array([vector(cfg[f'p{i}'], 6) for i in range(4)]), cfg)
    previous = start

    def go(target):
        # 순응 제어를 끝내면 명령 위치에서 1 mm쯤 밀린 채 멈추므로 실제 자세에서 출발한다.
        now = arm.pose()
        require(np.linalg.norm(now[:3]-previous[:3]) < 3 and angle(now, previous) < 2,
                f'측정 뒤 위치가 {np.linalg.norm(now[:3]-previous[:3]):.1f} mm 벗어남')
        check_line(arm, cfg, home, board, now, target)
        arm.ready(cfg['tcp'])
        hand.verify(True)
        arm.line(target, False)

    # 글자가 놓이는 영역의 네 귀퉁이
    left, right = 25., float(cfg.get('page_right', 285))-10
    for xy in ((left, 25), (right, 25), (right, 215), (left, 215)):
        # 중앙과 높이가 비슷하므로 추정면 22 mm 위에서 시작해 마지막 6 mm만 천천히 내린다.
        above = np.r_[board.point(xy, 22), start[3:]]
        go(above)
        previous = above
        points.append(probe_contact(arm, hand, cfg, home, above, near=6.)[:3])
    go(start)
    heights = np.array([(p-board.center) @ board.normal for p in points])
    print('중앙 기준 높이 차 (왼쪽 위, 오른쪽 위, 오른쪽 아래, 왼쪽 아래)', (heights[1:]-heights[0]).round(2).tolist(), 'mm')
    board.level(points)
    print(f'보드 평면 오차 {board.fit_error:.2f} mm')
    LOG.info('surface heights=%s error=%.3f', heights.round(3).tolist(), board.fit_error)
    return contact, points


def save_point(cfg, path, name, pose, surface=None):
    """측정 자세를 YAML에 저장하고 이전 승인 표시를 해제한다. contact를 바꾸면 접촉점도 함께 바꾼다."""
    cfg.update({name: np.asarray(pose).tolist()}, verified=False)
    if name == 'contact':
        cfg['surface'] = None if surface is None else np.asarray(surface).round(3).tolist()
    tmp = path.with_suffix('.tmp')
    tmp.write_text(yaml.safe_dump(cfg, sort_keys=False))
    tmp.replace(path)
    print('기록 완료', name, np.round(pose, 2).tolist())


def lift_clear(arm, hand, cfg, joints, pose):
    """거치대 위아래로 이동하다 멈췄을 때, 그리퍼 상태를 바꾸지 않고 거치대 위 50 mm로 곧게 올린다."""
    pick, top = vector(cfg['pick'], 6), pickup_top(cfg)
    require(np.linalg.norm(pose[:2]-pick[:2]) < 3 and angle(pose, pick) < 2 and
            pick[2]-2 <= pose[2] <= top[2]+1, '거치대 바로 위가 아님. 자동으로 올리지 않습니다')
    hand.verify_idle()
    arm.line(top, False)
    arm.check_joints(joints)
    print('lift_clear OK. RG2 (busy, grip, mm)', hand.read())


def release_by_hand(arm, hand, cfg):
    """거치대 위 50 mm에서 팔은 그대로 두고 그리퍼만 연다. 사람이 펜을 받칠 때만 쓴다."""
    arm.ready(cfg['tcp'])
    arm.check_pose(pickup_top(cfg))
    hand.verify_idle()
    hand.command(False)
    print('release_by_hand OK. 다음은 home_empty')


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
    return [('replace', place_pose(cfg)), ('release', None), ('lift', top),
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
            delay = cfg.get('pick_wait_s', .5)  # 멈춘 뒤 흔들림이 가라앉는 시간. 쥘 때와 놓을 때가 같다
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
                # 닫힘 직후 신호가 안정된 뒤 확인한다. 실패해도 자동으로 열지 않는다.
                time.sleep(.5)
                state = hand.read()
                LOG.info('after grip (busy, grip, mm) %s', state)
                print('RG2 (busy, grip, mm)', state)
                hand.verify(True)
                print('파지 신호 확인. 상승 전 육안 확인 필요.')
                return
            hand.command(held)
            continue
        arm.zone = {'clear': 'hop', 'stroke': 'write', 'replace': 'place', 'transfer': 'travel',
                    'return above board': 'travel'}.get(label, 'line')
        # 보드에 닿은 채 긋는 긴 직선은 떨림을 줄이도록 천천히 긋는다.
        if (label == 'stroke' and steps[i-1][0] != 'clear' and
                np.linalg.norm(target[:3]-previous[:3]) >= cfg.get('long_line_mm', np.inf)):
            arm.zone = 'long_line'
        if label == 'joint approach':
            arm.check_home(home)
            arm.joint(joints, target)
        elif label == 'home':
            arm.check_joints(joints)
            arm.joint(vector(home['home_joints_deg'], 6), target)
        elif label == 'curve':
            arm.curve(target)
            target = target[-1]
        else:
            arm.line(target, label == 'stroke' and steps[i-1][0] == 'clear')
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
    # 네 모서리로 추정한 보드면에서 너무 멀면 펜촉이 닿지 않은 위치로 본다.
    height = (pose[:3]-board.center) @ board.normal
    board.calibrate(pose)
    limit = float(cfg.get('contact_height_tolerance_mm', 15.))
    require(abs(height) <= limit, f'보드 추정면에서 {height:.1f} mm 떨어짐. 펜촉을 보드에 댄 뒤 기록하세요')
    board.guard(pose, pose)
    print(f'필기 각도 {check_writing_angle(cfg, pose, board.normal):.1f}도')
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
    arm = Arm(node, cfg)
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
        save_point(cfg, path, args.record, pose)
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
            if stage == 'lift_clear':
                return lift_clear(arm, hand, cfg, joints, pose)
            if stage == 'release_by_hand':
                return release_by_hand(arm, hand, cfg)
            if stage == 'touch_contact':
                contact, surface = probe_surface(arm, hand, cfg, home, pose)
                return save_point(cfg, path, 'contact', contact, surface)
            if stage in BOARD_MOVES:
                return board_move(stage, arm, hand, cfg, home, joints, pose)
            if stage == 'check_pick':
                print('검사만 완료. 이동 명령 없음. 실제 픽업 서비스는 /pen_server/pick_pen')
                return
            execute(arm, hand, cfg, home, stage_steps(stage, cfg, home), stage=stage, joints=joints)
        elif args.open_grip:
            arm.check_home(home)
            hand.verify(False, initial=True)
            hand.command(False)
            print('RG2 opened at HOME')
        elif args.write or args.preflight:
            require(not node.count_services('/onrobot/sendCommand'), 'RG2 driver conflict')
            require(arm.call('system/get_robot_mode', srv.GetRobotMode).robot_mode == 1,
                    'not autonomous')
            if args.preflight:
                arm.check_home(home)
                hand.verify(False, initial=True)
                pickup_joints(arm, cfg, home)
                check_reach(arm, home, steps)
                print('HOME, RG2 and configured path OK')
                return
            check_reach(arm, home, steps)
            if args.write_pen:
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
    for key in ('write_pen', 'check', 'plan', 'write', 'preflight', 'camera', 'grip_status', 'open_grip', *STAGES):
        mode.add_argument('--'+key, action='store_true')
    parser.add_argument('lines', nargs='*')
    args = parser.parse_args()
    args.write = args.write or args.write_pen
    path = Path('src/assistant_robot/config/pen_real.yaml')
    if not path.exists():
        parser.error('cd ~/cobot2_ws')
    with Path('build/pen_real.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        cfg = yaml.safe_load(path.read_text())
        home = yaml.safe_load(path.with_name('m0609_home.yaml').read_text())
        steps = []
        if args.plan or args.write or args.preflight:
            steps = generate(cfg, home, args.lines, preview=args.plan)
            if args.plan:
                targets = [p[:3] for p in waypoints(steps)]
                distance = np.linalg.norm(np.diff([targets[-1], *targets], axis=0), axis=1).sum()
                print(f'TCP waypoint chord length {distance:.1f} mm')
                for label, target in steps:
                    print(label, '' if target is None else target.round(3))
                return
            require(all(cfg.get(k, 1) > 0 for k in ('touch_acc_mm_s2', 'hop_speed_mm_s', 'hop_acc_mm_s2',
                                                    'travel_speed_mm_s', 'travel_acc_mm_s2')), 'invalid speed')
            require(all(cfg[k] > 0 for k in ('joint_speed_deg_s', 'joint_acc_deg_s2', 'line_speed_mm_s',
                                             'line_acc_mm_s2', 'touch_speed_mm_s',
                                             'curve_speed_mm_s', 'curve_acc_mm_s2',
                                             'write_speed_mm_s', 'write_acc_mm_s2', 'place_speed_mm_s',
                                             'long_line_speed_mm_s')), 'invalid speed')
            require(cfg['verified'] is True, 'verify measured setup first')
        require(os.getenv('ROS_DOMAIN_ID') == '50', 'ROS_DOMAIN_ID=50 required')
        rclpy.init(args=[], signal_handler_options=SignalHandlerOptions.NO)
        node = rclpy.create_node('pen_real')
        try:
            run(args, cfg, home, path, node, steps)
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
