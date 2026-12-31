#!/usr/bin/env python3
"""판을 내려다보는 자세와, 로봇이 지금 있는 곳에서 그 자세로 바로 가는 길을 정한다. **아직 계산만 한다. 로봇은 움직이지 않는다.**

사용법: .venv/bin/python scripts/board_ready.py plan                     HOME에서 가는 길 계산
        .venv/bin/python scripts/board_ready.py plan -- -48 -5 97 -2 88 42   그 관절 자세(도)에서 가는 길 계산

HOME에 들르지 않는다. 손이 낮으면 먼저 곧게 올린다. 사진을 찍기 전이므로 원래 있는 물건(팀 scene.yaml)만 피한다.
"""
import argparse
from typing import NamedTuple

import numpy as np
import yaml

import eraser_route as er
import eraser_vision as ev
import recover_home
import route_run as rr

# 판의 가운데를 50 cm 앞에서 22도 기울여 보는 자세(도). 닦는 영역과 보드 지우개 자리가 한 장에 들어온다.
# 12월 29~30일 사진 209장으로 구한 천장 조명의 위치로 계산해, 닦는 영역에 조명이 비치지 않는 것을 골랐다. 실물 확인 전이다.
VIEW_DEG = (-23.007, 4.476, 74.703, 20.056, 92.022, -23.49)
LOW_MM = ev.SAFE_Z_MM  # 200. TCP가 이보다 낮으면 옆으로 가기 전에 곧게 올린다. HOME은 215라 그대로 간다.
ARRIVED_DEG = .5      # 이 안이면 이미 그 자세에 있는 것이다


class Trip(NamedTuple):
    """지금 있는 곳에서 판 위까지의 길."""

    lift: np.ndarray | None     # 먼저 곧게 올라갈 TCP(mm, 도). 필요 없으면 None
    path: list                  # 지나갈 관절 자세(도). 처음은 출발, 끝은 VIEW_DEG다


def to_view(joints, width=ev.OPEN_MM, boxes=None):
    """joints(도)에서 VIEW_DEG까지의 Trip을 구한다. 갈 수 없으면 ValueError."""
    joints, goal, top = np.asarray(joints, float), np.array(VIEW_DEG), None
    if abs(joints-goal).max() < ARRIVED_DEG:
        return Trip(None, [joints])
    around = rr.Around(dict(new={}, hidden={}), 'look', {}, (None, goal), (None, goal), True)
    around.fixed, around.width = boxes or er.fixed_boxes(), float(width)
    # 길 찾기는 원래 있는 물건이면 도착 자리에 바짝 붙어 있어도 넘어간다. 판 위 자리는 비어 있어야 하므로 따로 본다.
    near = rr.gaps(around.fixed, np.radians(goal), around.width)[0]
    if near.min() < rr.AWAY_MM:
        raise ValueError(f'판을 볼 자리가 {list(around.fixed)[int(near.argmin())]}에 막힘. 치워 주세요')
    if rr.hand_pose_of(joints)[2] < LOW_MM:
        top, joints = raised(joints)
    return Trip(top, rr.find_way(around, joints, goal, True))


def raised(joints):
    """그 자리에서 곧게 LOW_MM까지 올린 (TCP, 관절 도). 판의 먼 끝처럼 다 올릴 수 없으면 닿는 데까지만 올린다."""
    from assistant_grasp.reach import hand_of
    from scipy.spatial.transform import Rotation
    hand = hand_of(np.radians(joints)[None])[0]
    pose = np.r_[rr.hand_pose_of(joints), Rotation.from_matrix(hand[:3, :3]).as_euler('ZYZ', degrees=True)]
    top, joints = recover_home.lift(joints, pose, LOW_MM)
    if top is None:
        raise ValueError(f'손이 낮은데(TCP 높이 {pose[2]:.0f} mm) 곧게 올릴 수 없음. 관리자 앱의 수동 조작으로 옮기세요')
    return top, joints


def seconds(path, speed=ev.FAST['joint_speed_deg_s'], acc=ev.FAST['joint_acc_deg_s2']):
    """길을 가는 데 걸리는 시간(초)의 어림값. 자리마다 멈춘다."""
    turns = abs(np.diff(path, axis=0)).max(axis=1) if len(path) > 1 else []
    return float(sum(d/speed+speed/acc if d > speed**2/acc else 2*np.sqrt(d/acc) for d in turns))


def main():
    parser = argparse.ArgumentParser(formatter_class=argparse.RawDescriptionHelpFormatter, description=__doc__)
    parser.add_argument('stage', choices=('plan',))
    parser.add_argument('joints', nargs='*', type=float, help='출발하는 관절 자세 여섯 개(도)')
    args = parser.parse_args()
    home = yaml.safe_load((rr.CONFIG/'m0609_home.yaml').read_text())['home_joints_deg']
    if len(args.joints) not in (0, 6):
        parser.error('관절 자세는 여섯 개')
    try:
        trip = to_view(args.joints or home)
    except ValueError as error:
        print(f'중단: {error}')
        raise SystemExit(1) from None
    if trip.lift is not None:
        print(f'먼저 높이 {trip.lift[2]:.0f} mm까지 곧게 올림')
    print(f'{len(trip.path)-1}번 이동, {seconds(trip.path):.1f}초쯤')
    for joints in trip.path:
        print(' ', np.round(joints, 1).tolist())


if __name__ == '__main__':
    main()
