#!/usr/bin/env python3
"""제자리의 지우개를 집어 사용자에게 갖다준다. 움직이기 전마다 Enter를 기다리며, --auto면 기다리지 않는다.

사용법: python3 scripts/eraser_give.py plan     계산만. 이동 없음
        python3 scripts/eraser_give.py cycle    HOME -> 위치 1에서 집기 -> 2 -> 3 -> 4에 놓기 -> HOME
        python3 scripts/eraser_give.py resume   멈춘 위치에서 이어서 끝까지
        뒤에 --at X Y [회전]을 붙이면 잡는 곳(위치 1)만 바뀐다. resume에도 같은 값을 붙인다
지우개를 잡았는지는 확인하지 않는다(작업자 결정). 빈손이어도 끝까지 간다.
돌려놓기는 eraser_return.py
"""
import argparse
import fcntl
import os
import sys
import time

import yaml

import moved_grasp
import pen_pick as common
from board_erase import Tee

ROOT, CONFIG = common.ROOT, common.CONFIG
OPEN_MM, CLOSE_MM, FORCE_N = 96., 25., 40.   # 작업자가 정한 폭과 힘
NAMES = ('grasp', 'lift', 'carry', 'place')  # 위치 1, 2, 3, 4
GRIP = f'{CLOSE_MM:g} mm를 목표로 {FORCE_N:.0f} N으로 닫습니다'

# 형식은 pen_pick.STEPS와 같다. HOME과 위치 3 사이를 바로 가면 연필꽂이 43 mm 옆을 지나므로 위치 2를 거친다.
STEPS = (
    ('open', 'home', 'home', False, '그리퍼를 96 mm로 엽니다'),
    ('J', 'home', 'lift', False, '지우개 위(위치 2)로 갑니다. 가는 길에 물건과 사람이 없어야 합니다'),
    ('S', 'lift', 'grasp', False, '지우개(위치 1)로 내려갑니다'),
    ('close', 'grasp', 'grasp', False, GRIP),
    ('S', 'grasp', 'lift', True, '지우개를 들어 올립니다(위치 2)'),
    ('L', 'lift', 'carry', True, '높이를 유지하며 놓을 곳 위(위치 3)로 옮깁니다'),
    ('S', 'carry', 'place', True, '놓을 곳(위치 4)으로 내려갑니다'),
    ('open', 'place', 'place', True, '그리퍼를 96 mm로 열어 지우개를 놓습니다'),
    ('L', 'place', 'carry', False, '위로 빠집니다(위치 3)'),
    ('L', 'carry', 'lift', False, '연필꽂이를 피해 위치 2로 돌아갑니다'),
    ('J', 'lift', 'home', False, 'HOME으로 갑니다'),
)


def main(steps=STEPS, doc=__doc__, name='eraser_give', pick=('grasp', 'lift')):
    """steps에 적힌 순서대로 한 사이클을 돈다. 돌려놓기도 이 함수를 쓴다. pick은 (잡는 곳, 그 위)다."""
    parser = argparse.ArgumentParser(formatter_class=argparse.RawDescriptionHelpFormatter, description=doc)
    parser.add_argument('stage', choices=('plan', 'cycle', 'resume'))
    parser.add_argument('--auto', action='store_true', help='Enter를 기다리지 않고 이어서 움직인다')
    moved_grasp.add_option(parser)
    args = parser.parse_args()
    if os.getenv('ROS_DOMAIN_ID') != '50':
        parser.error('먼저 source scripts/pen_env.bash')
    common.common.AUTO = args.auto
    if (ROOT/'log').is_dir():
        sys.stdout = Tee(sys.stdout, ROOT/'log/eraser.log')
    print(f'실행: {name} '+' '.join(sys.argv[1:]))
    import rclpy
    from rclpy.signals import SignalHandlerOptions
    from dsr_msgs2 import srv
    from assistant_robot.pen_path import require
    from assistant_robot.pen_real import RG2, Arm
    cfg = dict(yaml.safe_load((CONFIG/'pen_real.yaml').read_text()), open_mm=OPEN_MM, close_mm=CLOSE_MM,
               force_n=FORCE_N, held_mm=None, joint_speed_deg_s=25., joint_acc_deg_s2=30.)
    home = yaml.safe_load((CONFIG/'m0609_home.yaml').read_text())
    poses = yaml.safe_load((CONFIG/'taught_poses.yaml').read_text())
    with (ROOT/'build/pen_real.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        rclpy.init(args=[], signal_handler_options=SignalHandlerOptions.NO)
        node, hand = rclpy.create_node(name), None
        try:
            require(all(poses['eraser_'+k]['tcp_name'] == cfg['tcp'] for k in NAMES), '저장한 자세의 TCP가 다름')
            arm = Arm(node, cfg)
            arm.ready(cfg['tcp'])
            new = moved_grasp.moved(poses, *('eraser_'+k for k in pick), args.at) if args.at else poses
            points = common.plan(arm, home, new, NAMES, steps, 'eraser_')
            if args.at:
                moved_grasp.check_holder(arm, poses, points, steps, 'eraser_', pick)
            if args.stage == 'plan':
                return
            hand = RG2(node, cfg)
            busy, grip, width = hand.read()
            print(f'그리퍼: 신호 {grip}, 폭 {width} mm')
            require(arm.call('system/get_robot_mode', srv.GetRobotMode).robot_mode == 1, '자동 모드가 아님')
            here, first = common.locate(arm, points), 0
            if args.stage == 'cycle':
                require(here == 'home', 'HOME이 아님')
                require(width > 90, '집게가 닫혀 있음. 잡은 것을 받치고 gripper.py open으로 먼저 여세요')
            else:
                # 열린 채 멈췄으면 놓고 돌아가는 쪽으로 이어 간다. 빈손으로 집으러 가는 단계는 cycle로 다시 한다.
                held = width <= 90
                released = next(i for i, s in enumerate(steps) if s[0] == 'open' and s[1] != 'home')+1
                skip = 0 if held else released
                first = skip+common.find_step(here, held, steps[skip:])
                print(f'{here}에서 이어 갑니다: {steps[first][4]}')
            if args.auto:
                print('3초 뒤 자동으로 움직입니다. 멈추려면 Ctrl+C, 위험하면 비상정지', flush=True)
                time.sleep(3)
            common.run(arm, hand, cfg, points, first, steps, check_grip=False)
        except (KeyboardInterrupt, EOFError):
            print('작업자가 멈춤')
            raise SystemExit(1) from None
        except (ValueError, RuntimeError, OSError) as error:
            print(f'중단: {error}')
            raise SystemExit(1) from None
        finally:
            if hand:
                hand.client.close()
            node.destroy_node()
            rclpy.shutdown()


if __name__ == '__main__':
    main()
