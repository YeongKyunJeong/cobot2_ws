#!/usr/bin/env python3
"""연필꽂이의 일반 펜을 꺼내 갖다주고, 책상의 펜을 연필꽂이에 돌려놓는다. Enter를 기다리지 않고 이어서 움직이고, --ask면 움직이기 전마다 기다린다.

사용법: python3 scripts/pen_pick.py plan     계산만. 이동 없음
        python3 scripts/pen_pick.py cycle    갖다주기: 연필꽂이에서 꺼내 놓을 곳에 놓고 HOME
        python3 scripts/pen_pick.py resume   갖다주기를 멈춘 지점에서 이어서 끝까지
        python3 scripts/pen_pick.py return   돌려놓기: 책상의 펜을 집어 기울여 연필꽂이에 놓고 HOME
        python3 scripts/pen_pick.py resume_return   돌려놓기를 멈춘 지점에서 이어서 끝까지
        뒤에 --at X Y [회전]을 붙이면 잡는 곳만 바뀐다. resume에도 같은 값을 붙인다
"""
import argparse
import fcntl
import os
from pathlib import Path
import sys
import time

import numpy as np
import yaml

import book_pick as common
import moved_grasp
from board_erase import Tee

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT/'src/assistant_robot/config'
OPEN_MM, CLOSE_MM, FORCE_N = 96., 5., 40.   # 작업자가 정한 폭과 힘
NAMES = ('grasp', 'lift', 'carry', 'place')  # 갖다주기 위치 1, 2, 3, 4
BACK_NAMES = ('desk_grasp', 'desk_lift', 'holder_above', 'holder_tilt')  # 돌려놓기 위치 1, 2, 3, 4
HELD_MM = 4.2                              # 펜을 잡고 닫은 폭이 이보다 작으면 빈손이다. 근거는 desk_vision.py의 HELD_MM 줄에 있다.
DESK_MIN_Z_MM = 32.6                        # 책상의 펜을 집는 가장 낮은 TCP 높이. 더 내려가면 안전모드에 빠진다.
SLOW_MM = 60.                              # 높은 곳에서 내려갈 때 마지막에 천천히 내려가는 거리
EXIT_MM = 110.                             # 연필꽂이에 놓은 뒤 집게가 향한 방향의 반대로 빠지는 거리

# (동작, 지금 위치, 갈 위치, 펜을 잡고 있는지, 안내). J는 MoveJ, L은 MoveL, S는 느린 MoveL이다.
STEPS = (
    ('open', 'home', 'home', False, '그리퍼를 96 mm로 엽니다'),
    ('J', 'home', 'lift', False, '펜 위로 갑니다. 가는 길에 물건과 사람이 없어야 합니다'),
    ('S', 'lift', 'grasp', False, '펜으로 내려갑니다. 벌린 손가락이 연필꽂이에 닿지 않아야 합니다'),
    ('close', 'grasp', 'grasp', False, f'{CLOSE_MM:g} mm를 목표로 {FORCE_N:.0f} N으로 닫습니다'),
    ('S', 'grasp', 'lift', True, '펜을 위로 꺼냅니다'),
    ('J', 'lift', 'carry', True, '놓을 곳 위로 옮깁니다'),
    ('S', 'carry', 'place', True, '놓을 곳으로 내려갑니다'),
    ('open', 'place', 'place', True, '그리퍼를 열어 펜을 놓습니다'),
    ('L', 'place', 'carry', False, '위로 빠집니다'),
    ('J', 'carry', 'home', False, 'HOME으로 갑니다'),
)


BACK_STEPS = (
    ('open', 'home', 'home', False, '그리퍼를 96 mm로 엽니다'),
    ('J', 'home', 'desk_lift', False, '책상의 펜 위로 갑니다. 가는 길에 물건과 사람이 없어야 합니다'),
    ('S', 'desk_lift', 'desk_grasp', False, '펜으로 내려갑니다'),
    ('close', 'desk_grasp', 'desk_grasp', False, f'{CLOSE_MM:g} mm를 목표로 {FORCE_N:.0f} N으로 닫습니다'),
    ('S', 'desk_grasp', 'desk_lift', True, '펜을 들어 올립니다'),
    ('J', 'desk_lift', 'holder_above', True, '연필꽂이 위로 옮깁니다'),
    ('S', 'holder_above', 'holder_tilt', True, '펜을 기울이며 연필꽂이로 내려갑니다'),
    ('open', 'holder_tilt', 'holder_tilt', True, '그리퍼를 열어 펜을 놓습니다'),
    ('S', 'holder_tilt', 'exit', False, '집게 방향 그대로 뒤로 빠집니다'),
    ('J', 'exit', 'home', False, 'HOME으로 갑니다'),
)


def find_step(here, held, steps=STEPS):
    """멈춘 위치와 펜을 잡았는지로 이어서 할 단계 번호를 찾는다."""
    for i, (_, start, _, before, _) in enumerate(steps):
        if start == here and before == held:
            return i
    raise ValueError(f'{here}에서 이어서 할 단계가 없음')


TURN_DEG = 100.   # 빈손으로 한 번에 가는 길에서 관절 하나가 도는 한도(도). route_run.py만 집게를 반대로 돌려 잡을 때 잠깐 늘린다.


def plan(arm, home, poses, names=NAMES, steps=STEPS, prefix='pen_'):
    """모든 구간에 팔이 닿는지, 관절이 튀지 않는지 계산으로 검사한다. {이름: (TCP, 관절)}을 반환하며 이동 명령은 없다."""
    from dsr_msgs2 import srv
    from scipy.spatial.transform import Rotation, Slerp
    from assistant_robot.pen_path import angle, require
    from assistant_robot.pen_real import reach

    def fk(q):
        return np.array(arm.call('motion/fkin', srv.Fkin, pos=[float(v) for v in q], ref=0).conv_posx)
    points = {'home': (np.array(home['home_tcp_base_mm_deg'], float), np.array(home['home_joints_deg'], float))}
    for name in names:
        saved = poses[prefix+name]
        pose = np.array(saved['tcp_base_mm_deg'], float)
        q = reach(arm, home, pose)
        got = fk(q)
        require(np.linalg.norm(got[:3]-pose[:3]) < 1 and angle(got, pose) < 1, f'팔이 닿지 않는 위치: {name}')
        require(saved['joints_deg'] is None or abs(q-np.array(saved['joints_deg'])).max() < 2, f'{name}: 찍은 관절값과 다른 자세로 계산됨')
        points[name] = pose, q
    if 'desk_grasp' in points:
        require(points['desk_grasp'][0][2] >= DESK_MIN_Z_MM, f'책상의 펜은 Z {DESK_MIN_Z_MM} mm보다 낮게 집지 않는다')
    if 'holder_tilt' in points:
        pose = common.front_pose(points['holder_tilt'][0], EXIT_MM)
        points['exit'] = pose, reach(arm, home, pose)
    for action, a, b, held, _ in steps:
        if a == b:
            continue
        (start, qa), (end, qb) = points[a], points[b]
        if action == 'J':
            path = [fk(q) for q in np.linspace(qa, qb, 21)]
            # 빈손으로 HOME에 갈 때는 감긴 손목을 푸는 것이라 더 돌아도 된다.
            require(abs(qb-qa).max() <= (100 if held else 180 if b == 'home' else TURN_DEG), f'{a} -> {b} 관절이 너무 많이 돎')
        else:
            turn = Slerp([0, 1], Rotation.from_euler('ZYZ', [start[3:], end[3:]], degrees=True))
            path, last = [], None
            for t in np.linspace(0, 1, 2+int(np.linalg.norm(end[:3]-start[:3])/15)):
                pose = np.r_[start[:3]+t*(end[:3]-start[:3]), turn(t).as_euler('ZYZ', degrees=True)]
                q = reach(arm, home, pose)
                require(np.linalg.norm(fk(q)[:3]-pose[:3]) < 1, f'{a} -> {b} 도중 팔이 닿지 않음')
                require(last is None or abs(q-last).max() < 12, f'{a} -> {b} 도중 관절이 튐')
                path.append(pose)
                last = q
        low = min(p[2] for p in path)
        # 연필꽂이에서 HOME으로 돌 때는 8 mm쯤 내려앉지만 펜을 놓은 높이보다 60 mm 넘게 위다.
        require(low >= min(start[2], end[2])-(10 if a == 'exit' else 5), f'{a} -> {b} 이동 중 높이가 낮음: {low:.0f} mm')
        near = min(np.linalg.norm(p[:2]) for p in path)
        require(near >= 200, f'{a} -> {b} 로봇 몸통과 가까움: {near:.0f} mm')
        print(f'{a:>5} -> {b:<5} {end[:3].round(0).tolist()} 가장 낮은 Z {low:.0f}, 최대 회전 {abs(qb-qa).max():.0f}도')
    return points


class EmptyHand(RuntimeError):
    """닫았지만 물건이 없다. at은 그때 서 있는 위치 이름이다."""

    def __init__(self, text, at):
        super().__init__(text)
        self.at = at


def check_hand(hand, held, least=None):
    """held가 None이면 열려 있는지, (신호, 폭)이면 잡은 뒤로 달라지지 않았는지 본다. least(mm)를 주면 신호 대신 폭만 본다."""
    busy, grip, width = hand.read()
    if held is not None and least is not None:  # 클립처럼 눌리는 곳을 잡으면 옮기면서 더 조인다. 멈출 때까지 기다렸다 폭을 본다.
        until = time.monotonic()+2
        while busy and time.monotonic() < until:
            time.sleep(.1)
            busy, grip, width = hand.read()
    if held is None:
        ok = not busy and not grip and width > 90
    elif least is not None:
        ok = width >= least
    else:
        ok = not busy and grip >= held[0] and abs(width-held[1]) <= 1.5
    if not ok:
        raise RuntimeError(f'그리퍼 상태가 예상과 다름: 신호 {grip}, 폭 {width} mm')


def blend(points, steps, i, limit, stop=False):
    """i번 구간이 끝나는 모서리를 몇 mm 앞에서부터 다음 구간과 이을지 구한다. 0이면 멈춘다.

    그리퍼를 움직이기 전과 물건이나 바닥으로 내려가기 전에는 항상 멈춰서 위치를 확인한다.
    두 구간 가운데 짧은 쪽의 30%까지만 이어서, 다 들어 올리기 전에 옆으로 많이 움직이지 않게 한다.
    """
    if not limit or stop or i+1 >= len(steps) or steps[i][0] not in 'JSL' or steps[i+1][0] not in 'JSL':
        return 0.
    a, b, c = (points[name][0] for name in (*steps[i][1:3], steps[i+1][2]))
    if steps[i+1][0] == 'S' and c[2] <= b[2]:
        return 0.
    radius = min(limit, .3*np.linalg.norm(b[:3]-a[:3]), .3*np.linalg.norm(c[:3]-b[:3]))
    return radius if radius >= 5 else 0.


def slow_from(start, end):
    """곧게 내려가는 길에서 천천히 내려가기 시작할 자세. 짧거나, 내려가면서 기울이면(연필꽂이에 넣기) None이다."""
    from assistant_robot.pen_path import angle
    start, end = np.asarray(start, float), np.asarray(end, float)
    down = start[2]-end[2]
    if down < SLOW_MM+40 or np.linalg.norm(start[:2]-end[:2]) > 20 or angle(start, end) > 5:
        return None
    return np.r_[end[:3]+(start[:3]-end[:3])*SLOW_MM/down, start[3:]]


def run(arm, hand, cfg, points, first=0, steps=STEPS, check_grip=True, least=None, seen=None, watch=None):
    """steps를 first부터 차례로 실행한다. check_grip이 False면 물건을 잡았는지, 놓쳤는지 보지 않는다.

    least(mm)를 주면 잡음 신호 대신 폭이 그보다 큰지로 잡았는지 판단하고, 닫았을 때 빈손이면 EmptyHand를 낸다.
    seen을 주면 들어 올린 직후 불러, False를 반환하면 EmptyHand를 낸다. 카메라로 확인할 때 쓴다.
    watch(eraser_vision.RiseWatch)를 주면 들어 올리는 동안 찍고, 판단은 옮기는 동안 해서 내려놓으러 가기 전에 확인한다.
    cfg에 blend_mm이 있으면 이어도 되는 구간(blend)은 멈추지 않고 지나간다. 확인은 이어진 움직임의 처음과 끝에서 한다.
    """
    _, grip, width = hand.read()
    grabbed = (grip, width) if width <= 90 else None
    if 'close' in [step[0] for step in steps]:
        common.report('grasping')
    radius = [blend(points, steps, i, cfg.get('blend_mm', 0.), bool((seen or watch) and i and steps[i-1][0] == 'close')) for i in range(len(steps))]
    waiting = False                            # 찍어 둔 사진의 판단을 아직 안 봤다.
    for i, (action, a, b, held, text) in enumerate(steps[first:], first):
        going = i > first and radius[i-1] > 0  # 앞 구간에서 멈추지 않고 넘어온 것이다. 늦으면 멈추므로 바로 명령한다.
        if waiting and (action == 'open' or points[b][0][2] < points[a][0][2]-20):  # 내려놓으러 가기 직전. 여기서는 항상 멈춰 있다.
            waiting = False
            if watch.left():
                raise EmptyHand('카메라로 보니 물건이 그대로 있음', a)
            common.report('held', checked=watch.sure)
        if not going:
            last = i
            while radius[last]:
                last += 1
            common.ask(' -> '.join(step[4] for step in steps[i:last+1]))
            arm.ready(cfg['tcp'])
            arm.check_pose(points[a][0])
            arm.check_joints(points[a][1])
        if action == 'open':
            hand.verify_idle()
            hand.command(False)
            grabbed = None
            if held:
                common.report('released', width=cfg.get('open_mm'))
        elif action == 'close':
            common.report('closing')
            hand.command(True, close_only=True)
            _, grip, width = hand.read()
            print(f'닫은 결과: 신호 {grip}, 폭 {width} mm')
            if least is not None:
                if width < least:
                    raise EmptyHand(f'빈손으로 보임: 폭 {width} mm', a)
            elif check_grip and not grip:
                # 목표 폭까지 그냥 닫히면 신호가 없어 빈손과 구분되지 않는다.
                if common.AUTO:
                    raise RuntimeError('잡음 신호가 없음. --ask를 붙여 실행해 눈으로 확인하세요')
                common.ask('잡음 신호가 없습니다. 물건이 꽉 잡혔을 때만 이어 가세요')
            grabbed = grip, width
            if not (seen or watch):
                common.report('held', checked=bool(grip) or least is not None)
        else:
            after = steps[i+1][0] if i+1 < len(steps) else ''  # 보드 지우개는 든 채로 끝난다(desk_vision.BOARD_STEPS).
            if held and after == 'open':
                common.report('placing')
            elif not held and i and steps[i-1][0] == 'open' and steps[i-1][3]:
                common.report('leaving')
            look = check_grip or not held  # 빈손으로 갈 때 집게가 열려 있는지는 항상 본다.
            if look and not going:
                check_hand(hand, grabbed if held else None, least)
            extra = {'radius': radius[i]} if radius[i] else {}
            lifting = watch and i and steps[i-1][0] == 'close'
            if lifting:
                watch.start()
            if action == 'J':
                arm.joint(points[b][1], points[b][0], **extra)
            else:
                rising = points[b][0][2] > points[a][0][2]  # 올라갈 때는 부딪힐 것이 없어 cfg에 적은 값으로 더 빨리 갈 수 있다.
                near = slow_from(points[a][0], points[b][0]) if action == 'S' and 'down_speed_mm_s' in cfg else None
                if near is not None:  # 물건에서 먼 위쪽만 빨리 내려가고, 멈추지 않고 느린 속도로 바꾼다.
                    arm.cfg.update(line_speed_mm_s=cfg['down_speed_mm_s'], line_acc_mm_s2=cfg['free_acc_mm_s2'])
                    arm.line(near, False, radius=15.)
                arm.cfg['line_speed_mm_s'] = cfg.get('free_speed_mm_s', 100.) if action == 'L' else cfg.get('rise_speed_mm_s', 50.) if rising else 50.
                if 'free_acc_mm_s2' in cfg:  # 내려갈 때는 전과 같은 100 mm/s²로 천천히 멈춘다.
                    arm.cfg['line_acc_mm_s2'] = cfg['free_acc_mm_s2'] if action == 'L' or rising else 100.
                arm.line(points[b][0], False, **extra)
                if not extra:
                    arm.check_joints(points[b][1])
            if extra:
                continue
            if lifting:
                waiting = watch.stop()
                if not waiting:                # 올라오면서 못 찍었으면 멈춘 김에 찍는다.
                    if not watch.fallback():
                        raise EmptyHand('카메라로 보니 물건이 그대로 있음', b)
                    common.report('held', checked=False)
            if seen and steps[i-1][0] == 'close' and not seen():
                raise EmptyHand('카메라로 보니 물건이 그대로 있음', b)
            if seen and steps[i-1][0] == 'close':
                common.report('held', checked=True)
            try:
                if look:
                    check_hand(hand, grabbed if held else None, least)
            except RuntimeError as error:
                if not held or after != 'open':
                    raise
                print(f'놓을 곳에 도착하면서 물건이 움직인 것 같음. 이어서 놓습니다. {error}')
    if steps[-1][2] == 'home':
        print('한 사이클 끝. HOME 도착')


def locate(arm, points):
    from assistant_robot.pen_path import angle
    now = arm.pose()
    for name, (pose, _) in points.items():
        if np.linalg.norm(now[:3]-pose[:3]) < .5 and angle(now, pose) < .3:
            return name
    raise ValueError('저장한 위치에 멈춘 것이 아님. 자동으로 이어 가지 않습니다')


def main():
    parser = argparse.ArgumentParser(formatter_class=argparse.RawDescriptionHelpFormatter, description=__doc__)
    parser.add_argument('stage', choices=('plan', 'cycle', 'resume', 'return', 'resume_return'))
    common.add_auto(parser)
    moved_grasp.add_option(parser)
    args = parser.parse_args()
    if os.getenv('ROS_DOMAIN_ID') != '50':
        parser.error('먼저 source scripts/pen_env.bash')
    common.AUTO = args.auto
    if (ROOT/'log').is_dir():
        sys.stdout = Tee(sys.stdout, ROOT/'log/pen_pick.log')
    print('실행: '+' '.join(sys.argv[1:]))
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
        node, hand = rclpy.create_node('pen_pick'), None
        try:
            arm = Arm(node, cfg)
            arm.ready(cfg['tcp'])
            back = 'return' in args.stage
            names, steps = (BACK_NAMES, BACK_STEPS) if back else (NAMES, STEPS)
            if args.at:
                # 위치 1과 2만 바뀐다. 돌려놓기에서는 책상에서 집는 곳이 위치 1이다.
                new = moved_grasp.moved(poses, 'pen_'+names[0], 'pen_'+names[1], args.at)
                points = plan(arm, home, new, names, steps)
                if back:
                    moved_grasp.check_holder(arm, poses, points, steps[:-1], 'pen_', names[:1])
                    moved_grasp.check_holder(arm, poses, points, steps[:2], 'pen_', names[1:2])
            else:
                points = plan(arm, home, poses, names, steps)
            if args.stage == 'plan':
                if args.at:
                    return
                plan(arm, home, poses, BACK_NAMES, BACK_STEPS)
                return
            hand = RG2(node, cfg)
            busy, grip, width = hand.read()
            print(f'그리퍼: 신호 {grip}, 폭 {width} mm')
            require(arm.call('system/get_robot_mode', srv.GetRobotMode).robot_mode == 1, '자동 모드가 아님')
            first = 0
            here = locate(arm, points)
            if args.stage in ('cycle', 'return'):
                require(here == 'home', 'HOME이 아님')
                require(width > 90, '집게가 닫혀 있음. 잡은 것을 받치고 gripper.py open으로 먼저 여세요')
            else:
                first = find_step(here, width <= 90, steps)
                print(f'{here}에서 이어 갑니다: {steps[first][4]}')
            if args.auto:
                print('3초 뒤 자동으로 움직입니다. 멈추려면 Ctrl+C, 위험하면 비상정지', flush=True)
                time.sleep(3)
            # 펜은 잡아도 신호가 없을 때가 많다. 물어볼 사람이 없으면 desk_vision처럼 폭으로 판단한다.
            run(arm, hand, cfg, points, first, steps, least=HELD_MM if args.auto else None)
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
