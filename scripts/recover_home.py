#!/usr/bin/env python3
"""멈춘 로봇의 그리퍼를 열고 HOME으로 보낸다. **실제 로봇이 움직이고, 들고 있던 물건은 그 자리에서 떨어진다.**

사용법: python3 scripts/recover_home.py plan   지금 자세에서 HOME까지 갈 수 있는지 계산만. 이동 없음
        python3 scripts/recover_home.py run    그리퍼 열기 -> 열림 확인 -> HOME

HOME보다 낮으면 그 자리에서 곧게(팔이 닿는 데까지) 올린 뒤 관절로 간다. 관리자 앱의 수동 "홈"과 같은 길이다. **물건을 피해 가지 않는다.**
비상정지나 보호 정지는 풀지 않는다. 로봇 서버의 RECOVER 요청도 이 파일을 쓴다. 이때는 관리자가 화면에서 확인했으므로 Enter를 묻지 않는다.
"""
import argparse
import fcntl
import os
import sys

import numpy as np
import yaml

import book_pick as common

ROOT, CONFIG = common.ROOT, common.CONFIG
sys.path += [str(ROOT/'src/assistant_grasp'), str(ROOT/'src/assistant_hmi')]  # 홈까지의 길 계산이 쓰는 팀 코드와 팔 모형
SLOW_JOINT = 20., 30.  # 관절 속도(도/s)와 가속도(도/s2)의 한도. route_run.py의 기본 속도와 같다
FLOOR_MM = 50.  # HOME으로 가는 동안 TCP가 이보다 내려가면 가지 않는다. 관리자 앱의 수동 조작(floor_z_mm)과 같다
STEP_MM = 10.  # 홈 높이까지 못 올릴 때 이만큼씩 낮춰 본다


def lift(joints, pose, height):
    """그 자리에서 곧게 height까지 올린 (TCP, 관절)을 반환한다. 보드의 먼 쪽처럼 다 올릴 수 없으면 닿는 데까지만 올린다."""
    from route_run import line_path
    for z in np.arange(height, pose[2], -STEP_MM):
        top = np.array([*pose[:2], z, *pose[3:]], float)
        try:
            return top, np.degrees(line_path(joints, [top])[-1])
        except ValueError:
            continue
    return None, joints


def plan(joints, pose, home):
    """지금 관절(도)과 TCP에서 HOME까지의 길을 검사하고 먼저 곧게 올라갈 TCP를 반환한다. 올릴 필요가 없으면 None이다."""
    from assistant_grasp.reach import hand_of
    goal, top = np.array(home['home_tcp_base_mm_deg'], float), None
    joints = np.asarray(joints, float)
    if pose[2] < goal[2] - 1:
        top, joints = lift(joints, pose, goal[2])
    way = np.array(home['home_joints_deg'], float) - joints
    path = joints + np.linspace(0, 1, 2 + int(abs(way).max()))[:, None] * way
    hands = hand_of(np.radians(path))
    low = (hands[:, 2, 3] - 28 * hands[:, 2, 2]).min()  # 닫은 손끝에서 28 mm 안쪽이 TCP다
    if low < FLOOR_MM:
        raise ValueError(f'HOME으로 가는 길이 너무 낮음(TCP 높이 {low:.0f} mm). 관리자 앱의 수동 조작으로 옮기세요')
    return top


def recover(arm, hand, home):
    """그리퍼를 열고 열린 것을 확인한 뒤에만 HOME으로 간다."""
    from assistant_robot.pen_path import vector
    from dsr_msgs2 import srv
    common.ask('그리퍼를 열고 HOME으로 갑니다. 들고 있는 물건이 떨어지니 손과 몸이 그리퍼 주변과 가는 길에 없어야 합니다')
    common.report('opening')
    hand.verify_idle()
    hand.command(False)
    common.report('released', width=hand.read()[2])
    common.report('homing')
    joints = vector(arm.call('aux_control/get_current_posj', srv.GetCurrentPosj).pos, 6)
    top = plan(joints, arm.pose(), home)
    if top is not None:
        arm.line(top, False)
    arm.joint(vector(home['home_joints_deg'], 6), vector(home['home_tcp_base_mm_deg'], 6))
    arm.check_home(home)
    hand.verify(False)
    print('복구 끝. 그리퍼가 열렸고 HOME에 있습니다', flush=True)


def main():
    """장비 상태를 확인한 뒤 길을 계산하거나 복구한다."""
    parser = argparse.ArgumentParser(
        formatter_class=argparse.RawDescriptionHelpFormatter, description=__doc__)
    parser.add_argument('stage', choices=('plan', 'run'))
    args = parser.parse_args()
    if os.getenv('ROS_DOMAIN_ID') != '50':
        parser.error('먼저 source scripts/pen_env.bash')
    try:
        run(args.stage)
    except (KeyboardInterrupt, EOFError):
        print('작업자가 멈춤')
        raise SystemExit(1) from None
    except (ValueError, RuntimeError, OSError) as error:
        print(f'중단: {error}')
        raise SystemExit(1) from error


def run(stage):
    """로봇 잠금을 잡고, 자동 모드의 대기 상태일 때만 진행한다."""
    import rclpy
    from assistant_robot.pen_path import require
    from assistant_robot.pen_real import RG2, Arm
    from dsr_msgs2 import srv
    from rclpy.signals import SignalHandlerOptions
    cfg = yaml.safe_load((CONFIG/'pen_real.yaml').read_text())
    home = yaml.safe_load((CONFIG/'m0609_home.yaml').read_text())
    for name, most in zip(('joint_speed_deg_s', 'joint_acc_deg_s2'), SLOW_JOINT):
        cfg[name] = min(cfg[name], most)
    with (ROOT/'build/pen_real.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        rclpy.init(args=[], signal_handler_options=SignalHandlerOptions.NO)
        node, hand = rclpy.create_node('recover_home'), None
        try:
            arm = Arm(node, cfg)
            arm.ready(cfg['tcp'])
            require(arm.call('system/get_robot_mode', srv.GetRobotMode).robot_mode == 1, '자동 모드가 아님')
            if stage == 'plan':
                joints = arm.call('aux_control/get_current_posj', srv.GetCurrentPosj).pos
                top = plan(joints, arm.pose(), home)
                print('HOME까지 갈 수 있음.', '바로 감' if top is None else f'먼저 높이 {top[2]:.0f} mm까지 올림')
                return
            hand = RG2(node, cfg)
            recover(arm, hand, home)
        finally:
            if hand:
                hand.client.close()
            node.destroy_node()
            rclpy.shutdown()


if __name__ == '__main__':
    main()
