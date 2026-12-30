#!/usr/bin/env python3
"""저장한 자세에서 책을 잡아 옮겨 놓는 시험. 움직이기 전마다 Enter를 기다리며, --auto면 기다리지 않는다.

사용법: python3 scripts/book_pick.py plan    계산만. 이동 없음
        python3 scripts/book_pick.py open    팔은 그대로 두고 그리퍼만 96 mm로 연다
        python3 scripts/book_pick.py pick    HOME에서 책을 잡는 데까지만
        python3 scripts/book_pick.py cycle   HOME에서 잡기 -> 1 cm 들기 -> 25 cm 빼면서 5 cm까지 올리기 -> 옮기기 -> 놓기
        python3 scripts/book_pick.py resume  책을 잡은 채 멈춘 위치에서 이어서 놓기까지
        python3 scripts/book_pick.py back    잡는 위치에서 책을 놓고 HOME으로
        python3 scripts/book_pick.py home    놓은 위치에서 뒤로, 위로 빠진 뒤 HOME으로
"""
import argparse
import fcntl
import os
from pathlib import Path
import time

import numpy as np
import yaml

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT/'src/assistant_robot/config'
OPEN_MM, CLOSE_MM, FORCE_N = 96., 3., 25.
BACK_MM = 100.       # 책 앞에서 멈추는 거리
# 책 위치에서 곧장 50 mm 올리면 팔이 다 펴져 닿지 않는다. 10 mm만 들고 뒤로 빼면서 나머지를 올린다.
FIRST_LIFT_MM, LIFT_MM, PULL_X_MM = 10., 50., -250.  # 베이스 Z, Z, X
CLEAR_Z_MM = 320.    # 놓은 뒤 HOME으로 돌기 전에 올라가는 높이
MIN_BOOK_MM = 3.5    # 이보다 좁게 닫히면 빈손으로 본다


def settings(cfg):
    """펜 설정 파일은 그대로 두고 책에 쓸 폭, 힘, 느린 속도만 바꾼 사본을 만든다."""
    return dict(cfg, open_mm=OPEN_MM, close_mm=CLOSE_MM, force_n=FORCE_N, held_mm=None,
                joint_speed_deg_s=15., joint_acc_deg_s2=20., line_speed_mm_s=25., line_acc_mm_s2=50.)


def front_pose(grasp, distance=BACK_MM):
    """잡는 자세(mm, ZYZ 도)에서 집게가 향한 방향의 반대로 distance만큼 물러난 자세."""
    from scipy.spatial.transform import Rotation
    grasp = np.asarray(grasp, float)
    axis = Rotation.from_euler('ZYZ', grasp[3:], degrees=True).apply([0, 0, 1])
    return np.r_[grasp[:3]-distance*axis, grasp[3:]]


def targets(poses, name='book_grasp_rough'):
    """저장한 자세로 한 사이클의 모든 TCP 자세(mm, ZYZ 도)를 만든다."""
    grasp, carry, place = (np.array(poses[k]['tcp_base_mm_deg'], float) for k in (name, 'book_carry', 'book_place'))
    lift = grasp+[0, 0, FIRST_LIFT_MM, 0, 0, 0]
    away = front_pose(place)
    return dict(front=front_pose(grasp), grasp=grasp, lift=lift, pull=grasp+[PULL_X_MM, 0, LIFT_MM, 0, 0, 0],
                carry=carry, place=place, away=away, clear=np.r_[away[:2], CLEAR_Z_MM, away[3:]])


# 이동 순서와 방식. J는 MoveJ, L은 MoveL이다.
ROUTE = (('home', 'front', 'J'), ('front', 'grasp', 'L'), ('grasp', 'lift', 'L'), ('lift', 'pull', 'L'),
         ('pull', 'carry', 'J'), ('carry', 'place', 'L'), ('place', 'away', 'L'), ('away', 'clear', 'L'),
         ('clear', 'home', 'J'))


def plan(arm, cfg, home, poses):
    """감기지 않은 관절값을 구하고 모든 구간을 계산으로 검사한다. {이름: (TCP, 관절)}을 반환하며 이동 명령은 없다."""
    from dsr_msgs2 import srv
    from scipy.spatial.transform import Rotation, Slerp
    from assistant_robot.pen_board import segment_distance
    from assistant_robot.pen_path import angle, require
    from assistant_robot.pen_real import reach

    def fk(q):
        return np.array(arm.call('motion/fkin', srv.Fkin, pos=[float(v) for v in q], ref=0).conv_posx)
    points = {}
    for name, pose in poses.items():
        q = reach(arm, home, pose)
        got = fk(q)
        require(np.linalg.norm(got[:3]-pose[:3]) < 1 and angle(got, pose) < 1, f'팔이 닿지 않는 위치: {name}')
        points[name] = pose, q
    points['home'] = np.array(home['home_tcp_base_mm_deg'], float), np.array(home['home_joints_deg'], float)
    pen = np.array(cfg['p2'][:3], float)  # 펜 거치대 쪽에 가까이 가지 않게 한다.
    for a, b, kind in ROUTE:
        (start, qa), (end, qb) = points[a], points[b]
        turn = abs(qb-qa).max()
        require(turn <= 100, f'{a} -> {b} 관절이 너무 많이 돎: {turn:.0f}도')
        if kind == 'J':
            path = [fk(q) for q in np.linspace(qa, qb, 21)]
        else:
            rot = Slerp([0, 1], Rotation.from_euler('ZYZ', [start[3:], end[3:]], degrees=True))
            path, last = [], None
            for t in np.linspace(0, 1, 13):
                pose = np.r_[start[:3]+t*(end[:3]-start[:3]), rot(t).as_euler('ZYZ', degrees=True)]
                q = reach(arm, home, pose)
                got = fk(q)
                require(np.linalg.norm(got[:3]-pose[:3]) < 1, f'{a} -> {b} 도중 팔이 닿지 않음')
                require(last is None or abs(q-last).max() < 15, f'{a} -> {b} 도중 관절이 튐')
                path.append(pose)
                last = q
            require(abs(last-qb).max() < 1, f'{a} -> {b} 관절 형태가 다름')
        low = min(p[2] for p in path)
        require(low >= min(start[2], end[2])-5, f'{a} -> {b} 이동 중 높이가 낮음: {low:.0f} mm')
        gap = min(segment_distance(p[:3], n[:3], pen) for p, n in zip(path, path[1:]))
        require(gap > 60, f'{a} -> {b} 펜 거치대와 가까움: {gap:.0f} mm')
        print(f'{a:>5} -> {b:<5} Move{kind} TCP {end[:3].round(0).tolist()} 관절 {qb.round(0).tolist()} '
              f'가장 낮은 Z {low:.0f}, 최대 회전 {turn:.0f}도')
    return points


AUTO = False  # --auto를 주면 True. 확인 입력만 건너뛰고 위치, 관절, 파지 검사는 그대로 한다.


def report(kind, **values):
    """진행 상황을 알리는 자리. 평소에는 아무 일도 하지 않고, 로봇 서버가 켠 action_bridge.py가 자기 함수로 바꾼다.

    grasping 집으러 감, closing 닫기 시작, held 잡음 확인, placing 놓으러 내려감, released 열어서 놓음, leaving 빈손으로 빠짐
    """


def ask(text):
    if AUTO:
        print(text, flush=True)
        return
    input(f'\n{text}\n비상정지에 손을 두고 Enter, 그만두려면 Ctrl+C: ')


def go(arm, hand, cfg, points, a, b, held):
    """a에 있는지 확인한 뒤 ROUTE에 정한 방식으로 b까지 간다. held면 앞뒤로 책을 잡고 있는지 본다."""
    kind = next(k for x, y, k in ROUTE if (a, b) in ((x, y), (y, x)))  # back은 같은 구간을 거꾸로 간다
    arm.ready(cfg['tcp'])
    arm.check_pose(points[a][0])
    arm.check_joints(points[a][1])
    hand.verify(held)
    pose, joints = points[b]
    if kind == 'J':
        arm.joint(joints, pose)
    else:
        arm.line(pose, False)
        arm.check_joints(joints)
    hand.verify(held)


def pick(arm, hand, cfg, points):
    from assistant_robot.pen_path import require
    arm.check_pose(points['home'][0])
    arm.check_joints(points['home'][1])
    report('grasping')
    ask(f'그리퍼를 {OPEN_MM:.0f} mm로 엽니다')
    hand.command(False)
    ask('책 앞으로 갑니다. 가는 길에 물건과 사람이 없어야 합니다')
    go(arm, hand, cfg, points, 'home', 'front', False)
    ask(f'책으로 {BACK_MM:.0f} mm 들어갑니다. 두 손가락 사이에 책이 있어야 합니다')
    go(arm, hand, cfg, points, 'front', 'grasp', False)
    ask(f'{CLOSE_MM:.0f} mm를 목표로 {FORCE_N:.0f} N으로 닫습니다')
    report('closing')
    hand.command(True, close_only=True)
    _, grip, width = hand.read()
    require(grip == 1 and width >= MIN_BOOK_MM, f'책을 잡지 못함: 신호 {grip}, 폭 {width} mm')
    print(f'책 잡음. 폭 {width} mm')
    report('held', checked=True)


def carry_on(arm, hand, cfg, points, start='grasp'):
    """책을 잡은 채 start부터 놓는 위치까지 옮기고 그리퍼를 연다."""
    steps = (('grasp', 'lift', f'Z로 {FIRST_LIFT_MM:.0f} mm 들어 올립니다'),
                       ('lift', 'pull', f'X로 {PULL_X_MM:.0f} mm 빼면서 책 위치보다 {LIFT_MM:.0f} mm 높은 곳까지 올립니다'),
                       ('pull', 'carry', 'MoveJ로 옮깁니다. 책 끝이 닿을 물건이 없어야 합니다'),
                       ('carry', 'place', 'MoveL로 책 놓을 위치까지 내려갑니다'))
    order = [a for a, _, _ in steps]+['place']
    for a, b, text in steps[order.index(start):]:
        if b == 'place':
            report('placing')
        ask(text)
        go(arm, hand, cfg, points, a, b, True)
    ask(f'그리퍼를 {OPEN_MM:.0f} mm로 열어 책을 놓습니다')
    hand.command(False)
    report('released', width=cfg.get('open_mm'))
    print('한 사이클 끝. HOME으로 가려면 book_pick.py home')


def cycle(arm, hand, cfg, points):
    pick(arm, hand, cfg, points)
    carry_on(arm, hand, cfg, points)


def resume(arm, hand, cfg, points):
    """멈춘 위치가 옮기는 경로의 어느 지점인지 찾고, 책을 잡고 있을 때만 이어서 간다."""
    from assistant_robot.pen_path import angle, require
    now = arm.pose()
    here = [k for k in ('grasp', 'lift', 'pull', 'carry', 'place')
            if np.linalg.norm(now[:3]-points[k][0][:3]) < .5 and angle(now, points[k][0]) < .3]
    require(here, '옮기는 경로의 멈춤 지점이 아님. 자동으로 이어 가지 않습니다')
    arm.check_joints(points[here[0]][1])
    hand.verify(True)
    print('이어서 시작하는 위치:', here[0])
    carry_on(arm, hand, cfg, points, here[0])


def leave(arm, hand, cfg, points, route):
    report('leaving')
    for a, b in zip(route, route[1:]):
        ask(f'{a} -> {b} 로 갑니다')
        go(arm, hand, cfg, points, a, b, False)
    print('HOME 도착')


def back(arm, hand, cfg, points):
    # 손목이 감긴 자세에서는 HOME으로 보내지 않는다.
    arm.check_pose(points['grasp'][0])
    arm.check_joints(points['grasp'][1])
    ask('책을 놓습니다. 책이 넘어지지 않게 받쳐주세요')
    hand.verify_idle()
    hand.command(False)
    leave(arm, hand, cfg, points, ('grasp', 'front', 'home'))


def return_home(arm, hand, cfg, points):
    leave(arm, hand, cfg, points, ('place', 'away', 'clear', 'home'))


def main():
    parser = argparse.ArgumentParser(formatter_class=argparse.RawDescriptionHelpFormatter, description=__doc__)
    parser.add_argument('stage', choices=('plan', 'open', 'pick', 'cycle', 'resume', 'back', 'home'))
    parser.add_argument('--pose', default='book_grasp_rough')
    parser.add_argument('--auto', action='store_true', help='Enter를 기다리지 않고 이어서 움직인다')
    args = parser.parse_args()
    global AUTO
    AUTO = args.auto
    if os.getenv('ROS_DOMAIN_ID') != '50':
        parser.error('먼저 source scripts/pen_env.bash')
    import rclpy
    from rclpy.signals import SignalHandlerOptions
    from dsr_msgs2 import srv
    from assistant_robot.pen_path import require
    from assistant_robot.pen_real import RG2, Arm
    cfg = settings(yaml.safe_load((CONFIG/'pen_real.yaml').read_text()))
    home = yaml.safe_load((CONFIG/'m0609_home.yaml').read_text())
    saved = yaml.safe_load((CONFIG/'taught_poses.yaml').read_text())
    with (ROOT/'build/pen_real.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        rclpy.init(args=[], signal_handler_options=SignalHandlerOptions.NO)
        node = rclpy.create_node('book_pick')
        hand = None
        try:
            require(all(saved[k]['tcp_name'] == cfg['tcp'] for k in (args.pose, 'book_carry', 'book_place')), '저장한 자세의 TCP가 다름')
            arm = Arm(node, cfg)
            arm.ready(cfg['tcp'])
            if args.stage != 'open':
                points = plan(arm, cfg, home, targets(saved, args.pose))
            if args.stage == 'plan':
                return
            hand = RG2(node, cfg)
            print('RG2 (busy, grip, mm)', hand.read())
            if args.stage == 'open':
                ask(f'팔은 그대로 두고 그리퍼만 {OPEN_MM:.0f} mm로 엽니다. 잡고 있는 것이 있으면 받쳐주세요')
                hand.verify_idle()
                hand.command(False)
                print('열림', hand.read())
                return
            require(arm.call('system/get_robot_mode', srv.GetRobotMode).robot_mode == 1, '자동 모드가 아님')
            if AUTO:
                print('3초 뒤 자동으로 움직입니다. 멈추려면 Ctrl+C, 위험하면 비상정지', flush=True)
                time.sleep(3)
            dict(pick=pick, cycle=cycle, resume=resume, back=back, home=return_home)[args.stage](arm, hand, cfg, points)
        except (KeyboardInterrupt, EOFError):
            raise SystemExit('\n작업자가 멈춤')
        except (ValueError, RuntimeError, OSError) as error:
            raise SystemExit(f'book_pick 중단: {error}') from error
        finally:
            if hand:
                hand.client.close()
            node.destroy_node()
            rclpy.shutdown()


if __name__ == '__main__':
    main()
