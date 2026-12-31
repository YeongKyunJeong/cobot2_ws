#!/usr/bin/env python3
"""마카를 집어 수식을 쓰고 거치대에 돌려놓은 뒤 HOME으로 간다. **실제 로봇이 움직인다.** 움직이기 전마다 Enter를 기다리고, --auto면 기다리지 않는다.

사용법: python3 scripts/board_write.py plan -- '2x=8' 'x=4'    계산만. 이동 없음
        python3 scripts/board_write.py cycle -- '2x=8' 'x=4'   HOME에서 집기 -> 들기 -> 쓰기 -> 돌려놓기 -> HOME

pen_write.bash와 같은 순서를 pen_real의 함수로 한 프로세스에서 한다. 로봇 서버의 WRITE 요청도 이 파일을 쓴다.
글자, 보드 범위, 팔이 닿는지는 마카를 집기 전에 모두 검사한다. 보드가 비었는지는 사람이 본다.
"""
import argparse
import fcntl
import os
import time

import yaml

import book_pick as common

ROOT, CONFIG = common.ROOT, common.CONFIG


def canceled():
    """쓰는 도중 그만둘지 반환한다. 평소에는 False이고, 로봇 서버가 켠 action_bridge.py가 자기 함수로 바꾼다."""
    return False


class Stopped(Exception):
    """쓰는 도중 취소를 받았다. 펜촉은 보드에서 떨어져 있다."""


def make_tools(node, cfg, answer):
    """쓰기 시작한 때와 그리퍼 동작을 알리는 (팔, 그리퍼)를 만든다. answer는 답을 쓰기 시작하는 획의 순번(0부터)이다."""
    from assistant_robot.pen_real import RG2, Arm

    class Pen(Arm):
        """획마다 펜촉을 내리기 직전에 진행을 알리고 취소를 확인하는 팔."""

        landed = 0  # 지금까지 펜촉을 내린 횟수

        def line(self, target, slow, radius=0.):
            """직선으로 간다. slow는 execute()가 펜촉을 보드에 내릴 때만 준다."""
            if slow:
                if canceled():
                    raise Stopped
                for number, name in ((0, 'writing'), (answer, 'answering')):
                    if self.landed == number:
                        common.report(name)
                self.landed += 1
            super().line(target, slow, radius)

    class Hand(RG2):
        """마카를 쥐기 시작한 때와 놓은 때를 알리는 그리퍼."""

        held = False  # 마카를 쥔 것을 확인했는지

        def command(self, held, *, close_only=False):
            """닫거나 연다. 놓은 뒤에는 바로 빠져나오므로 함께 알린다."""
            if held:
                common.report('closing')
            super().command(held, close_only=close_only)
            if self.held and not held:
                self.held = False
                common.report('released', width=cfg['open_mm'])
                common.report('leaving')
    return Pen(node, cfg), Hand(node, cfg)


def write(arm, hand, cfg, home, steps, joints):
    """검사를 마친 steps(pen_path.generate)로 한 사이클을 한다. 취소를 받으면 남은 획을 버리고 마카를 돌려놓는다."""
    from assistant_robot import pen_real as pen

    def go(stage, route=None):
        """pen_real의 한 단계를 그대로 실행한다."""
        steps = route or pen.stage_steps(stage, cfg, home)
        pen.execute(arm, hand, cfg, home, steps, stage=stage, joints=joints)
    common.report('grasping')
    common.ask('마카를 집으러 갑니다. 가는 길에 사람과 물건이 없고, 보드가 비어 있어야 합니다')
    go('pick_pen')
    hand.held = True
    common.report('held', checked=True)
    common.ask('마카를 들어 올립니다. 곧게 잡혔는지 보세요')
    go('lift_pen')
    done = False
    if not canceled():
        common.ask('보드로 가서 씁니다. 보드 위에 손과 물건이 없어야 합니다')
        try:
            go('board', pen.board_only(steps))
            done = True
        except Stopped:
            print('취소를 받아 쓰기를 멈추고 마카를 돌려놓습니다', flush=True)
            arm.zone = 'line'
            pen.board_move('board_back', arm, hand, cfg, home, joints, arm.pose())
    common.report('placing')
    common.ask('마카를 거치대에 돌려놓고 HOME으로 갑니다')
    go('return_pen')
    print('한 사이클 끝. HOME 도착' if done else '다 쓰지 않고 끝냄. HOME 도착', flush=True)


def main():
    """경로를 계산하고, cycle이면 장비 상태를 확인한 뒤 쓴다."""
    parser = argparse.ArgumentParser(
        formatter_class=argparse.RawDescriptionHelpFormatter, description=__doc__)
    parser.add_argument('stage', choices=('plan', 'cycle'))
    parser.add_argument('lines', nargs='+', help='쓸 수식. 한 줄에 하나씩')
    parser.add_argument('--auto', action='store_true', help='Enter를 기다리지 않고 이어서 움직인다')
    args = parser.parse_args()
    common.AUTO = args.auto
    if args.stage == 'cycle' and os.getenv('ROS_DOMAIN_ID') != '50':
        parser.error('먼저 source scripts/pen_env.bash')
    try:
        run(args.stage, args.lines)
    except (KeyboardInterrupt, EOFError):
        print('작업자가 멈춤')
        raise SystemExit(1) from None
    except (ValueError, RuntimeError, OSError) as error:
        print(f'중단: {error}')
        raise SystemExit(1) from None


def run(stage, lines):
    """설정을 읽어 경로를 만들고, cycle이면 로봇 잠금을 잡고 한 사이클을 한다."""
    from assistant_robot.pen_path import generate, require
    from assistant_robot.pen_route import pen_strokes
    cfg = yaml.safe_load((CONFIG/'pen_real.yaml').read_text())
    home = yaml.safe_load((CONFIG/'m0609_home.yaml').read_text())
    steps = generate(cfg, home, lines)
    # 획의 수는 글자 크기와 관계없으므로 마지막 줄만 따로 세면 답이 시작되는 획을 알 수 있다.
    total, last = len(pen_strokes(lines, cfg)), len(pen_strokes(lines[-1:], cfg))
    print(f'{len(lines)}줄, {total}획. 답은 {total-last+1}번째 획부터', flush=True)
    if stage == 'plan':
        return
    require(cfg['verified'] is True, 'verify measured setup first')
    import rclpy
    from dsr_msgs2 import srv
    from rclpy.signals import SignalHandlerOptions
    from assistant_robot.pen_real import check_reach, pickup_joints
    with (ROOT/'build/pen_real.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        rclpy.init(args=[], signal_handler_options=SignalHandlerOptions.NO)
        node, hand = rclpy.create_node('board_write'), None
        try:
            arm, hand = make_tools(node, cfg, total-last)
            arm.ready(cfg['tcp'])
            require(not node.count_services('/onrobot/sendCommand'), 'RG2 driver conflict')
            mode = arm.call('system/get_robot_mode', srv.GetRobotMode).robot_mode
            require(mode == 1, '자동 모드가 아님')
            arm.check_home(home)
            hand.verify(False, initial=True)
            joints = pickup_joints(arm, cfg, home)
            check_reach(arm, home, steps)
            if common.AUTO:
                print('3초 뒤 자동으로 움직입니다. 멈추려면 Ctrl+C, 위험하면 비상정지', flush=True)
                time.sleep(3)
            write(arm, hand, cfg, home, steps, joints)
        finally:
            if hand:
                hand.client.close()
            node.destroy_node()
            rclpy.shutdown()


if __name__ == '__main__':
    main()
