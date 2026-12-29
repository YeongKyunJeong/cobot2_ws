#!/usr/bin/env python3
"""카메라로 지우개를 찾아 집어 사용자에게 갖다준다. 놓는 곳(위치 3, 4)은 저장한 좌표 그대로다.

사용법: .venv/bin/python scripts/eraser_vision.py look     지금 자세에서 지우개를 재기만 한다. 이동 없음
        .venv/bin/python scripts/eraser_vision.py ref      기준 만들기. 지우개를 저장한 위치 1에 두고 한 번만 한다
        .venv/bin/python scripts/eraser_vision.py hover    지우개를 찾아 그 위 10 cm까지만 갔다가 HOME
        .venv/bin/python scripts/eraser_vision.py cycle    지우개를 찾아 집고 갖다준 뒤 HOME

ref, hover, cycle은 HOME에서 시작하며 로봇이 움직인다. 움직이기 전마다 Enter를 기다리고, --auto면 기다리지 않는다.
물건 찾기와 위치 재기는 팀의 assistant_grasp(segment.py, locate.py)를 그대로 쓴다.
카메라로 두 번 본다. 먼저 찾고, 지우개가 화면 가운데 오는 자리에서 다시 잰다. 기준도 같은 방법으로 재므로
카메라 위치 값에 남은 오차가 기준과 새 측정에서 똑같이 생겨 서로 지워진다.
"""
import argparse
import fcntl
import os
import sys
import time

import numpy as np
import yaml

import moved_grasp
import pen_pick as common
from board_erase import Tee
from capture_photos import CAMERA, to_array
from eraser_give import CLOSE_MM, FORCE_N, NAMES, OPEN_MM, STEPS

ROOT, CONFIG = common.ROOT, common.CONFIG
sys.path.insert(0, str(ROOT/'src/assistant_grasp'))
REF = CONFIG/'eraser_ref.yaml'
PHOTOS = ROOT/'datasets/eraser_vision'
DISTANCE_MM = 400.     # 카메라와 지우개 사이. D435는 28 cm보다 가까우면 깊이가 빈다.
FRAMES = 10            # 한 번 잴 때 모으는 깊이 사진 수
SIZE_MM = (76., 28.)   # 지우개의 긴 변, 짧은 변 (팀 scene.yaml)
SIZE_ERROR_MM = 14.    # 크기가 이보다 다르면 가려졌거나 다른 물건으로 본다.
MAX_SHIFT_MM = 150.    # 기준에서 이보다 멀리 있으면 집지 않는다.
FLOOR_ERROR_MM = 6.    # 집는 높이는 저장한 값이므로 바닥 높이가 기준과 이보다 다르면 집지 않는다.
MIN_DEPTH = .4        # 지우개 윗면에서 깊이가 잡힌 비율이 이보다 작으면 높이를 믿지 않는다.
AGREE_MM = 15.         # 두 번 잰 위치가 이보다 다르면 믿지 않는다.
HOVER_MM = 100.
SAFE_Z_MM = 200.       # 카메라로 보러 다닐 때 TCP가 이보다 낮아지면 안 된다.


def matrix(pose):
    """TCP 자세(mm, ZYZ 도)를 4x4 행렬로 바꾼다."""
    from scipy.spatial.transform import Rotation
    result = np.eye(4)
    result[:3, :3], result[:3, 3] = Rotation.from_euler('ZYZ', pose[3:], degrees=True).as_matrix(), pose[:3]
    return result


def camera_in_tcp(tcp_name):
    """config/camera_tcp.yaml에서 TCP 기준 카메라 자세(4x4, mm)를 읽는다."""
    from scipy.spatial.transform import Rotation
    saved = yaml.safe_load((CONFIG/'camera_tcp.yaml').read_text())
    if saved['tcp_name'] != tcp_name:
        raise ValueError('camera_tcp.yaml의 TCP가 지금 TCP와 다름')
    result = np.eye(4)
    result[:3, :3], result[:3, 3] = Rotation.from_quat(saved['quaternion_xyzw']).as_matrix(), saved['position_mm']
    return result


def view_pose(spot, home, camera):
    """HOME과 같은 손목 방향으로, 카메라 가운데에 spot(mm)이 DISTANCE_MM 앞에 보이는 TCP 자세."""
    home = np.asarray(home, float)
    turn = matrix(home)[:3, :3]
    looking = turn@camera[:3, 2]
    return np.r_[np.asarray(spot, float)-DISTANCE_MM*looking-turn@camera[:3, 3], home[3:]]


def outline(points, one, every, lens, camera):
    """지우개 하나를 재서 dict(xy, yaw 도, floor, size)로 반환한다. 믿을 수 없으면 ValueError.

    위치와 방향은 컬러 사진에서 찾은 테두리로 잰다. 깊이는 작은 물건의 가장자리에서 자주 비므로 바닥과 윗면의
    높이를 아는 데만 쓴다. 테두리의 점마다 카메라에서 선을 그어 윗면과 만나는 곳을 구한다.
    """
    import cv2
    from assistant_grasp.book_pose import fit_plane
    from assistant_grasp.locate import NEAR, level
    mask = np.asarray(one.mask, np.uint8)
    contours = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0]
    edge = max(contours, key=cv2.contourArea).reshape(-1, 2).astype(float)
    if edge.min() < 4 or (edge > np.array(mask.shape[::-1])-5).any():
        raise ValueError('지우개가 사진 끝에서 잘림')
    grow = np.ones((5, 5), np.uint8)
    ring = (cv2.dilate(mask, grow, iterations=9) > 0) & (cv2.dilate(mask, grow, iterations=2) == 0) & ~every
    normal, spot = fit_plane(points[ring], tolerance=2.)
    if normal[2] < .97:
        raise ValueError('지우개 둘레의 바닥이 평평하지 않음')
    inner = cv2.erode(mask, np.ones((3, 3), np.uint8), iterations=3) > 0
    height = (points[inner]-spot)@normal
    height = height[np.isfinite(height)]
    share = len(height)/max(inner.sum(), 1)
    height = height[height > NEAR]
    if share < MIN_DEPTH or len(height) < 60:
        raise ValueError(f'지우개 윗면에서 깊이가 {share:.0%}만 잡힘. 빛 반사가 없는지 보세요')
    top = level(height)
    rays = np.c_[(edge-lens[:2, 2])/lens[[0, 1], [0, 1]], np.ones(len(edge))]@camera[:3, :3].T
    eye = camera[:3, 3]
    hits = eye+rays*((top-(eye-spot)@normal)/(rays@normal))[:, None]
    middle, (width, tall), _ = box = cv2.minAreaRect(hits[:, :2].astype(np.float32))
    corners = cv2.boxPoints(box)
    side = max(corners[1]-corners[0], corners[2]-corners[1], key=np.linalg.norm)
    size = sorted((width, tall), reverse=True)
    if np.abs(np.subtract(size, SIZE_MM)).max() > SIZE_ERROR_MM:
        raise ValueError(f'지우개 크기가 {np.round(size).tolist()} mm로 나옴. 가려졌거나 다른 물건입니다')
    floor = spot[2]-normal[:2]@(np.array(middle)-spot[:2])/normal[2]
    return dict(xy=[float(v) for v in middle], yaw=float(np.degrees(np.arctan2(side[1], side[0])) % 180), floor=float(floor),
                size=[*map(float, size), float(top)], share=float(share), score=float(one.score))


def measure(image, depths, lens, camera, finder):
    """사진 한 장과 깊이(mm) 여러 장에서 지우개 하나를 잰다. 없거나 둘 이상이면 ValueError."""
    from assistant_grasp.locate import cloud, steady
    found = finder(image)
    points = cloud(steady(np.asarray(depths)), lens, camera)
    every = np.any([one.mask for one in found], axis=0) if found else None
    good, why = [], []
    for one in sorted((one for one in found if one.name == 'eraser'), key=lambda one: -one.score):
        try:
            result = outline(points, one, every, lens, camera)
        except ValueError as error:
            why.append(f'확신도 {one.score:.2f}: {error}')
            continue
        # 같은 지우개를 두 번 찾았으면 확신도가 높은 것만 쓴다.
        if all(np.linalg.norm(np.subtract(result['xy'], other['xy'])) > 20 for other in good):
            good.append(result)
    if len(good) != 1:
        raise ValueError(f'잴 수 있는 지우개가 {len(good)}개. 하나만 보여야 합니다. {" / ".join(why)} '
                         f'보인 물건: {[(one.name, round(float(one.score), 2)) for one in found]}')
    result = good[0]
    print(f'지우개: X {result["xy"][0]:.1f}, Y {result["xy"][1]:.1f} mm, 긴 변 방향 {result["yaw"]:.0f}도, '
          f'바닥 높이 {result["floor"]:.1f} mm, 크기 {np.round(result["size"]).astype(int).tolist()}, '
          f'깊이 {result["share"]:.0%}, 확신도 {result["score"]:.2f}')
    return result


def new_grasp(taught, ref, now):
    """기준에서 지우개가 옮겨지고 돌아간 만큼 저장한 위치 1을 옮겨 (X, Y, 회전 도)를 만든다."""
    shift = np.subtract(now['xy'], ref['xy'])
    if np.linalg.norm(shift) > MAX_SHIFT_MM:
        raise ValueError(f'지우개가 기준에서 {np.linalg.norm(shift):.0f} mm 떨어져 있음. {MAX_SHIFT_MM:.0f} mm 안에 두세요')
    if abs(now['floor']-ref['floor']) > FLOOR_ERROR_MM:
        raise ValueError(f'바닥 높이가 기준과 {now["floor"]-ref["floor"]:+.1f} mm 다름. 다른 것 위에 놓여 있는지 보세요')
    turn = (now['yaw']-ref['yaw']+90) % 180-90  # 지우개는 180도 돌려도 같은 모양이다.
    c, s = np.cos(np.radians(turn)), np.sin(np.radians(turn))
    xy = np.array(now['xy'])+np.array([[c, -s], [s, c]])@np.subtract(taught[:2], ref['xy'])
    return float(xy[0]), float(xy[1]), float(turn)


def flipped(poses):
    """집게를 180도 돌린 자세들. 잡는 곳과 놓는 곳을 함께 돌리므로 지우개가 놓이는 모양은 같다."""
    result = dict(poses)
    for name in ('eraser_'+k for k in NAMES):
        pose = list(poses[name]['tcp_base_mm_deg'])
        pose[3] = (pose[3]+360) % 360-180
        result[name] = dict(poses[name], tcp_base_mm_deg=pose, joints_deg=None)
    return result


def plan_cycle(arm, home, poses, at):
    """새 위치 1로 한 사이클을 검사한다. 손목이 너무 돌면 집게를 180도 돌린 쪽도 해 본다."""
    changed, reasons = moved_grasp.moved(poses, 'eraser_grasp', 'eraser_lift', at), []
    for option in (changed, flipped(changed)):
        try:
            points = common.plan(arm, home, option, NAMES, STEPS, 'eraser_')
            moved_grasp.check_holder(arm, poses, points, STEPS, 'eraser_', NAMES[:2])
            return points
        except ValueError as error:
            reasons.append(str(error))
    raise ValueError('이 위치의 지우개는 집을 수 없음: '+' / '.join(reasons))


def settle(arm, pause=.25, limit=8.):
    """로봇이 완전히 자리 잡을 때까지 기다려 그 자세를 반환한다.

    도착한 뒤에도 1~2초 동안 0.3 mm쯤 천천히 움직인다(2026-12-29 실측). 세 번 이어서 그대로면 멈춘 것으로 본다.
    """
    from assistant_robot.pen_path import angle
    last, same, end = arm.pose(), 0, time.monotonic()+limit
    while same < 3:
        if time.monotonic() > end:
            raise ValueError(f'로봇이 {limit:.0f}초 동안 멈추지 않음. 누가 만지고 있거나 직접교시 중인지 보세요')
        time.sleep(pause)
        now = arm.pose()
        still = np.linalg.norm(now[:3]-last[:3]) < .03 and angle(now, last) < .02
        last, same = now, same+1 if still else 0
    return last


class Eye:
    """멈춘 로봇에서 새로 들어온 사진만 모은다."""

    def __init__(self, node, name):
        self.node, self.name = node, name

    def collect(self, kind, topic, count, skip=0., limit=6.):
        """topic 하나만 구독해 skip초 뒤부터 count장을 모은다.

        컬러와 깊이를 함께 구독하면 깊이가 1초에 1장쯤으로 줄어서(2026-12-29 실측) 하나씩 받는다.
        """
        import rclpy
        got, start = [], time.monotonic()
        sub = self.node.create_subscription(kind, self.name+topic, lambda m: got.append(m), 10)
        try:
            while time.monotonic() < start+skip+limit and len(got) < count:
                rclpy.spin_once(self.node, timeout_sec=.05)
                if time.monotonic() < start+skip:
                    got.clear()
        finally:
            self.node.destroy_subscription(sub)
        if len(got) < count:
            raise ValueError(f'카메라 {topic}이 {count}장 가운데 {len(got)}장만 들어옴. 카메라 실행 터미널과 USB 3 연결을 확인하세요')
        return got[:count]

    def photos(self, skip=.7):
        """(사진, 깊이들, 렌즈 3x3)을 반환한다. skip초 안에 찍힌 것은 로봇이 흔들릴 수 있어 버린다."""
        from sensor_msgs.msg import CameraInfo, Image
        info = self.collect(CameraInfo, '/color/camera_info', 1)[0]
        color = to_array(self.collect(Image, '/color/image_raw', 1, skip)[0])
        depths = np.array([to_array(m) for m in self.collect(Image, '/aligned_depth_to_color/image_raw', FRAMES, .2)])
        if not color.shape[:2] == depths.shape[1:] == (info.height, info.width):
            raise ValueError('컬러와 깊이 사진의 크기가 다름')
        return color, depths, np.array(info.k, float).reshape(3, 3)

    def shoot(self, arm):
        """photos에 그때의 TCP 자세를 더해 반환한다. 찍는 동안 움직였으면 ValueError."""
        from assistant_robot.pen_path import angle, require
        before = settle(arm)
        result = self.photos()
        after = arm.pose()
        moved, turned = np.linalg.norm(after[:3]-before[:3]), angle(after, before)
        require(moved < .3 and turned < .1, f'찍는 동안 로봇이 {moved:.2f} mm, {turned:.2f}도 움직임')
        return (*result, after)


def go_view(arm, home, spot, camera, start):
    """spot을 내려다보는 자세로 가고 (TCP, 관절)을 반환한다. start는 지금 자세다. HOME으로 돌아올 수 있는지도 먼저 본다."""
    from dsr_msgs2 import srv
    from assistant_robot.pen_path import require
    pose = view_pose(spot, home['home_tcp_base_mm_deg'], camera)
    points = common.plan(arm, home, {'eraser_view': dict(tcp_base_mm_deg=pose.tolist(), joints_deg=None)}, ('view',),
                         (('J', 'home', 'view', False, ''), ('J', 'view', 'home', False, '')), 'eraser_')
    target = points['view']
    for q in np.linspace(start[1], target[1], 21):
        low = arm.call('motion/fkin', srv.Fkin, pos=[float(v) for v in q], ref=0).conv_posx[2]
        require(low >= SAFE_Z_MM, f'보러 가는 길이 너무 낮음: {low:.0f} mm')
    arm.check_joints(start[1])
    arm.joint(target[1], target[0])
    return target


def find_eraser(arm, home, eye, finder, camera, spot):
    """HOME에서 지우개를 보러 가 두 번 재고 HOME으로 돌아온다. 마지막에 잰 값을 반환한다."""
    base = np.array(home['home_tcp_base_mm_deg'], float), np.array(home['home_joints_deg'], float)
    common.common.ask('지우개를 보러 갑니다. 가는 길에 물건과 사람이 없어야 합니다')
    first = go_view(arm, home, spot, camera, base)
    here = first
    try:
        rough = measured(arm, eye, finder, camera)
        common.common.ask('지우개가 화면 가운데 오는 자리로 옮겨 다시 잽니다')
        here = go_view(arm, home, [*rough['xy'], spot[2]], camera, first)
        result = measured(arm, eye, finder, camera)
        gap = np.linalg.norm(np.subtract(result['xy'], rough['xy']))
        if gap > AGREE_MM:
            raise ValueError(f'두 번 잰 위치가 {gap:.0f} mm 다름. 지우개나 카메라가 움직였는지 보세요')
    finally:
        # 지우개를 못 찾았어도 높은 자세이므로 HOME으로 돌아온다. 이동 중 멈췄으면 자세 확인에서 걸려 움직이지 않는다.
        if sys.exc_info()[0] in (None, ValueError):
            common.common.ask('HOME으로 돌아갑니다')
            arm.ready(arm.cfg['tcp'])
            arm.check_joints(here[1])
            arm.joint(base[1], base[0])
    return result


def keep(color, depths, lens, tcp, most=30, folder=PHOTOS):
    """문제가 생기면 다시 볼 수 있게 찍은 사진과 자세를 folder에 남긴다. 최근 것만 두고 깃에는 올리지 않는다."""
    import cv2
    folder.mkdir(parents=True, exist_ok=True)
    name = time.strftime('%Y%m%d_%H%M%S')
    cv2.imwrite(str(folder/f'{name}.png'), color)
    np.savez_compressed(folder/f'{name}.npz', depths=depths, lens=lens, tcp=tcp)
    for kind in ('png', 'npz'):
        for old in sorted(folder.glob('*.'+kind))[:-most]:
            old.unlink()


def measured(arm, eye, finder, camera):
    color, depths, lens, tcp = eye.shoot(arm)
    keep(color, depths, lens, tcp)
    return measure(color, depths, lens, matrix(tcp)@camera, finder)


def main():
    parser = argparse.ArgumentParser(formatter_class=argparse.RawDescriptionHelpFormatter, description=__doc__)
    parser.add_argument('stage', choices=('look', 'ref', 'hover', 'cycle'))
    parser.add_argument('--auto', action='store_true', help='Enter를 기다리지 않고 이어서 움직인다')
    parser.add_argument('--camera', default=CAMERA, help='카메라 이름. 팀 bringup의 camera:=true는 /camera')
    args = parser.parse_args()
    if os.getenv('ROS_DOMAIN_ID') != '50':
        parser.error('먼저 source scripts/pen_env.bash')
    if args.stage in ('hover', 'cycle') and not REF.exists():
        parser.error('기준이 없음. 지우개를 저장한 위치 1에 두고 먼저 ref')
    try:
        from assistant_grasp.segment import MODEL, Segmenter
        finder = Segmenter().find if MODEL.exists() else parser.error(f'모델 파일이 없음: {MODEL}')
    except ModuleNotFoundError as error:
        parser.error(f'{error.name}이 없음. python3 대신 .venv/bin/python으로 실행하세요')
    common.common.AUTO = args.auto
    if (ROOT/'log').is_dir():
        sys.stdout = Tee(sys.stdout, ROOT/'log/eraser.log')
    print('실행: eraser_vision '+' '.join(sys.argv[1:]))
    import rclpy
    from rclpy.signals import SignalHandlerOptions
    from dsr_msgs2 import srv
    from assistant_robot.pen_path import require
    from assistant_robot.pen_real import RG2, Arm
    cfg = dict(yaml.safe_load((CONFIG/'pen_real.yaml').read_text()), open_mm=OPEN_MM, close_mm=CLOSE_MM,
               force_n=FORCE_N, held_mm=None, joint_speed_deg_s=25., joint_acc_deg_s2=30.)
    home = yaml.safe_load((CONFIG/'m0609_home.yaml').read_text())
    poses = yaml.safe_load((CONFIG/'taught_poses.yaml').read_text())
    taught = np.array(poses['eraser_grasp']['tcp_base_mm_deg'], float)
    with (ROOT/'build/pen_real.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        rclpy.init(args=[], signal_handler_options=SignalHandlerOptions.NO)
        node, hand = rclpy.create_node('eraser_vision'), None
        try:
            require(all(poses['eraser_'+k]['tcp_name'] == cfg['tcp'] for k in NAMES), '저장한 자세의 TCP가 다름')
            arm, camera = Arm(node, cfg), camera_in_tcp(cfg['tcp'])
            eye = Eye(node, args.camera)
            if args.stage == 'look':
                require(arm.call('tcp/get_current_tcp', srv.GetCurrentTcp).info == cfg['tcp'], 'TCP 설정이 다름')
                measured(arm, eye, finder, camera)
                return
            arm.ready(cfg['tcp'])
            require(arm.call('system/get_robot_mode', srv.GetRobotMode).robot_mode == 1, '자동 모드가 아님')
            arm.check_home(home)
            hand = RG2(node, cfg)
            _, grip, width = hand.read()
            require(width > 90, f'집게가 {width} mm로 닫혀 있음. 잡은 것을 받치고 gripper.py open으로 먼저 여세요')
            if args.auto:
                print('3초 뒤 자동으로 움직입니다. 멈추려면 Ctrl+C, 위험하면 비상정지', flush=True)
                time.sleep(3)
            now = find_eraser(arm, home, eye, finder, camera, [*taught[:2], 10.])
            if args.stage == 'ref':
                gap = np.linalg.norm(np.subtract(now['xy'], taught[:2]))
                print(f'저장한 위치 1과 카메라로 잰 가운데의 차이 {gap:.1f} mm')
                require(gap < 25, '차이가 큼. 지우개가 위치 1에 있는지 확인하세요. 기준을 저장하지 않음')
                REF.write_text('# 지우개를 저장한 위치 1(eraser_grasp)에 두고 카메라로 잰 기준. scripts/eraser_vision.py ref로 만든다.\n'
                               '# 카메라를 다시 달거나 camera_tcp.yaml 또는 eraser_grasp를 바꾸면 다시 잰다. 길이 mm, 각도 도.\n'
                               + yaml.safe_dump(dict(now, grasp_xy=taught[:2].tolist(), measured=time.strftime('%Y-%m-%d %H:%M:%S')), sort_keys=False))
                print('저장됨:', REF)
                return
            ref = yaml.safe_load(REF.read_text())
            require(np.allclose(ref['grasp_xy'], taught[:2], atol=.01), '기준을 만든 뒤 eraser_grasp가 바뀜. ref를 다시 하세요')
            points = plan_cycle(arm, home, poses, new_grasp(taught, ref, now))
            if args.stage == 'cycle':
                common.run(arm, hand, cfg, points, 0, STEPS, check_grip=False)
                return
            # 잡는 자세에서 10 cm 위. 위치 2보다 낮고 책상보다 높다.
            over = points['grasp'][0]+[0, 0, HOVER_MM, 0, 0, 0]
            common.common.ask('지우개 위(위치 2)로 갑니다')
            arm.joint(points['lift'][1], points['lift'][0])
            common.common.ask(f'지우개 위 {HOVER_MM:.0f} mm까지 내려갑니다. 집지 않습니다')
            arm.cfg['line_speed_mm_s'] = 50.
            arm.line(over, False)
            print('두 손가락의 가운데가 지우개 가운데 위에 있고, 방향이 맞는지 보세요', flush=True)
            time.sleep(3)
            common.common.ask('다시 올라가 HOME으로 갑니다')
            arm.line(points['lift'][0], False)
            arm.check_joints(points['lift'][1])
            arm.joint(points['home'][1], points['home'][0])
            print('HOME 도착')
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
