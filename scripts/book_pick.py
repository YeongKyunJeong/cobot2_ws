#!/usr/bin/env python3
"""저장한 자세에서 책을 잡아 옮겨 놓는 시험. Enter를 기다리지 않고 이어서 움직이고, --ask면 움직이기 전마다 기다린다.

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
# 빠르기. 관절은 (도/s, 도/s²)로 빈손일 때 펜, 지우개와 같고, 책을 들면 절반이다. 직선은 구간마다 (mm/s, 끝에서 천천히 가는 거리 mm)다.
EMPTY_JOINT, HELD_JOINT = (60., 80.), (30., 40.)
LINE_SPEED = {('front', 'grasp'): (60., 40.), ('grasp', 'lift'): (25., 0.), ('lift', 'pull'): (80., 0.), ('carry', 'place'): (80., 40.),
              ('place', 'away'): (60., 0.), ('away', 'clear'): (120., 0.), ('grasp', 'front'): (25., 0.)}
SLOW_MM_S, LINE_ACC = 25., 150.  # 책에 닿거나 책상에 놓기 직전의 속도(전과 같음), 직선 가속(mm/s²)
# 멈추지 않고 이어 가는 곳과 모서리를 자르는 거리(mm). 여기 없는 곳에서는 멈춰서 위치와 집게를 확인한다.
# lift와 pull은 옆 책에 닿지 않게 조금만 자른다. front에서 HOME으로 갈 때는 책 가까이 지나므로 자르지 않는다.
BLEND = dict(lift=3., pull=10., away=30., clear=30.)


def settings(cfg):
    """펜 설정 파일은 그대로 두고 책에 쓸 폭, 힘, 속도만 바꾼 사본을 만든다. blend를 빼면 전처럼 구간마다 멈추고 느리게 간다."""
    return dict(cfg, open_mm=OPEN_MM, close_mm=CLOSE_MM, force_n=FORCE_N, held_mm=None,
                joint_speed_deg_s=15., joint_acc_deg_s2=20., line_speed_mm_s=25., line_acc_mm_s2=50., blend=BLEND)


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


def plan(arm, cfg, home, poses, start=None):
    """감기지 않은 관절값을 구하고 모든 구간을 계산으로 검사한다. {이름: (TCP, 관절)}을 반환하며 이동 명령은 없다.

    start=(이름, (TCP, 관절))을 주면 HOME을 거치지 않고 거기서 바로 책 앞으로 가는 길도 검사한다.
    """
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
    if start:
        points[start[0]] = start[1]
    pen = np.array(cfg['p2'][:3], float)  # 펜 거치대 쪽에 가까이 가지 않게 한다.
    for a, b, kind in ((*(((start[0], 'front', 'J'),) if start else ()), *ROUTE)):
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


AUTO = False  # main이 True로 바꾼다. --ask면 False다. 확인 입력만 건너뛰고 위치, 관절, 파지 검사는 그대로 한다.


def report(kind, **values):
    """진행 상황을 알리는 자리. 평소에는 아무 일도 하지 않고, 로봇 서버가 켠 action_bridge.py가 자기 함수로 바꾼다.

    grasping 집으러 감, closing 닫기 시작, held 잡음 확인, placing 놓으러 내려감, released 열어서 놓음, leaving 빈손으로 빠짐
    """


def add_auto(parser):
    """--ask를 주면 움직이기 전마다 Enter를 기다린다. 안 주면 이어서 움직인다(2026-12-31). --auto는 전에 쓰던 명령도 되게 남겨 두었다."""
    parser.add_argument('--ask', dest='auto', action='store_false', help='움직이기 전마다 Enter를 기다린다')
    parser.add_argument('--auto', action='store_true', default=True, help='안 붙여도 같다')


def ask(text):
    if AUTO:
        print(text, flush=True)
        return
    input(f'\n{text}\n비상정지에 손을 두고 Enter, 그만두려면 Ctrl+C: ')


def move_kind(a, b):
    """a에서 b로 가는 방식. ROUTE에 없는 곳(사진 찍은 자리)에서 책 앞으로 갈 때는 MoveJ다."""
    return next((k for x, y, k in ROUTE if (a, b) in ((x, y), (y, x))), 'J' if b == 'front' else None)  # back은 같은 구간을 거꾸로 간다


def near_end(start, end, slow):
    """곧은 길에서 끝나기 slow mm 전의 자세. 방향도 같은 비율로 돌려 원래 길 위에 있다. 짧은 길이면 None이다."""
    from scipy.spatial.transform import Rotation, Slerp
    length = np.linalg.norm(end[:3]-start[:3])
    if not slow or length < slow+30:
        return None
    t = 1-slow/length
    turn = Slerp([0, 1], Rotation.from_euler('ZYZ', [start[3:], end[3:]], degrees=True))
    return np.r_[start[:3]+t*(end[:3]-start[:3]), turn(t).as_euler('ZYZ', degrees=True)]


def groups(cfg, route):
    """지나갈 위치들을 멈추는 곳에서 나눈다. 묶음 안에서는 멈추지 않고 이어 간다."""
    found, stops = [[route[0]]], cfg.get('blend', {})
    for name in route[1:]:
        found[-1].append(name)
        if name not in stops and name != route[-1]:
            found.append([name])
    return found


def go(arm, hand, cfg, points, route, held):
    """route의 첫 위치에 있는지 확인하고 마지막 위치까지 멈추지 않고 간다. 처음과 끝에서 책을 잡고 있는지(빈손인지) 본다."""
    arm.ready(cfg['tcp'])
    arm.check_pose(points[route[0]][0])
    arm.check_joints(points[route[0]][1])
    hand.verify(held)
    fast = 'blend' in cfg
    for i, (a, b) in enumerate(zip(route, route[1:])):
        pose, joints = points[b]
        # radius를 주면 b에 다 가기 전에 돌아온다. 늦으면 로봇이 멈추므로 다음 명령을 바로 준다.
        extra = {'radius': cfg['blend'][b]} if i+2 < len(route) else {}
        if move_kind(a, b) == 'J':
            if fast:
                cfg['joint_speed_deg_s'], cfg['joint_acc_deg_s2'] = HELD_JOINT if held or a == 'front' else EMPTY_JOINT  # front에서 HOME으로 갈 때는 책 가까이 지난다.
            arm.joint(joints, pose, **extra)
            continue
        if fast:
            speed, slow = LINE_SPEED[a, b]
            cfg.update(line_speed_mm_s=speed, line_acc_mm_s2=LINE_ACC)
            near = near_end(points[a][0], pose, slow)
            if near is not None:
                arm.line(near, False, radius=15.)
                cfg['line_speed_mm_s'] = SLOW_MM_S
        arm.line(pose, False, **extra)
        if not extra:
            arm.check_joints(joints)
    hand.verify(held)


def pick(arm, hand, cfg, points, start='home'):
    """start(HOME이나 사진 찍은 자리)에서 책 앞으로 가서 잡는다."""
    from assistant_robot.pen_path import require
    arm.check_pose(points[start][0])
    arm.check_joints(points[start][1])
    report('grasping')
    busy, grip, width = hand.read()
    if busy or grip or abs(width-OPEN_MM) > 1:  # 이미 열려 있으면 다시 열지 않는다.
        ask(f'그리퍼를 {OPEN_MM:.0f} mm로 엽니다')
        hand.command(False)
    ask('책 앞으로 갑니다. 가는 길에 물건과 사람이 없어야 합니다')
    go(arm, hand, cfg, points, (start, 'front'), False)
    ask(f'책으로 {BACK_MM:.0f} mm 들어갑니다. 두 손가락 사이에 책이 있어야 합니다')
    go(arm, hand, cfg, points, ('front', 'grasp'), False)
    ask(f'{CLOSE_MM:.0f} mm를 목표로 {FORCE_N:.0f} N으로 닫습니다')
    report('closing')
    hand.command(True, close_only=True)
    _, grip, width = hand.read()
    require(grip == 1 and width >= MIN_BOOK_MM, f'책을 잡지 못함: 신호 {grip}, 폭 {width} mm')
    print(f'책 잡음. 폭 {width} mm')
    report('held', checked=True)


CARRY_TEXT = dict(lift=f'Z로 {FIRST_LIFT_MM:.0f} mm 들어 올립니다',
                  pull=f'X로 {PULL_X_MM:.0f} mm 빼면서 책 위치보다 {LIFT_MM:.0f} mm 높은 곳까지 올립니다',
                  carry='MoveJ로 옮깁니다. 책 끝이 닿을 물건이 없어야 합니다', place='MoveL로 책 놓을 위치까지 내려갑니다')


def carry_on(arm, hand, cfg, points, start='grasp'):
    """책을 잡은 채 start부터 놓는 위치까지 옮기고 그리퍼를 연다."""
    order = ('grasp', 'lift', 'pull', 'carry', 'place')
    for route in groups(cfg, order[order.index(start):]) if start != 'place' else ():
        if route[-1] == 'place':
            report('placing')
        ask(' -> '.join(CARRY_TEXT[name] for name in route[1:]))
        go(arm, hand, cfg, points, route, True)
    ask(f'그리퍼를 {OPEN_MM:.0f} mm로 열어 책을 놓습니다')
    hand.command(False)
    report('released', width=cfg.get('open_mm'))
    print('한 사이클 끝. HOME으로 가려면 book_pick.py home')


def cycle(arm, hand, cfg, points, start='home'):
    pick(arm, hand, cfg, points, start)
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
    for part in groups(cfg, route):
        ask(f'{" -> ".join(part)} 로 갑니다')
        go(arm, hand, cfg, points, part, False)
    print('HOME 도착')


def back(arm, hand, cfg, points):
    """잡는 위치나 책 앞에서 멈췄을 때 HOME으로 돌아온다. 잡는 위치면 책을 놓고, 책 앞이면 빈손인지 본 뒤 그대로 온다."""
    now = arm.pose()
    if np.linalg.norm(now[:3]-points['front'][0][:3]) < .5:
        leave(arm, hand, cfg, points, ('front', 'home'))
        return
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
    add_auto(parser)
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
                if AUTO:
                    print('3초 뒤 엽니다. 멈추려면 Ctrl+C', flush=True)
                    time.sleep(3)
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
