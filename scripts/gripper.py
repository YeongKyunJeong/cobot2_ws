#!/usr/bin/env python3
"""팔은 그대로 두고 그리퍼만 열거나 닫는다. 직접교시로 자세를 찍을 때 쓴다.

사용법: python3 scripts/gripper.py open           96 mm로 열기
        python3 scripts/gripper.py close          3 mm를 목표로 20 N으로 닫기. 물체 폭에서 멈춘다
        python3 scripts/gripper.py close --force 10
        python3 scripts/gripper.py status         읽기만
"""
import argparse
import fcntl
import os
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def settings(cfg, force):
    """펜 설정은 그대로 두고 집게 폭(mm)과 힘(N)만 바꾼 사본을 만든다."""
    if not 3 <= force <= 40:
        raise ValueError('힘은 3~40 N')
    return dict(cfg, open_mm=96., close_mm=3., force_n=float(force), held_mm=None)


def main():
    parser = argparse.ArgumentParser(formatter_class=argparse.RawDescriptionHelpFormatter, description=__doc__)
    parser.add_argument('action', choices=('open', 'close', 'status'))
    parser.add_argument('--force', type=float, default=20.)
    args = parser.parse_args()
    if os.getenv('ROS_DOMAIN_ID') != '50':
        parser.error('먼저 source scripts/pen_env.bash')
    import rclpy
    from assistant_robot.pen_real import RG2
    try:
        cfg = settings(yaml.safe_load((ROOT/'src/assistant_robot/config/pen_real.yaml').read_text()), args.force)
        with (ROOT/'build/pen_real.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)  # 다른 로봇 명령과 동시에 쓰지 않는다.
            rclpy.init(args=[])
            node, hand = rclpy.create_node('gripper_tool'), None
            try:
                hand = RG2(node, cfg)
                if args.action != 'status':
                    hand.verify_idle()
                    hand.command(args.action == 'close', close_only=args.action == 'close')
                _, grip, width = hand.read()
                print(f'폭 {width} mm, 잡음 신호 {grip}')
            finally:
                if hand:
                    hand.client.close()
                node.destroy_node()
                rclpy.shutdown()
    except (ValueError, RuntimeError, OSError) as error:
        raise SystemExit(f'gripper 중단: {error}') from error


if __name__ == '__main__':
    main()
