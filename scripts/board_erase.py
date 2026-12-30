#!/usr/bin/env python3
"""보드 지우개를 집어 ㄹ자로 지우고 제자리에 돌려놓는다. 움직이기 전마다 Enter를 기다리며, --auto면 기다리지 않는다.

사용법: python3 scripts/board_erase.py plan      계산만. 이동 없음
        python3 scripts/board_erase.py measure   순응제어로 닿는 높이 재기. 끝나면 지우개를 잡은 채 보드 위에서 기다린다
        python3 scripts/board_erase.py cycle     잰 높이로 ㄹ자 지우기 -> 돌려놓기 -> HOME
        python3 scripts/board_erase.py finish    지우개를 잡은 채 멈췄을 때 들어 올려 돌려놓고 HOME으로

measure와 cycle은 HOME에서 집게가 열려 있으면 집는 것부터, 이미 잡고 있으면(HOME이나 보드 위) 바로 시작한다.
순응제어는 measure에서만 쓴다. 지울 때는 잰 높이를 따라 위치 제어로 움직인다.
"""
import argparse
import fcntl
import os
import sys
from pathlib import Path
import time

import numpy as np
import yaml

import book_pick as common

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT/'src/assistant_robot/config'
HEIGHTS = CONFIG/'board_eraser.yaml'
CLOSE_MM, FORCE_N = 42.5, 40.  # 작업자가 정한 닫는 폭과 힘. 지우개가 잘 잡힌 상태에서 읽은 폭이다.
LIFT_MM = 50.                  # 집은 뒤 드는 높이
OVER_MM = 25.                  # 보드 위에서 드는 높이. 오른쪽 끝은 더 높이면 팔이 다 펴진다.
ROWS = 7                       # ㄹ자 가로 획 수. 왼쪽에서 시작해 오른쪽에서 끝나려면 홀수여야 한다.
PRESS_N, LIMIT_N = 5., 35.     # 높이를 잴 때 누르는 힘, 지우다 멈추는 힘
DEEPER_MM = 1.9                # 지울 때 잰 높이보다 더 누르는 깊이. 가장 센 곳이 20 N쯤 되게 맞춘 계산값이다(2.7이면 25 N). 1 mm에서 최대 14 N, 1 mm 더 누를 때마다 자리에 따라 2~7 N 늘었다.
TOUCH_N = 1.5                  # 보드에 댔을 때 이보다 약하면 지우개가 없다고 본다
TRAVEL_MM_S, WIPE_MM_S, SLOW_MM_S = 100., 120., 15.  # 이동, 지우기, 보드에 대기. 150으로 올린 첫 실행에서 충돌 알람 7060으로 멈췄다(2026-12-30).
LIFT_MM_S = 50.                # 지우개로 내려가고 들어 올리는 속도
CORNERS = ('first_start', 'first_end', 'last_start', 'last_end')


def zigzag(corners, heights, rows=ROWS):
    """네 모서리의 XY와 잰 높이로 ㄹ자 꼭짓점(mm)을 만든다. 줄 사이 높이는 모서리 사이를 고르게 나눈다."""
    if rows < 3 or rows % 2 == 0:
        raise ValueError('줄 수는 3 이상 홀수')
    a, b, c, d = (np.r_[np.asarray(p, float)[:2], h] for p, h in zip(corners, heights))
    points = []
    for i, t in enumerate(np.linspace(0, 1, rows)):
        left, right = a+t*(c-a), b+t*(d-b)
        points += [left, right] if i % 2 == 0 else [right, left]
    return np.array(points)


def check_heights(found, expected):
    """잰 높이(모서리 4개, 가운데)가 찍은 높이나 서로와 너무 다르면 거부한다."""
    found, expected = np.asarray(found, float), np.asarray(expected, float)
    if found.shape != (5,) or not np.isfinite(found).all():
        raise ValueError('잰 높이가 5개가 아님')
    if abs(found-expected).max() > 10:
        raise ValueError(f'찍은 높이와 10 mm 넘게 다름: {(found-expected).round(1).tolist()}')
    bend = found[4]-found[:4].mean()
    if abs(bend) > 1.5:
        raise ValueError(f'가운데가 모서리 평균과 {bend:.1f} mm 다름. 지우개가 기울었거나 보드가 휨')


class Tee:
    """화면에 나오는 글을 시각과 함께 log/board_erase.log에도 남긴다."""
    def __init__(self, screen, path):
        self.screen, self.file = screen, path.open('a', encoding='utf-8')

    def write(self, text):
        self.screen.write(text)
        if text.strip():
            self.file.write(time.strftime('%m-%d %H:%M:%S ')+text.strip()+'\n')
            self.file.flush()

    def flush(self):
        self.screen.flush()


class Eraser:
    def __init__(self, arm, hand, cfg, home, poses):
        self.arm, self.hand, self.cfg, self.home = arm, hand, cfg, home
        self.grasp = np.array(poses['board_eraser_grasp']['tcp_base_mm_deg'], float)
        self.corners = np.array([poses['board_wipe_'+k]['tcp_base_mm_deg'] for k in CORNERS], float)
        # 첫 획 끝점은 다른 점보다 약 5 mm 높게 찍혔다. 펜으로 잰 보드 기울기에 네 점의 중앙값을 더해 예상 높이로 쓴다.
        surface = np.array(cfg['surface'], float)
        slope = np.linalg.lstsq(np.c_[surface[:, :2], np.ones(len(surface))], surface[:, 2], rcond=None)[0][:2]
        spots = np.vstack([self.corners[:, :2], self.corners[:, :2].mean(axis=0)])
        self.heights = spots@slope+np.median(self.corners[:, 2]-self.corners[:, :2]@slope)
        self.turn = self.corners[0, 3:]  # 네 모서리에서 찍은 기울기 차이가 0.5도 이내라 하나로 쓴다.
        self.above = self.grasp+[0, 0, LIFT_MM, 0, 0, 0]
        self.held = None  # (잡음 신호, 폭 mm)
        self.above_joints = None
        self.force_check = False  # cycle은 보드에 댄 힘으로 지우개가 있는지 확인하므로 신호 없이도 자동으로 이어 간다.

    def pose(self, xyz):
        return np.r_[xyz, self.turn]

    def expected(self):
        return self.heights

    def check_held(self):
        """지우개를 잡은 뒤 폭이나 신호가 달라지면 놓친 것으로 본다."""
        busy, grip, width = self.hand.read()
        if busy or grip < self.held[0] or abs(width-self.held[1]) > 2:
            raise RuntimeError(f'지우개를 놓친 것 같음: 신호 {grip}, 폭 {width} mm')

    def move(self, target, speed, slow=False):
        self.arm.ready(self.cfg['tcp'])
        if self.held:
            self.check_held()
        from dsr_msgs2 import srv
        self.arm.motion('motion/move_line', srv.MoveLine, pos=[float(v) for v in target], vel=[float(speed), 20.],
                        acc=[80., 20.] if slow else [250., 40.], ref=0, mode=0, sync_type=0)
        self.arm.check_pose(np.asarray(target))

    def push(self):
        """보드가 지우개를 위로 미는 힘(N). 세 번 읽은 중앙값이다."""
        from dsr_msgs2 import srv
        values = []
        for _ in range(3):
            time.sleep(.05)
            values.append(self.arm.call('aux_control/get_tool_force', srv.GetToolForce, ref=0).tool_force[2])
        return float(np.median(values))

    def pick(self):
        self.arm.check_home(self.home)
        common.ask('그리퍼를 96 mm로 엽니다')
        self.hand.command(False)
        common.ask('지우개 5 cm 위로 갑니다. 가는 길에 물건과 사람이 없어야 합니다')
        self.arm.ready(self.cfg['tcp'])
        self.arm.joint(self.above_joints, self.above)
        common.ask('지우개로 내려갑니다. 지우개가 두 손가락 사이에 있어야 합니다')
        self.move(self.grasp, LIFT_MM_S, slow=True)
        common.ask(f'{CLOSE_MM:g} mm를 목표로 {FORCE_N:.0f} N으로 닫습니다')
        self.hand.command(True, close_only=True)
        _, grip, width = self.hand.read()
        print(f'닫은 결과: 신호 {grip}, 폭 {width} mm')
        if not grip:
            # 목표 폭까지 그냥 닫히면 신호가 없다. 헐겁거나 빈손일 수 있어 사람이 확인해야만 이어 간다.
            if common.AUTO and not self.force_check:
                raise RuntimeError('잡음 신호가 없음. --auto 없이 실행해 눈으로 확인하세요')
            common.ask('잡음 신호가 없습니다. 지우개가 흔들리지 않게 꽉 잡혔을 때만 이어 가세요')
        self.held = grip, width
        common.ask(f'Z로 {LIFT_MM:.0f} mm 들어 올립니다')
        self.move(self.above, LIFT_MM_S, slow=True)

    def over(self, xyz):
        """들어 올린 높이에서 xyz 바로 위로 간다."""
        self.move(self.pose([xyz[0], xyz[1], self.travel()]), TRAVEL_MM_S)

    def travel(self):
        return float(self.expected().max()+OVER_MM)

    def probe(self, xy, expected):
        """순응제어로 천천히 내려가 PRESS_N으로 눌리는 TCP 높이(mm)를 잰다. 올라온 뒤 순응제어를 끝낸다."""
        from dsr_msgs2 import srv
        top = expected+12

        def step(z):
            self.arm.ready(self.cfg['tcp'])
            self.arm.motion('motion/move_line', srv.MoveLine, pos=[float(v) for v in self.pose([*xy, z])],
                            vel=[8., 5.], acc=[40., 10.], ref=0, mode=0, sync_type=0)
        self.over(xy)
        self.move(self.pose([*xy, top]), SLOW_MM_S, slow=True)
        self.arm.call('force/task_compliance_ctrl', srv.TaskComplianceCtrl,
                      stx=[float(v) for v in self.cfg['probe_stiffness']], ref=0, time=.5)
        found, z = None, top
        try:
            time.sleep(.7)
            base = self.push()
            while z > expected-8:
                z -= 2. if z-2 >= expected+7 else .5
                step(z)
                force = self.push()-base
                actual = float(self.arm.pose()[2])
                print(f'  목표 {z:.1f}, 실제 {actual:.1f} mm, 힘 {force:.1f} N', flush=True)
                if force > LIMIT_N:
                    break
                if force >= PRESS_N:
                    found = actual
                    break
            step(z+5)
            left = self.push()-base
            step(top)  # 눌린 채로 순응제어를 끄지 않는다.
        finally:
            self.arm.call('force/release_compliance_ctrl', srv.ReleaseComplianceCtrl)
        self.check_held()
        if found is None:
            raise RuntimeError('정한 범위에서 보드에 닿지 않았거나 힘이 너무 큼')
        if left > PRESS_N*.5:
            raise RuntimeError(f'5 mm 들어도 힘이 {left:.1f} N 남음. 보드 접촉이 아님')
        # 순응제어를 끝내면 조금 밀린 채 멈추므로 그 자리에서 곧게 들어 올린다.
        now = self.arm.pose()
        if np.linalg.norm(now[:3]-self.pose([*xy, top])[:3]) > 3:
            raise RuntimeError('측정 뒤 위치가 3 mm 넘게 벗어남')
        self.over(xy)
        return found

    def at_home(self):
        joints = np.array(self.home['home_joints_deg'], float)
        return abs(np.array(self.arm.joints())-joints).max() < .5

    def begin(self):
        """HOME에서 집게가 열려 있으면 지우개를 집고, 이미 잡고 있으면 집는 단계를 건너뛴다."""
        if not self.at_home():
            return self.raise_up()
        _, grip, width = self.hand.read()
        if width > 90:
            return self.pick()
        # 닫힌 채 HOME에 있으면 지우개를 잡고 있을 수 있으므로 열지 않는다.
        if abs(width-CLOSE_MM) > 2:
            raise RuntimeError(f'집게 폭 {width} mm. 지우개를 잡은 폭이 아님. gripper.py open으로 먼저 여세요')
        if common.AUTO and not grip and not self.force_check:
            raise RuntimeError('잡음 신호가 없음. --auto 없이 실행해 눈으로 확인하세요')
        common.ask(f'집게 폭 {width} mm. 지우개를 잡고 있을 때만 이어 가세요. 집는 단계를 건너뛰고 지우개 자리 위로 갑니다')
        self.held = grip, width
        self.arm.ready(self.cfg['tcp'])
        self.arm.joint(self.above_joints, self.above)

    def measure(self):
        self.begin()
        common.ask('보드 위로 가서 순응제어로 네 모서리와 가운데 높이를 잽니다')
        expected, found = self.expected(), []
        for i, xy in enumerate([*self.corners[:, :2], self.corners[:, :2].mean(axis=0)]):
            print(f'{i+1}/5 점', np.round(xy).tolist(), flush=True)
            found.append(self.probe(xy, expected[i]))
        print('잰 높이 mm (첫 획 시작, 첫 획 끝, 마지막 획 시작, 마지막 획 끝, 가운데):', np.round(found, 2).tolist())
        check_heights(found, expected)
        HEIGHTS.write_text('# 보드 지우개가 닿는 TCP 높이(mm). scripts/board_erase.py measure가 순응제어로 잰 값이다.\n'
                           '# 순서: 첫 획 시작, 첫 획 끝, 마지막 획 시작, 마지막 획 끝, 가운데\n'
                           + yaml.safe_dump(dict(heights_mm=[round(v, 3) for v in found], press_n=PRESS_N,
                                                 measured=time.strftime('%Y-%m-%d %H:%M:%S')), sort_keys=False))
        print('저장됨:', HEIGHTS)
        print('지우개를 잡은 채 보드 위에서 기다립니다. 다음은 cycle(지우기) 또는 finish(돌려놓기)')

    def cycle(self, heights):
        self.force_check = True
        self.begin()
        path = [self.pose(p) for p in zigzag(self.corners, heights[:4])]
        path.append(path[-2])  # 마지막 획은 다른 획과 겹치지 않으므로 반대로 한 번 더 지운다.
        common.ask('보드 위로 갑니다')
        self.over(path[0])
        # 힘의 기준은 보드에 확실히 안 닿은 20 mm 위에서 잡는다.
        self.move(path[0]+[0, 0, 20, 0, 0, 0], LIFT_MM_S, slow=True)
        base = self.push()
        common.ask(f'보드에 대고 ㄹ자로 {ROWS}줄 지우고 마지막 줄은 한 번 더 되돌아옵니다. 보드 위에 다른 물건이 없어야 합니다')
        self.move(path[0], SLOW_MM_S, slow=True)
        for i, target in enumerate(path[1:], 1):
            force = self.push()-base
            print(f'{"마지막 줄 되돌아오기" if i == 2*ROWS else f"{(i+1)//2}/{ROWS}줄"}, 누르는 힘 {force:.1f} N', flush=True)
            if i == 1 and force < TOUCH_N:
                self.over(self.arm.pose())
                raise RuntimeError(f'보드에 댔는데 힘이 {force:.1f} N뿐임. 지우개를 놓쳤거나 덜 내려온 것 같음')
            if force > LIMIT_N:
                self.over(self.arm.pose())
                raise RuntimeError(f'누르는 힘 {force:.1f} N이 {LIMIT_N:.0f} N을 넘어 들어 올림. finish로 돌려놓으세요')
            self.move(target, WIPE_MM_S)
        self.finish()

    def raise_up(self):
        """지우개를 잡은 채 지우는 영역이나 지우개 자리에 있을 때만 곧게 들어 올린다."""
        from assistant_robot.pen_path import angle
        now = self.arm.pose()
        low, high = self.corners[:, :2].min(axis=0)-5, self.corners[:, :2].max(axis=0)+5
        on_board = np.all(now[:2] >= low) and np.all(now[:2] <= high) and angle(now, self.pose(now[:3])) < 3
        at_grasp = np.linalg.norm(now[:2]-self.grasp[:2]) < 3 and angle(now, self.grasp) < 3
        if not (on_board or at_grasp) or now[2] < min(self.grasp[2], self.expected().min()-10)-1:
            raise RuntimeError('지우는 영역이나 지우개 자리가 아님. 자동으로 돌려놓지 않습니다')
        if self.held is None:
            _, grip, width = self.hand.read()
            common.ask(f'지우개를 잡고 있어야 합니다. 지금 신호 {grip}, 폭 {width} mm')
            self.held = grip, width
        up = now.copy()
        up[2] = max(now[2], self.travel() if on_board else self.above[2])
        if up[2]-now[2] > .5:
            common.ask('곧게 들어 올립니다')
            self.move(up, LIFT_MM_S, slow=True)

    def finish(self):
        """들어 올린 뒤 지우개를 제자리에 놓고 HOME으로 간다."""
        self.raise_up()
        common.ask('지우개 자리로 돌아갑니다')
        self.move(self.above, TRAVEL_MM_S)
        common.ask('지우개를 내려놓고 엽니다')
        self.move(self.grasp, LIFT_MM_S, slow=True)
        self.held = None
        self.hand.verify_idle()
        self.hand.command(False)
        common.ask('위로 빠져 HOME으로 갑니다')
        self.move(self.above, LIFT_MM_S, slow=True)
        self.arm.check_joints(self.above_joints)
        self.arm.ready(self.cfg['tcp'])
        self.arm.joint(np.array(self.home['home_joints_deg'], float), np.array(self.home['home_tcp_base_mm_deg'], float))
        print('HOME 도착')

    def plan(self, heights):
        """모든 구간에 팔이 닿는지, 관절이 튀지 않는지, 낮게 지나가지 않는지 계산으로 검사한다. 이동 명령은 없다."""
        from dsr_msgs2 import srv
        from scipy.spatial.transform import Rotation, Slerp
        from assistant_robot.pen_path import require
        from assistant_robot.pen_real import reach

        def fk(q):
            return np.array(self.arm.call('motion/fkin', srv.Fkin, pos=[float(v) for v in q], ref=0).conv_posx)
        q0 = np.array(self.home['home_joints_deg'], float)
        self.above_joints = reach(self.arm, self.home, self.above)
        require(abs(self.above_joints-q0).max() <= 60, 'HOME에서 관절이 너무 많이 돎')
        low = min(fk(q)[2] for q in np.linspace(q0, self.above_joints, 15))
        require(low >= self.above[2]-5, f'HOME에서 내려가는 길이 낮음: {low:.0f} mm')
        path = [self.pose(p) for p in zigzag(self.corners, heights[:4])]
        lift = [np.r_[p[:2], self.travel(), p[3:]] for p in (path[0], path[1], path[-2], path[-1])]
        lines = [(self.above, self.grasp), (self.above, lift[0]), *zip(lift, lift[1:]), (lift[-1], self.above)]
        lines += [(p, p-[0, 0, OVER_MM+8, 0, 0, 0]) for p in lift]+list(zip(path, path[1:]))
        for start, end in lines:
            turn = Slerp([0, 1], Rotation.from_euler('ZYZ', [start[3:], end[3:]], degrees=True))
            last = None
            for t in np.linspace(0, 1, 2+int(np.linalg.norm(end[:3]-start[:3])/20)):
                pose = np.r_[start[:3]+t*(end[:3]-start[:3]), turn(t).as_euler('ZYZ', degrees=True)]
                q = reach(self.arm, self.home, pose)
                require(np.linalg.norm(fk(q)[:3]-pose[:3]) < 1, f'팔이 닿지 않는 위치 {pose[:3].round().tolist()}')
                require(last is None or abs(q-last).max() < 12, f'관절이 튐 {pose[:3].round().tolist()}')
                last = q
        gap = np.linalg.norm(self.corners[2, :2]-self.corners[0, :2])/(ROWS-1)
        length = np.linalg.norm(np.diff([p[:3] for p in path], axis=0), axis=1).sum()
        print(f'경로 검사 통과. {ROWS}줄, 줄 간격 {gap:.0f} mm, 지우는 길이 {length/1000:.1f} m')


def main():
    parser = argparse.ArgumentParser(formatter_class=argparse.RawDescriptionHelpFormatter, description=__doc__)
    parser.add_argument('stage', choices=('plan', 'measure', 'cycle', 'finish'))
    parser.add_argument('--auto', action='store_true', help='Enter를 기다리지 않고 이어서 움직인다')
    args = parser.parse_args()
    common.AUTO = args.auto
    if (ROOT/'log').is_dir():
        sys.stdout = Tee(sys.stdout, ROOT/'log/board_erase.log')
    print('실행:', ' '.join(sys.argv[1:]))
    if os.getenv('ROS_DOMAIN_ID') != '50':
        parser.error('먼저 source scripts/pen_env.bash')
    if args.stage == 'cycle' and not HEIGHTS.exists():
        parser.error('닿는 높이를 아직 안 쟀음. 먼저 measure를 실행하세요')
    import rclpy
    from rclpy.signals import SignalHandlerOptions
    from dsr_msgs2 import srv
    from assistant_robot.pen_path import require
    from assistant_robot.pen_real import RG2, Arm
    cfg = dict(yaml.safe_load((CONFIG/'pen_real.yaml').read_text()), open_mm=96., close_mm=CLOSE_MM, force_n=FORCE_N,
               held_mm=None, joint_speed_deg_s=25., joint_acc_deg_s2=30.)
    home = yaml.safe_load((CONFIG/'m0609_home.yaml').read_text())
    poses = yaml.safe_load((CONFIG/'taught_poses.yaml').read_text())
    with (ROOT/'build/pen_real.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        rclpy.init(args=[], signal_handler_options=SignalHandlerOptions.NO)
        node, hand = rclpy.create_node('board_erase'), None
        try:
            arm = Arm(node, cfg)
            arm.ready(cfg['tcp'])
            arm.joints = lambda: arm.call('aux_control/get_current_posj', srv.GetCurrentPosj).pos
            job = Eraser(arm, None, cfg, home, poses)
            heights = job.expected()
            if HEIGHTS.exists():
                heights = np.array(yaml.safe_load(HEIGHTS.read_text())['heights_mm'], float)
                check_heights(heights, job.expected())
                heights = heights-DEEPER_MM
            job.plan(heights)
            if args.stage == 'plan':
                return
            job.hand = hand = RG2(node, cfg)
            print('RG2 (busy, grip, mm)', hand.read())
            require(arm.call('system/get_robot_mode', srv.GetRobotMode).robot_mode == 1, '자동 모드가 아님')
            if args.auto:
                print('3초 뒤 자동으로 움직입니다. 멈추려면 Ctrl+C, 위험하면 비상정지', flush=True)
                time.sleep(3)
            if args.stage == 'cycle':
                job.cycle(heights)
            else:
                getattr(job, args.stage)()
        except (KeyboardInterrupt, EOFError):
            raise SystemExit('\n작업자가 멈춤')
        except (ValueError, RuntimeError, OSError) as error:
            print('중단:', error)
            raise SystemExit(1) from None
        finally:
            if hand:
                hand.client.close()
            node.destroy_node()
            rclpy.shutdown()


if __name__ == '__main__':
    main()
