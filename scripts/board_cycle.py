#!/usr/bin/env python3
"""판을 먼저 보고, 글씨가 있으면 지운 뒤 수식을 쓴다. **실제 로봇이 움직인다.**

사용법: .venv/bin/python scripts/board_cycle.py plan -- '2x=8' 'x=4'    계산만. 이동 없음
        .venv/bin/python scripts/board_cycle.py look                    판 위로 가서 한 장 찍고 알려 준 뒤 HOME으로
        .venv/bin/python scripts/board_cycle.py cycle -- '2x=8' 'x=4'   보기 -> (글씨가 있으면 지우고 다시 보기) -> 쓰기 -> HOME
        --auto  움직이기 전마다 Enter를 기다리지 않는다

지금 있는 자리에서 집게를 연 채 시작하고 HOME에 들르지 않는다. 끝나면 언제나 HOME이다.
물건이 놓여 있거나 두 번 지워도 글씨가 남으면 쓰지 않고 HOME으로 간다.
보는 자세와 길은 board_ready.py, 글씨 찾기는 board_look.py, 지우기는 desk_vision.py와 board_erase.py, 쓰기는 board_write.py를 그대로 쓴다.
"""
import argparse
from contextlib import contextmanager
import fcntl
import sys

import numpy as np
import yaml

import board_erase
import board_look
import board_ready
import board_write
import desk_vision as dv
import eraser_vision as ev
import route_run as rr
from capture_photos import CAMERA

ROOT, CONFIG = ev.ROOT, ev.CONFIG
common = board_write.common
MOST_WIPES = 2        # 이만큼 지워도 글씨가 남으면 쓰지 않는다
GLARE = .05           # 조명이 비친 곳이 이보다 넓으면 알린다. 그 안의 글씨는 못 볼 수 있다
PHOTOS = ROOT/'datasets/board_look'


def canceled():
    """그만둘지 반환한다. 평소에는 False이고, 로봇 서버가 켠 action_bridge.py가 자기 함수로 바꾼다."""
    return False


def way(start, end):
    """start에서 end까지(관절 도) 원래 있는 물건을 피해 가는 자리들. 갈 수 없으면 ValueError."""
    around = rr.Around(dict(new={}, hidden={}), 'look', {}, (None, None), (None, None), True)
    return rr.find_way(around, start, end, True)


def joints_now(arm):
    """지금 관절 자세(도)."""
    from dsr_msgs2 import srv
    return np.array(arm.call('aux_control/get_current_posj', srv.GetCurrentPosj).pos, float)


def follow(arm, path, target=None):
    """path(관절 도)를 차례로 간다. target은 마지막 자리의 TCP다. 없으면 로봇이 계산한 값을 쓴다."""
    from dsr_msgs2 import srv
    for number, joints in enumerate(path[1:], 2):
        pose = np.array(arm.call('motion/fkin', srv.Fkin, pos=[float(v) for v in joints], ref=0).conv_posx, float)
        arm.ready(arm.cfg['tcp'])
        arm.joint(np.asarray(joints, float), pose if target is None or number < len(path) else target)


def go_view(arm):
    """지금 있는 자리에서 판을 보는 자세로 가고 그 (TCP, 관절)을 반환한다."""
    trip = board_ready.to_view(joints_now(arm))
    common.report('observing')
    common.ask('판을 보러 갑니다. 새로 놓은 물건은 모르니 가는 길에 물건과 사람이 없어야 합니다')
    if trip.lift is not None:
        top = arm.pose()
        top[2] = trip.lift[2]
        arm.ready(arm.cfg['tcp'])
        arm.cfg['line_speed_mm_s'] = ev.FAST['rise_speed_mm_s']
        arm.line(top, False)
    follow(arm, trip.path)
    return arm.pose(), np.array(board_ready.VIEW_DEG)


def look(arm, camera):
    """판을 찍어 board_look.Seen을 반환한다. 깊이는 쓰지 않으므로 받지 않는다."""
    color, depths, lens, tcp = camera(0).shoot(arm)
    ev.keep(color, depths, lens, tcp, folder=PHOTOS)
    seen = board_look.look(board_look.flatten(color, tcp, lens, np.zeros(5)))   # 카메라가 이미 편 사진이라 왜곡 값은 0이다.
    print(f'판: {"물건이 놓임" if seen.covered else "글씨 있음" if seen.written else "깨끗함"}, 글씨 {seen.ink:.0f} mm², 조명 비침 {seen.glare:.0%}', flush=True)
    if seen.glare > GLARE:
        print('⚠ 조명이 비친 곳이 넓어 그 안의 글씨는 못 볼 수 있습니다', flush=True)
    return seen


class Wiper(dv.Board):
    """지우개를 제자리에 놓은 뒤 HOME 대신 판을 보는 자세로 돌아오는 지우기."""

    view = None      # 판을 보는 (TCP, 관절)
    back = None      # 지우개 자리 위에서 판을 보는 자세까지의 길

    def cycle(self, heights):
        """지운다. 지우개를 집는 동안 취소를 받았으면 지우지 않고 돌려놓는다."""
        if canceled():
            return self.finish()
        super().cycle(heights)

    def finish(self):
        """들어 올린 뒤 지우개를 제자리에 놓고 판을 보는 자세로 간다."""
        self.raise_up()
        common.ask('지우개를 제자리에 내려놓고 엽니다')
        self.move(self.above, board_erase.TRAVEL_MM_S)
        self.move(self.grasp, board_erase.LIFT_MM_S, slow=True)
        self.held = None
        self.hand.verify_idle()
        self.hand.command(False)
        self.move(self.above, board_erase.LIFT_MM_S, slow=True)
        self.arm.check_joints(self.above_joints)
        common.ask('다시 판을 보러 갑니다')
        follow(self.arm, self.back, self.view[0])


def find_eraser(arm, home, camera, finder, kind, view):
    """view에서 바로 보드 지우개를 보러 가 (잰 값, 점들, 그 자리의 (TCP, 관절))을 반환한다. 못 찾으면 HOME으로 온 뒤 ValueError."""
    eye, measure, frame = camera(ev.FRAMES), dv.looker(kind), ev.camera_in_tcp(arm.cfg['tcp'])
    spot, here = [*kind['area'][:2], kind['spot_z']], view
    try:
        here = ev.go_view(arm, home, spot, frame, view)
        now = measure(arm, eye, finder, frame)
        if np.linalg.norm(np.subtract(now['xy'], spot[:2])) > ev.ONCE_MM:      # 옮겨져 있으면 그 위로 가서 다시 잰다.
            rough, here = now, ev.go_view(arm, home, [*now['xy'], spot[2]], frame, here, spot)
            now = measure(arm, eye, finder, frame)
            if np.linalg.norm(np.subtract(now['xy'], rough['xy'])) > ev.AGREE_MM:
                raise ValueError('두 번 잰 위치가 다름. 물건이나 카메라가 움직였는지 보세요')
    except ValueError as error:
        ev.go_home(arm, home, here)
        raise ValueError(f'판을 지울 보드 지우개를 찾지 못함: {error}') from None
    return now, measure.points, here


def wipe(arm, hand, home, poses, camera, finder, view):
    """보드 지우개를 찾아 판을 지우고 제자리에 놓은 뒤 view로 돌아온다."""
    kind = dv.KINDS['board']
    kind = dict(kind, area=(*poses[kind['grasp']]['tcp_base_mm_deg'][:2], kind['shift']+20))
    ref = yaml.safe_load(kind['ref'].read_text())
    job = Wiper(arm, hand, arm.cfg, home, poses)
    try:
        heights = np.array(yaml.safe_load(board_erase.HEIGHTS.read_text())['heights_mm'], float)
        board_erase.check_heights(heights, job.expected())
        if not np.allclose(ref['grasp'], job.grasp, atol=.01):
            raise ValueError('기준을 만든 뒤 보드 지우개 자리가 바뀜. desk_vision.py board ref를 다시 하세요')
        heights = dv.wipe_heights(heights)
        with ev.log_only():
            job.plan(heights)
        job.view, job.back = view, way(job.above_joints, view[1])
    except ValueError:
        ev.go_home(arm, home, view)
        raise
    now, points, here = find_eraser(arm, home, camera, finder, kind, view)
    route, steps = ev.from_here(arm, home, here, lambda start: dv.board_plan(arm, home, poses, job, kind, ref, now, points, start))
    dv.board_cycle(job, route, steps, heights, ev.hold_checker(arm, camera(ev.FRAMES), finder, ev.camera_in_tcp(arm.cfg['tcp']), now, kind))
    if canceled():                     # 놓았다고 알리면 바로 멈추므로 그 전에 HOME으로 간다.
        ev.go_home(arm, home, view)
    common.report('released', width=arm.cfg['open_mm'], origin=True)    # 제자리에 돌려놓은 것이다. 마카를 놓은 것과 구분한다.
    if canceled():
        raise KeyboardInterrupt


def clean(arm, hand, home, poses, camera, view):
    """판이 깨끗해질 때까지 보고 지운다. 쓸 수 없으면 HOME으로 간 뒤 ValueError. 지운 횟수를 반환한다."""
    finder = None
    for count in range(MOST_WIPES+1):
        why = None
        try:
            seen = look(arm, camera)
        except ValueError as error:
            why = f'판을 보지 못함: {error}'
        else:
            if seen.covered:
                why = '판 위에 물건이 있음. 치운 뒤 다시 하세요'
            elif not seen.written:
                return count
            elif count == MOST_WIPES:
                why = f'{count}번 지워도 글씨가 남음. 판을 닦은 뒤 다시 하세요'
        if why:
            ev.go_home(arm, home, view)
            raise ValueError(why)
        if finder is None:             # 0.3초쯤 걸린다. 글씨가 있을 때만 불러온다.
            from assistant_grasp.segment import Segmenter
            finder = Segmenter().find
        print(f'글씨가 있어 지웁니다({count+1}번째)', flush=True)
        if not count:
            common.report('wiping')    # 작업 관리자가 이때 '기존 판서를 지울게요.'라고 말하게 한다.
        wipe(arm, hand, home, poses, camera, finder, view)


@contextmanager
def picking_from(path):
    """board_write가 HOME 대신 path의 처음 자리에서 마카를 집으러 가게 한다. 나머지 단계는 그대로다."""
    from assistant_robot import pen_real as pen
    original = pen.execute

    def execute(arm, hand, cfg, home, steps, *, stage=None, joints=None):
        """집으러 가는 단계(pick_pen)만 바꾼다. 닫기와 확인은 원래 것을 쓴다."""
        if stage != 'pick_pen':
            return original(arm, hand, cfg, home, steps, stage=stage, joints=joints)
        arm.check_joints(path[0])
        hand.verify(False, initial=True)
        if not hand.matches(False, hand.read()[2]):
            hand.command(False)
        follow(arm, path, pen.pickup_top(cfg))
        hand.verify(False)
        arm.ready(cfg['tcp'])
        arm.zone = 'line'
        arm.line(pen.vector(cfg['pick'], 6), False)
        original(arm, hand, cfg, home, pen.stage_steps('grip_pen', cfg, home), stage='grip_pen', joints=joints)
    pen.execute = execute
    try:
        yield
    finally:
        pen.execute = original


def pen_way(cfg, view, joints):
    """판을 보는 자세에서 마카 위까지의 길. 원래 길처럼 판의 P2 둘레를 지나지 않는지 본다."""
    path = way(view, joints)
    dense = np.vstack([np.linspace(a, b, 2+int(abs(np.subtract(b, a)).max())) for a, b in zip(path, path[1:])])
    near = min(np.linalg.norm(rr.hand_pose_of(q)-cfg['p2'][:3]) for q in dense)
    if near < cfg['p2_path_radius_mm']+2:
        raise ValueError(f'마카로 가는 길이 P2와 가까움: {near:.0f} mm')
    return path


def run(stage, lines, name=CAMERA):
    """쓸 것을 모두 검사한 뒤 로봇 잠금을 잡고 보기, 지우기, 쓰기를 이어서 한다."""
    from assistant_robot.pen_path import generate, require
    from assistant_robot.pen_route import pen_strokes
    cfg, home, poses = (yaml.safe_load((CONFIG/file).read_text()) for file in ('pen_real.yaml', 'm0609_home.yaml', 'taught_poses.yaml'))
    if stage != 'look':
        steps = generate(cfg, home, lines)
        total, last = len(pen_strokes(lines, cfg)), len(pen_strokes(lines[-1:], cfg))
        print(f'{len(lines)}줄, {total}획. 답은 {total-last+1}번째 획부터', flush=True)
        if stage == 'plan':
            return
    require(cfg['verified'] is True, 'verify measured setup first')
    require(board_erase.HEIGHTS.exists(), '보드에 닿는 높이를 아직 안 쟀음. 먼저 board_erase.py measure')
    from assistant_grasp.segment import MODEL
    require(MODEL.exists(), f'모델 파일이 없음: {MODEL}')
    import rclpy
    from dsr_msgs2 import srv
    from rclpy.signals import SignalHandlerOptions
    from assistant_robot import pen_real as pen
    wiping = dict(cfg, open_mm=96., close_mm=board_erase.CLOSE_MM, force_n=board_erase.FORCE_N, held_mm=None, **ev.FAST)
    with (ROOT/'build/pen_real.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        rclpy.init(args=[], signal_handler_options=SignalHandlerOptions.NO)
        node, hand = rclpy.create_node('board_cycle'), None
        try:
            arm = pen.Arm(node, wiping)
            arm.joints = lambda: joints_now(arm)
            arm.ready(cfg['tcp'])
            require(not node.count_services('/onrobot/sendCommand'), 'RG2 driver conflict')
            require(arm.call('system/get_robot_mode', srv.GetRobotMode).robot_mode == 1, '자동 모드가 아님')
            hand = pen.RG2(node, wiping)
            busy, grip, width = hand.read()
            require(not busy and not grip and width > 90, f'집게가 {width} mm로 닫혀 있음. 잡은 것을 받치고 gripper.py open으로 먼저 여세요')
            if stage == 'cycle':        # 보러 가기 전에 쓸 수 있는지부터 본다.
                joints = pen.pickup_joints(arm, cfg, home)
                pen.check_reach(arm, home, steps)
                path = pen_way(cfg, board_ready.VIEW_DEG, joints)
            view = go_view(arm)

            def camera(frames):
                """깊이 사진을 frames장 모으는 카메라."""
                return ev.Eye(node, name, frames)
            if stage == 'look':
                try:
                    look(arm, camera)
                finally:
                    ev.go_home(arm, home, view)
                return
            clean(arm, hand, home, poses, camera, view)
            hand.client.close()
            hand = None
            board_write.canceled = canceled
            writer, hand = board_write.make_tools(node, cfg, total-last)
            with picking_from(path):
                board_write.write(writer, hand, cfg, home, steps, joints)
        finally:
            if hand:
                hand.client.close()
            node.destroy_node()
            rclpy.shutdown()


def main():
    parser = argparse.ArgumentParser(formatter_class=argparse.RawDescriptionHelpFormatter, description=__doc__)
    parser.add_argument('stage', choices=('plan', 'look', 'cycle'))
    parser.add_argument('lines', nargs='*', help='쓸 수식. 한 줄에 하나씩')
    parser.add_argument('--auto', action='store_true', help='Enter를 기다리지 않고 이어서 움직인다')
    parser.add_argument('--camera', default=CAMERA)
    args = parser.parse_intermixed_args()      # cycle --auto -- '2x=8' 처럼 사이에 옵션이 있어도 읽는다.
    if bool(args.lines) == (args.stage == 'look'):
        parser.error('쓸 수식은 plan과 cycle에만, 꼭 적습니다')
    if args.stage != 'plan' and not ev.env_ready():
        parser.error('이 터미널에 로봇 설정이 없음. 먼저 이 줄을 실행하세요: cd ~/cobot2_ws && source scripts/pen_env.bash')
    common.AUTO = args.auto
    if (ROOT/'log').is_dir():
        sys.stdout = board_erase.Tee(sys.stdout, ROOT/'log/board_cycle.log')
    print('실행: board_cycle '+' '.join(sys.argv[1:]))
    try:
        run(args.stage, args.lines, args.camera)
    except (KeyboardInterrupt, EOFError):
        print('작업자가 멈춤')
        raise SystemExit(1) from None
    except (ValueError, RuntimeError, OSError) as error:
        print(f'중단: {error}')
        raise SystemExit(1) from error


if __name__ == '__main__':
    main()
