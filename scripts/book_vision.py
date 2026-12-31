#!/usr/bin/env python3
"""카메라로 책꽂이의 책을 찾아 잡고, 옮겨 놓은 뒤 HOME으로 온다. 놓는 곳은 저장한 좌표 그대로다.

사용법: .venv/bin/python scripts/book_vision.py plan     보는 자세 계산만. 이동 없음
        .venv/bin/python scripts/book_vision.py shoot    HOME -> 책꽂이를 보는 자세 3곳에서 찍기 -> HOME
        .venv/bin/python scripts/book_vision.py ref      기준 만들기. 책을 저장한 자리에 꽂고 shoot한 직후에 한 번만. 이동 없음
        .venv/bin/python scripts/book_vision.py hover    책을 찾아 100 mm 앞까지만 갔다가 HOME. 잡지 않는다
        .venv/bin/python scripts/book_vision.py cycle    책 찾기 -> 잡기 -> 옮기기 -> 놓기 -> HOME
        .venv/bin/python scripts/book_vision.py resume   책을 잡은 채 멈춘 곳에서 이어서 놓고 HOME까지
        .venv/bin/python scripts/book_vision.py back     잡는 위치에서 책을 놓고 HOME으로. 책 앞에 빈손으로 멈췄을 때도 HOME으로

두 곳에서 앞표지의 면과 윗변, 책등 쪽 모서리를 재고, 기준과 달라진 만큼 저장한 잡는 자세를 옮기고 돌린다.
기준도 같은 자세에서 재므로 카메라 위치 값에 남은 오차가 서로 지워진다.
사진, 깊이, 로봇 자세는 datasets/book_vision에 남는다. 움직이기 전마다 Enter를 기다리고, --auto면 기다리지 않는다.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import fcntl
import os
import sys
import time

import numpy as np
import yaml

import book_pick
import pen_pick as common
from board_erase import Tee
from capture_photos import CAMERA
from eraser_vision import Eye, at_home, camera_in_tcp, env_ready, keep, matrix

ROOT, CONFIG = common.ROOT, common.CONFIG
sys.path.insert(0, str(ROOT/'src/assistant_grasp'))
REF = CONFIG/'book_ref.yaml'
LAST = ROOT/'log/book_last_grasp.yaml'          # resume과 back이 쓰는, 마지막으로 계산한 잡는 자세
PHOTOS = ROOT/'datasets/book_vision'
AIM_MM = (800., -110., 300.)                    # 바라보는 곳: 저장한 자리에 꽂힌 책의 윗변 가운데
VIEWS = ((400., 35.), (400., 50.), (330., 50.))  # (카메라와의 거리 mm, 수직에서 책꽂이 쪽으로 기울인 각도)
USED = ('view1', 'view2')                       # 책을 재는 데 쓰는 자세. 책이 화면 가운데에 온전히 보인다.
STIFF_MM = 120.                                # 책등에서 이만큼까지만 앞표지의 면을 재는 데 쓴다.
WIDTH_MM, WIDTH_ERROR_MM = 220., 25.            # 앞표지의 가로. 이보다 다르면 가려졌거나 다른 책이다.
MAX_SHIFT_MM, MAX_TURN_DEG = 100., 15.          # 기준에서 이보다 옮겨지거나 기울면 잡지 않는다.
AGREE_MM, AGREE_DEG = 8., 3.                    # 두 자세에서 구한 잡는 자세가 이보다 다르면 믿지 않는다.
FINGER_MM = dict(inner=46., outer=75., half=14., tip=30., back=60.)  # 벌린 손가락이 지나는 자리(TCP 기준, 어림값)
SAFE_Z_MM = 210.                                # 보러 다닐 때 TCP가 이보다 낮아지면 안 된다. HOME이 215다.


def view_pose(distance, tilt, camera):
    """로봇 쪽 위에서 AIM_MM을 비스듬히 내려다보는 TCP 자세(mm, ZYZ 도). 화면 오른쪽이 베이스 -Y다."""
    from scipy.spatial.transform import Rotation
    t = np.radians(tilt)
    z, x = np.array([np.sin(t), 0, -np.cos(t)]), np.array([0, -1., 0])
    eye = np.eye(4)
    eye[:3, :3], eye[:3, 3] = np.c_[x, np.cross(z, x), z], np.array(AIM_MM)-distance*z
    tcp = eye@np.linalg.inv(camera)
    return np.r_[tcp[:3, 3], Rotation.from_matrix(tcp[:3, :3]).as_euler('ZYZ', degrees=True)]


def plan(arm, home, camera):
    """HOME에서 보는 자세들을 거쳐 HOME으로 오는 길을 검사한다. 반환: {이름: (TCP, 관절)}, 이름 순서."""
    from assistant_robot.pen_path import require
    names = [f'view{i}' for i in range(1, len(VIEWS)+1)]
    poses = {'book_'+n: dict(tcp_base_mm_deg=view_pose(*v, camera).tolist(), joints_deg=None) for n, v in zip(names, VIEWS)}
    route = ['home', *names, 'home']
    # 어느 자세에서 문제가 생겨도 HOME으로 바로 돌아올 수 있어야 하므로 그 길도 함께 검사한다.
    legs = list(dict.fromkeys([*zip(route, route[1:]), *((n, 'home') for n in names)]))
    points = common.plan(arm, home, poses, names, [('J', a, b, False, '') for a, b in legs], 'book_')
    require(all(points[n][0][2] >= SAFE_Z_MM for n in names), '보는 자세가 너무 낮음')
    return points, names


def cover(points, mask):
    """앞표지를 재서 4x4 자세(mm)로 반환한다. 원점은 책등 쪽 윗모서리, x는 윗변의 안쪽, y는 책의 위, z는 표지가 향한 쪽이다."""
    from assistant_grasp.shelf import big_plane
    own = points[np.asarray(mask, bool)]
    own = own[np.isfinite(own).all(1)]
    if len(own) < 5000:
        raise ValueError(f'책에서 깊이가 잡힌 점이 {len(own)}개뿐임')

    def axes(part):
        normal, face = big_plane(part)
        normal = normal*(-np.sign(normal[1]))  # 앞표지는 베이스 -Y를 본다.
        if normal[1] > -.8 or len(face) < .4*len(part):
            raise ValueError('앞표지가 제대로 보이지 않음. 앞표지가 오른쪽(-Y)을 보게 세워져 있는지 보세요')
        along = np.cross(normal, [0, 0, 1])
        along *= np.sign(along[0])/np.linalg.norm(along)
        return normal, face, along, np.cross(normal, along)
    _, face, along, _ = axes(own)
    # 앞표지의 먼 쪽은 벌어지고 휜다(2026-12-29 실측). 잘 휘지 않는 책등 쪽만으로 면을 다시 맞춘다.
    normal, face, along, up = axes(own[own@along < np.quantile(face@along, .005)+STIFF_MM])
    middle = np.median(face, 0)
    x, y = (face-middle)@along, (face-middle)@up
    top = np.quantile(y, .995)
    front = np.quantile(x[y > top-80], .005)
    # 가로는 휜 곳도 함께 본다.
    near = own[(np.abs((own-middle)@normal) < 45) & ((own-middle)@up > top-80)]
    end = np.quantile((near-middle)@along, .995)
    if abs(end-front-WIDTH_MM) > WIDTH_ERROR_MM:
        raise ValueError(f'앞표지의 가로가 {end-front:.0f} mm로 나옴. 가려졌거나 다른 책입니다')
    tops = [np.quantile(y[part], .99) for low in np.arange(front+15, front+STIFF_MM-15, 15) if (part := (x >= low) & (x < low+15)).sum() > 100]
    if len(tops) < 5 or np.ptp(np.quantile(tops, [.1, .9])) > 12:
        raise ValueError('책의 윗변이 곧게 보이지 않음. 앞에 다른 물건이 있는지 보세요')
    result = np.eye(4)
    result[:3, :3], result[:3, 3] = np.c_[along, up, normal], middle+along*front+up*np.median(tops)
    return result


def measure(image, depths, lens, camera, finder):
    """사진과 깊이에서 책 하나를 잰다. 반환: (앞표지 자세, 점들, 책 영역)."""
    from assistant_grasp.locate import cloud, steady
    found = [one for one in finder(image) if one.name == 'math_book']
    if not found:
        raise ValueError('사진에서 책을 찾지 못함')
    mask = np.asarray(max(found, key=lambda one: one.score).mask, bool)
    points = cloud(steady(np.asarray(depths)), lens, camera)
    pose = cover(points, mask)
    lean = np.degrees(np.arcsin(pose[2, 2]))
    print(f'책: 윗모서리 {pose[:3, 3].round(1).tolist()} mm, 기울기 {lean:.1f}도, 확신도 {max(one.score for one in found):.2f}')
    return pose, points, mask


def new_grasp(taught, ref, now):
    """책이 기준에서 옮겨지고 돌아간 만큼 저장한 잡는 자세를 옮긴 TCP 자세(mm, ZYZ 도)를 만든다."""
    from scipy.spatial.transform import Rotation
    move = now@np.linalg.inv(ref)
    pose = move@matrix(taught)
    shift = np.linalg.norm(pose[:3, 3]-taught[:3])
    turn = np.degrees(Rotation.from_matrix(move[:3, :3]).magnitude())
    if shift > MAX_SHIFT_MM or turn > MAX_TURN_DEG:
        raise ValueError(f'책이 기준에서 {shift:.0f} mm, {turn:.0f}도 달라짐. {MAX_SHIFT_MM:.0f} mm, {MAX_TURN_DEG:.0f}도 안으로 두세요')
    return np.r_[pose[:3, 3], Rotation.from_matrix(pose[:3, :3]).as_euler('ZYZ', degrees=True)]


def check_fingers(grasp, points):
    """책 앞에서 잡는 곳까지 벌린 손가락이 지나는 자리에 보이는 것이 있으면 멈춘다. 가려진 곳은 알 수 없다."""
    spots = points[np.isfinite(points).all(-1)]
    pose = matrix(grasp)
    x, y, z = ((spots-pose[:3, 3])@pose[:3, :3]).T
    f = FINGER_MM
    hit = (np.abs(x) > f['inner']) & (np.abs(x) < f['outer']) & (np.abs(y) < f['half']) \
        & (z > -book_pick.BACK_MM-f['back']) & (z < f['tip'])
    if hit.sum() > 40:
        where = np.median(spots[hit], 0).round(0).tolist()
        raise ValueError(f'손가락이 지나갈 자리에 물건이 있음: {where} mm 근처. 책 양옆을 비워 주세요')


def decide(taught, refs, seen):
    """자세별로 잰 책에서 잡는 자세를 각각 구해 서로 맞는지 보고, 마지막 것을 반환한다. seen은 {이름: measure 결과}다."""
    from assistant_robot.pen_path import angle
    grasps = [new_grasp(taught, np.array(refs[name]), seen[name][0]) for name in USED]
    gap, turn = np.linalg.norm(grasps[0][:3]-grasps[1][:3]), angle(grasps[0], grasps[1])
    if gap > AGREE_MM or turn > AGREE_DEG:
        raise ValueError(f'두 번 잰 잡는 자세가 {gap:.1f} mm, {turn:.1f}도 다름. 책이나 카메라가 움직였는지 보세요')
    for _, points, _ in seen.values():
        check_fingers(grasps[-1], points)
    print(f'잡는 자리: 저장한 곳에서 X {grasps[-1][0]-taught[0]:+.1f}, Y {grasps[-1][1]-taught[1]:+.1f}, Z {grasps[-1][2]-taught[2]:+.1f} mm, '
          f'회전 {angle(grasps[-1], taught):.1f}도 (두 번 잰 차이 {gap:.1f} mm, {turn:.1f}도)', flush=True)
    return grasps[-1]


def make_ref(poses, camera, finder, folder=PHOTOS):
    """마지막 shoot 사진으로 기준을 만든다. 이동 없음."""
    import cv2
    taught = np.array(poses['book_grasp_rough']['tcp_base_mm_deg'], float)
    refs, used = {}, []
    for name, view in zip(('view1', 'view2'), VIEWS):
        want = view_pose(*view, camera)
        for path in sorted(folder.glob('*.npz'), reverse=True):
            data = np.load(path)
            if np.linalg.norm(data['tcp'][:3]-want[:3]) < 2:
                break
        else:
            raise ValueError(f'{name} 사진이 없음. 먼저 shoot')
        pose, points, _ = measure(cv2.imread(str(path.with_suffix('.png'))), data['depths'], data['lens'], matrix(data['tcp'])@camera, finder)
        # 저장한 자세의 두 손가락 가운데는 표지 바로 안쪽이다. 아니면 책이 저장한 자리에 없는 것이다.
        x, y, z = (np.linalg.inv(pose)@np.r_[taught[:3], 1])[:3]
        print(f'{name} {path.stem}: 저장한 잡는 점은 책등에서 {x:.0f} mm, 윗변에서 {y:+.0f} mm, 표지에서 {z:+.0f} mm')
        if not -9 < z < 4 or abs(y) > 20 or not 50 < x < 210:
            raise ValueError('책이 저장한 자리에 있지 않은 것 같음. 기준을 저장하지 않음')
        check_fingers(taught, points)
        refs[name] = pose.round(5).tolist()
        used.append(path.stem)
    REF.write_text('# 책을 저장한 자리(book_grasp_rough)에 꽂고 잰 앞표지의 자세. scripts/book_vision.py ref로 만든다.\n'
                   '# 카메라를 다시 달거나 camera_tcp.yaml, VIEWS, book_grasp_rough를 바꾸면 다시 잰다. 길이 mm.\n'
                   + yaml.safe_dump(dict(photos=used, grasp=taught.tolist(), covers=refs), sort_keys=False, default_flow_style=None))
    print('저장됨:', REF)


def go_home(arm, points, here):
    """보는 자세 here에서 HOME으로 온다. 이 길은 plan에서 검사했다."""
    common.common.ask('HOME으로 돌아갑니다')
    arm.ready(arm.cfg['tcp'])
    arm.check_joints(points[here][1])
    arm.joint(points['home'][1], points['home'][0])
    print('HOME 도착', flush=True)


def shoot(arm, eye, points, names, done=None, stay=False):
    """자세마다 멈춰 찍고 HOME으로 와서 {이름: 찍은 것}을 반환한다. 사진을 못 받아도 HOME으로 돌아온 뒤 이유를 알린다.

    done(이름, 찍은 것)을 주면 찍을 때마다 부른다. stay면 다 찍은 뒤 HOME으로 오지 않고 마지막 자세에 머문다.
    """
    here, shots = 'home', {}
    try:
        for name in names:
            common.common.ask(f'책꽂이를 보는 자세 {name}(으)로 갑니다. 가는 길에 물건과 사람이 없어야 합니다')
            arm.ready(arm.cfg['tcp'])
            arm.check_joints(points[here][1])
            arm.joint(points[name][1], points[name][0])
            here = name
            shots[name] = eye.shoot(arm)
            keep(*shots[name], folder=PHOTOS)
            print(f'{name} 찍음', flush=True)
            if done:
                done(name, shots[name])
    finally:
        error = sys.exc_info()[0]
        if here != 'home' and (error is ValueError or error is None and not stay):
            go_home(arm, points, here)
    return shots


def find_book(arm, eye, views, camera, finder, taught, ref, check):
    """두 자세에서 찍어 책을 재고 (잡는 자세, check(잡는 자세))를 반환한다. 로봇은 마지막으로 찍은 자리에 있다.

    첫 사진은 다음 자세로 가는 동안 잰다. 재지 못했거나 갈 수 없는 자리면 HOME으로 돌아온 뒤 이유를 알린다.
    """
    jobs = {}
    with ThreadPoolExecutor(1) as pool:
        def work(name, shot):
            """찍은 것 하나를 재는 일을 맡긴다."""
            color, depths, lens, tcp = shot
            jobs[name] = pool.submit(measure, color, depths, lens, matrix(tcp)@camera, finder)
        shoot(arm, eye, views, USED, work, stay=True)
        try:
            grasp = decide(taught, ref['covers'], {name: job.result() for name, job in jobs.items()})
            return grasp, check(grasp)
        except ValueError:
            go_home(arm, views, USED[-1])
            raise


def grasp_plan(arm, cfg, home, poses, grasp, start=None):
    """새 잡는 자세로 한 사이클의 모든 구간을 검사한다. start는 책 앞으로 출발하는 (이름, (TCP, 관절))이다. 이동 없음."""
    changed = dict(poses, book_new=dict(tcp_base_mm_deg=[float(v) for v in grasp]))
    return book_pick.plan(arm, cfg, home, book_pick.targets(changed, 'book_new'), start)


def main():
    parser = argparse.ArgumentParser(formatter_class=argparse.RawDescriptionHelpFormatter, description=__doc__)
    parser.add_argument('stage', choices=('plan', 'shoot', 'ref', 'hover', 'cycle', 'resume', 'back'))
    parser.add_argument('--auto', action='store_true', help='Enter를 기다리지 않고 이어서 움직인다')
    parser.add_argument('--camera', default=CAMERA)
    args = parser.parse_args()
    if not env_ready():
        parser.error('이 터미널에 로봇 설정이 없음. 먼저 이 줄을 실행하세요: cd ~/cobot2_ws && source scripts/pen_env.bash')
    finder = None
    if args.stage in ('hover', 'cycle') and not REF.exists():
        parser.error('기준이 없음. 책을 저장한 자리에 꽂고 shoot, ref를 먼저')
    if args.stage in ('resume', 'back') and not LAST.exists():
        parser.error('이어 갈 기록이 없음')
    if args.stage in ('ref', 'hover', 'cycle'):
        try:
            from assistant_grasp.segment import MODEL, Segmenter
            finder = Segmenter().find if MODEL.exists() else parser.error(f'모델 파일이 없음: {MODEL}')
        except ModuleNotFoundError as error:
            parser.error(f'{error.name}이 없음. python3 대신 .venv/bin/python으로 실행하세요')
    common.common.AUTO = args.auto
    if (ROOT/'log').is_dir():
        sys.stdout = Tee(sys.stdout, ROOT/'log/book_vision.log')
    print('실행: book_vision '+' '.join(sys.argv[1:]))
    poses = yaml.safe_load((CONFIG/'taught_poses.yaml').read_text())
    taught = np.array(poses['book_grasp_rough']['tcp_base_mm_deg'], float)
    if args.stage == 'ref':
        try:
            make_ref(poses, camera_in_tcp(poses['book_grasp_rough']['tcp_name']), finder)
        except ValueError as error:
            print(f'중단: {error}')
            raise SystemExit(1) from None
        return
    import rclpy
    from rclpy.signals import SignalHandlerOptions
    from dsr_msgs2 import srv
    from assistant_robot.pen_path import require
    from assistant_robot.pen_real import RG2, Arm
    book = book_pick.settings(yaml.safe_load((CONFIG/'pen_real.yaml').read_text()))
    speed, acc = book_pick.EMPTY_JOINT
    cfg = dict(book, joint_speed_deg_s=speed, joint_acc_deg_s2=acc)
    home = yaml.safe_load((CONFIG/'m0609_home.yaml').read_text())
    with (ROOT/'build/pen_real.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        rclpy.init(args=[], signal_handler_options=SignalHandlerOptions.NO)
        node, hand = rclpy.create_node('book_vision'), None
        try:
            require(all(poses[k]['tcp_name'] == cfg['tcp'] for k in ('book_grasp_rough', 'book_carry', 'book_place')), '저장한 자세의 TCP가 다름')
            arm, camera = Arm(node, cfg), camera_in_tcp(cfg['tcp'])
            arm.ready(cfg['tcp'])
            if args.stage in ('resume', 'back'):
                points = grasp_plan(arm, cfg, home, poses, yaml.safe_load(LAST.read_text())['grasp'])
            else:
                views, names = plan(arm, home, camera)
            if args.stage == 'plan':
                return
            require(arm.call('system/get_robot_mode', srv.GetRobotMode).robot_mode == 1, '자동 모드가 아님')
            if args.stage != 'shoot':
                hand = RG2(node, book)
            if args.stage in ('hover', 'cycle'):
                ref = yaml.safe_load(REF.read_text())
                require(np.allclose(ref['grasp'], taught, atol=.01), '기준을 만든 뒤 book_grasp_rough가 바뀜. shoot, ref를 다시 하세요')
                _, _, width = hand.read()
                require(width > 90, f'집게가 {width} mm로 닫혀 있음. 잡은 것을 받치고 gripper.py open으로 먼저 여세요')
            if args.stage not in ('resume', 'back'):
                at_home(arm, home)
            if args.auto:
                print('3초 뒤 자동으로 움직입니다. 멈추려면 Ctrl+C, 위험하면 비상정지', flush=True)
                time.sleep(3)
            if args.stage == 'shoot':
                shoot(arm, Eye(node, args.camera), views, names)
                return
            if args.stage in ('hover', 'cycle'):
                spot = USED[-1]  # 다 찍은 자리. HOME에 들르지 않고 여기서 바로 책 앞으로 간다.
                grasp, points = find_book(arm, Eye(node, args.camera), views, camera, finder, taught, ref,
                                          lambda new: grasp_plan(arm, cfg, home, poses, new, (spot, views[spot])))
                LAST.write_text(yaml.safe_dump(dict(grasp=[float(v) for v in grasp])))
            arm.cfg = book  # 책을 다룰 때는 book_pick이 구간마다 속도를 정한다.
            if args.stage == 'hover':
                common.common.ask('그리퍼를 96 mm로 엽니다')
                hand.command(False)
                common.common.ask('책 앞 100 mm까지 갑니다. 잡지 않습니다')
                book_pick.go(arm, hand, book, points, (spot, 'front'), False)
                print('두 손가락 사이에 책 윗부분이 오는 방향인지 보세요', flush=True)
                time.sleep(3)
                book_pick.leave(arm, hand, book, points, ('front', 'home'))
            elif args.stage == 'back':
                book_pick.back(arm, hand, book, points)
            else:
                if args.stage == 'cycle':
                    book_pick.cycle(arm, hand, book, points, spot)
                else:
                    book_pick.resume(arm, hand, book, points)
                book_pick.return_home(arm, hand, book, points)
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
