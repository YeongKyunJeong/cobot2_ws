#!/usr/bin/env python3
"""직접교시로 잡은 현재 자세를 이름을 붙여 저장한다. 읽기만 하며 로봇과 그리퍼를 움직이지 않는다.

사용법: python3 scripts/save_pose.py book_front_mid        다시 저장: 이름 뒤에 --overwrite
        python3 scripts/save_pose.py --list
"""
import argparse
from pathlib import Path
import re
import time

import numpy as np
import yaml

CONFIG = Path(__file__).resolve().parents[1]/'src/assistant_robot/config'


def approach(front, grasp):
    """앞 자세에서 잡는 자세까지의 이동을 도구 축 방향 거리, 옆으로 벗어난 거리(mm), 회전 차이(도)로 나눈다."""
    from scipy.spatial.transform import Rotation
    a, b = np.array(front, float), np.array(grasp, float)
    ra, rb = (Rotation.from_euler('ZYZ', p[3:], degrees=True) for p in (a, b))
    move, axis = b[:3]-a[:3], ra.apply([0, 0, 1])
    forward = float(move @ axis)
    return forward, float(np.linalg.norm(move-forward*axis)), float(np.degrees((ra.inv()*rb).magnitude()))


def report(poses):
    for name, item in poses.items():
        print(name, 'TCP', item['tcp_base_mm_deg'], '그리퍼 폭', item['gripper_mm'])
        if name.startswith('book_grasp_') and (front := poses.get(name.replace('grasp', 'front'))):
            forward, side, turn = approach(front['tcp_base_mm_deg'], item['tcp_base_mm_deg'])
            print(f'  앞 자세에서 곧게 {forward:.1f} mm, 옆으로 {side:.1f} mm, 회전 {turn:.1f}도')


def read(cfg):
    import rclpy
    from dsr_msgs2 import srv
    from assistant_robot.pen_real import RG2, Arm
    rclpy.init(args=[])
    node = rclpy.create_node('save_pose')
    try:
        arm = Arm(node, cfg)
        if arm.call('tcp/get_current_tcp', srv.GetCurrentTcp).info != cfg['tcp']:
            raise SystemExit('TCP 설정이 다름: '+cfg['tcp']+' 이어야 함')

        def joints():
            return np.array(arm.call('aux_control/get_current_posj', srv.GetCurrentPosj).pos, float)
        before = joints()
        time.sleep(1)
        now, pose = joints(), arm.pose()
        if abs(now-before).max() > .05:
            raise SystemExit('로봇이 움직이는 중. 멈춘 뒤 다시 실행하세요')
        hand = RG2(node, cfg)
        try:
            width = float(hand.read()[2])
        finally:
            hand.client.close()
        return dict(joints_deg=now.round(4).tolist(), tcp_base_mm_deg=np.asarray(pose).round(3).tolist(),
                    gripper_mm=width, tcp_name=cfg['tcp'], saved=time.strftime('%Y-%m-%d %H:%M:%S'))
    finally:
        node.destroy_node()
        rclpy.shutdown()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('name', nargs='?')
    parser.add_argument('--list', action='store_true')
    parser.add_argument('--overwrite', action='store_true')
    parser.add_argument('--file', type=Path, default=CONFIG/'taught_poses.yaml')
    args = parser.parse_args()
    poses = (yaml.safe_load(args.file.read_text()) or {}) if args.file.exists() else {}
    if args.list:
        return report(poses)
    if not args.name or not re.fullmatch(r'[a-z][a-z0-9_]*', args.name):
        parser.error('이름은 영어 소문자, 숫자, _만 사용. 예: book_front_mid')
    if args.name in poses and not args.overwrite:
        parser.error(f'{args.name}은 이미 있음. 바꾸려면 --overwrite')
    poses[args.name] = read(yaml.safe_load((CONFIG/'pen_real.yaml').read_text()))
    args.file.write_text('# 직접교시로 저장한 자세. 위치 mm, 각도 도, 로봇 베이스 기준. scripts/save_pose.py로 만든다.\n'
                         + yaml.safe_dump(poses, sort_keys=False, allow_unicode=True))
    report({k: v for k, v in poses.items() if k.split('_')[-1] == args.name.split('_')[-1]})
    print('저장됨:', args.file)


if __name__ == '__main__':
    main()
