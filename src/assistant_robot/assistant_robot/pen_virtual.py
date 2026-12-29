"""가상 M0609(에뮬레이터) 전용 판서 사이클. 실물 로봇과 RG2에는 연결하지 않는다.

실물과 같은 경로 생성과 단계 실행 함수를 쓰고, 그리퍼만 메모리 안의 모의 RG2로 바꾼다.
설정과 승인 표시는 읽기만 하며, 실제 도달한 획을 build/virtual_board.svg로 저장한다.
"""
import argparse
import os
from pathlib import Path
import time

import numpy as np
import rclpy
from rclpy.signals import SignalHandlerOptions
from scipy.spatial.transform import Rotation
import yaml
from dsr_msgs2 import srv
from .pen_path import angle, generate, require, vector
from .pen_real import Arm, execute

DOMAIN = '197'


def check_environment(env):
    """실물 도메인(50)에서 실행되지 않도록 격리된 가상 환경인지 확인한다."""
    require(env.get('ROS_DOMAIN_ID') == DOMAIN and
            env.get('ROS_AUTOMATIC_DISCOVERY_RANGE') == 'LOCALHOST',
            '가상 전용입니다. scripts/pen_virtual.bash로 실행하세요')


class VirtualArm(Arm):
    """가상 로봇일 때만 명령을 보내고, 획을 그릴 때 도달 위치를 모은다."""

    def __init__(self, node, cfg):
        super().__init__(node, cfg)
        self.reached = []

    def ready(self, tcp):
        """모든 이동 전에 가상 시스템인지 다시 확인한다. 실물이면 중단한다."""
        self.check_virtual()
        require(self.call('system/get_robot_state', srv.GetRobotState).robot_state == 1, 'not standby')
        require(self.call('tcp/get_current_tcp', srv.GetCurrentTcp).info == tcp, 'TCP mismatch')

    def check_virtual(self):
        require(self.call('system/get_robot_system', srv.GetRobotSystem).robot_system == 1,
                '가상 로봇이 아님')

    def check_pose(self, target):
        super().check_pose(target)
        self.reached.append(np.array(target[:3], dtype=float))

    def curve(self, targets):
        super().curve(targets)
        # 그림에는 지나가도록 명령한 곡선점을 넣는다. 끝점만 도달을 확인한 값이다.
        self.reached[-1:] = [np.array(p[:3], dtype=float) for p in targets]


class VirtualRG2:
    """항상 펜을 잡는 모의 그리퍼. 실제 파지 성공을 검증하지 않는다."""

    def __init__(self, cfg):
        self.cfg, self.held, self.width = cfg, 0, float(cfg['open_mm'])

    def read(self):
        return 0, self.held, self.width

    def verify(self, held, initial=False):
        require(self.held == int(held), '모의 그리퍼 상태 불일치')

    def command(self, held, *, close_only=False):
        self.held = int(held)
        self.width = 15.1 if held else float(self.cfg['open_mm'])


def pose_matrix(pose):
    """두산 XYZ(mm), ZYZ(도) 자세를 4x4 행렬로 바꾼다."""
    m = np.eye(4)
    m[:3, :3] = Rotation.from_euler('ZYZ', pose[3:], degrees=True).as_matrix()
    m[:3, 3] = pose[:3]
    return m


def setup(arm, cfg, home):
    """에뮬레이터를 HOME으로 옮기고, 실물 HOME 측정값과 맞는 TCP를 가상 제어기에 등록한다."""
    arm.check_virtual()
    arm.call('system/set_robot_mode', srv.SetRobotMode, robot_mode=1)
    joints = vector(home['home_joints_deg'], 6)
    target = vector(home['home_tcp_base_mm_deg'], 6)
    arm.motion('motion/move_joint', srv.MoveJoint, pos=joints.tolist(), vel=50., acc=50.,
               mode=0, sync_type=0)
    active = arm.call('tcp/get_current_tcp', srv.GetCurrentTcp).info
    now = arm.pose()
    if active == cfg['tcp'] and np.linalg.norm(now[:3]-target[:3]) < .5 and angle(now, target) < .3:
        return
    # 가상 제어기의 TCP 등록은 수동 모드에서만 된다. 끝나면 자동 모드로 되돌린다.
    arm.call('system/set_robot_mode', srv.SetRobotMode, robot_mode=0)
    try:
        if active:
            arm.call('tcp/set_current_tcp', srv.SetCurrentTcp, name='')
            time.sleep(.5)
        offset = np.linalg.inv(pose_matrix(arm.pose())) @ pose_matrix(target)
        pos = [*offset[:3, 3], *Rotation.from_matrix(offset[:3, :3]).as_euler('ZYZ', degrees=True)]
        arm.call('tcp/config_create_tcp', srv.ConfigCreateTcp, name=cfg['tcp'], pos=[float(v) for v in pos])
        arm.call('tcp/set_current_tcp', srv.SetCurrentTcp, name=cfg['tcp'])
        time.sleep(.5)
    finally:
        arm.call('system/set_robot_mode', srv.SetRobotMode, robot_mode=1)
        time.sleep(.5)
    print('가상 TCP 등록', np.round(pos, 2).tolist())


def drawing(cfg, points):
    """도달점 중 보드 접촉 높이의 이동을 위에서 본 SVG로 바꾼다. 단위는 mm다."""
    contact = vector(cfg['contact'], 6)
    contact[2] += float(cfg.get('contact_lift_mm', 0.))
    items = []
    for a, b in zip(points, points[1:]):
        if not np.allclose(a, b) and max(abs(a[2]-contact[2]), abs(b[2]-contact[2])) < 4:
            items.append(f'<line x1="{a[0]:.2f}" y1="{-a[1]:.2f}" x2="{b[0]:.2f}" y2="{-b[1]:.2f}"/>')
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="460 -165 210 175" width="1050">'
            '<rect x="460" y="-165" width="210" height="175" fill="white"/>'
            '<g stroke="#164c59" stroke-width="1.6" stroke-linecap="round">' + '\n'.join(items)+'</g></svg>')


def main():
    parser = argparse.ArgumentParser(description='가상 M0609 판서 사이클')
    parser.add_argument('lines', nargs='+')
    args = parser.parse_args()
    try:
        check_environment(os.environ)
        folder = Path('src/assistant_robot/config')
        cfg = yaml.safe_load((folder/'pen_real.yaml').read_text())
        home = yaml.safe_load((folder/'m0609_home.yaml').read_text())
        steps = generate(cfg, home, args.lines)
        rclpy.init(args=[], signal_handler_options=SignalHandlerOptions.NO)
        node = rclpy.create_node('pen_virtual')
        try:
            arm = VirtualArm(node, cfg)
            setup(arm, cfg, home)
            execute(arm, VirtualRG2(cfg), cfg, home, steps)
            output = Path('build/virtual_board.svg')
            output.write_text(drawing(cfg, arm.reached))
            print('가상 사이클 완료. 실물 동작 아님.', output.resolve())
        finally:
            node.destroy_node()
            rclpy.shutdown()
    except (ValueError, RuntimeError, OSError) as error:
        raise SystemExit(f'pen_virtual 중단: {error}') from error


if __name__ == '__main__':
    main()
