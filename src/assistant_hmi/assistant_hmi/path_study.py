"""한 동작의 이동마다 갈 수 있는 길 여러 개를 계산해 비교한다. 관리자 앱의 카메라 화면이 그 과정을 보여 준다.

로봇(모드 1)은 막힌 것이 없으면 비교하지 않고 곧장 가므로 보여 줄 계산이 없다. 그래서 같은 물건 배치와 같은 길 찾기
(scripts/route_run.py, assistant_grasp)로 앱이 따로 계산한다. 로봇에는 아무것도 보내지 않는다.
사용법: python -m assistant_hmi.path_study pen '{"blocks": [[x, y, z, 가로, 세로, 높이]], "spot": null}' → 비교 결과(JSON). 길이는 mm다.
"""
import json
import logging
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import yaml

from .motion_log import trail

ROOT = Path(__file__).resolve().parents[3]
# 동작마다 (설명, 출발, 도착, 물건을 쥐었는지). view는 책상 전체를 보는 자세다. 나머지는 taught_poses.yaml의 이름이다.
LEGS = {
    'eraser': (('지우개로 다가가기', 'view', 'eraser_lift', False), ('지우개 옮기기', 'eraser_lift', 'eraser_carry', True)),
    'eraser_return': (('지우개로 다가가기', 'view', 'eraser_carry', False), ('지우개 옮기기', 'eraser_carry', 'eraser_lift', True)),
    'pen': (('펜으로 다가가기', 'view', 'pen_lift', False), ('펜 옮기기', 'pen_lift', 'pen_carry', True)),
    'pen_return': (('펜으로 다가가기', 'view', 'pen_desk_lift', False), ('펜 옮기기', 'pen_desk_lift', 'pen_holder_above', True)),
    'book': (('책으로 다가가기', 'view', 'book_front', False), ('책 옮기기', 'book_pull', 'book_carry', True))}
# 가운데에서 이만큼(mm) 비켜 가는 길들을 곧장 가는 길과 견준다. 로봇의 앞이 X, 왼쪽이 Y다.
WAYS = (('위로 넘어가기', (0, 0, 130)), ('왼쪽으로 돌기', (0, 150, 40)), ('오른쪽으로 돌기', (0, -150, 40)), ('안쪽으로 돌기', (-130, 0, 40)))
DOTS, TRIES = 40, 300          # 길 하나에서 거리를 잴 자리 수, 나무를 뻗는 횟수의 한도
LONGEST = 20.0                 # 이 시간(초) 안에 끝나지 않으면 그만둔다.


def turned(path):
    """길을 다 갈 때 가장 많이 도는 관절의 각도(도). 로봇도 이것으로 길을 고른다."""
    return float(np.abs(np.diff(path, axis=0)).sum(0).max())


class Study:
    """한 동작의 주변과 길 찾기를 묶는다."""

    def __init__(self, task, blocks=(), spot=None):
        """동작 이름, 새로 발견한 물건의 상자들, 물건이 실제로 있는 (X, Y)를 받는다."""
        for folder in ('scripts', 'src/assistant_robot', 'src/assistant_grasp'):
            sys.path.insert(0, str(ROOT / folder))
        import book_pick
        import route_run
        from assistant_grasp import route
        self.robot, self.route, self.task, self.spot = route_run, route, task, spot
        config = ROOT / 'src/assistant_robot/config'
        poses, views = (yaml.safe_load((config / name).read_text(encoding='utf-8')) for name in ('taught_poses.yaml', 'view_poses.yaml'))
        self.tcp = {name: one['tcp_base_mm_deg'] for name, one in poses.items() if isinstance(one, dict) and 'tcp_base_mm_deg' in one}
        self.tcp.update({f'book_{name}': one for name, one in book_pick.targets(poses).items()})
        self.view = np.array(views['desk_all']['joints_deg'], float)
        self.held = route_run.held_shape(task, poses)
        self.new = {f'새 물건 {number}': {'center': one[:3], 'size': one[3:]} for number, one in enumerate(blocks, 1)}
        self.fixed = {**route_run.er.fixed_boxes(), 'shelf_book': route_run.SHELF_BOOK}

    def joints(self, name, near):
        """자세 이름의 관절 각도(도)를 near에서 가까운 것으로 구한다. 물건이 옮겨져 있으면 집는 자리를 그만큼 옮긴다."""
        if name == 'view':
            return self.view
        tcp = np.array(self.tcp[name], float)
        if self.spot is not None and name == LEGS[self.task][0][2]:
            tcp[:2] = self.spot
        return self.robot.joints_near(tcp, near)

    def finder(self, start, end, held, seed):
        """한 이동의 검사 조건을 만든다. 원래 물건 옆에 저장한 자리면 그 거리까지는 다가가도 된다(route_run.find_way와 같다)."""
        robot, boxes, width = self.robot, {**self.fixed, **self.new}, 25. if held else robot_open(self.robot)
        shape = self.held if held else None
        ends = robot.gaps(boxes, np.radians([start, end]), width, shape).min(0)
        limit = np.minimum(robot.AWAY_MM, ends - 3)
        body = min(robot.er.BODY_MM, float(robot.er.self_gap(np.radians([start, end]), width).min()) - 1)

        class Way(self.route.Route):
            """로봇이 쓰는 것과 같은 조건으로 자세를 검사한다."""

            def near(self, joints):
                """자세마다 물건마다 떨어진 거리 (N, 물건 수)."""
                return robot.gaps(boxes, joints, width, shape)

            def clear(self, joints):
                """관절 한계 안이고 물건과 로봇 자신에게서 떨어져 있는지 반환한다."""
                return ((np.abs(joints) <= robot.er_limit()).all(1) & (self.near(joints) >= limit).all(1)
                        & (robot.er.self_gap(joints, width) >= body))
        return Way(self.route.Scene(boxes), width, seed=seed), list(boxes)

    def middle(self, start, end, shift):
        """곧장 가는 길의 가운데에서 shift만큼 비킨 자세의 관절 각도(도)를 구한다."""
        from scipy.spatial.transform import Rotation
        center = (start + end) / 2
        hand = self.robot.hand_pose_of(center) + shift
        from assistant_grasp.reach import hand_of
        turn = Rotation.from_matrix(hand_of(np.radians(center)[None])[0][:3, :3]).as_euler('ZYZ', degrees=True)
        return self.robot.joints_near([*hand, *turn], center)

    def candidate(self, name, points, held, seed):
        """points(도)를 차례로 지나는 길 하나를 찾아, 지나는 자리마다 물건까지의 거리와 함께 반환한다."""
        finder, names = self.finder(points[0], points[-1], held, seed)
        path, trees, why = [points[0]], [], ''
        self.route.note = lambda kind, **values: trees.append(values)      # 뻗은 가지를 그릴 수 있게 받는다.
        for goal in points[1:]:
            begin = np.radians(path[-1])
            if name == '곧장 가기':
                path.append(goal)
                continue
            try:
                path += [*np.degrees(finder.plan(begin, np.radians(goal), TRIES))][1:]
            except ValueError:
                path, why = [*path, goal], '길을 찾지 못함'
                break
        path = np.array(path)
        far = np.r_[0, np.cumsum(np.abs(np.diff(path, axis=0)).max(1))]
        spots = np.stack([np.interp(np.linspace(0, far[-1], DOTS), far, column) for column in path.T], 1)
        clear, gaps = finder.clear(np.radians(spots)), finder.near(np.radians(spots))
        if not why and not clear.all():
            first = int(np.flatnonzero(~clear)[0])
            short = gaps[first] - np.minimum(self.robot.AWAY_MM, gaps[[0, -1]].min(0) - 3)
            why = '새 물건에 막힘' if names[int(short.argmin())].startswith('새 물건') else '원래 있는 물건과 가까움' if short.min() < 0 else '팔이 닿지 않음'
        # 출발과 도착은 모든 길이 같으므로 가운데에서만 거리를 견준다. 바닥이 되는 것은 뺀다.
        floor = [number for number, one in enumerate(names) if one not in self.robot.FLAT]
        return {'name': name, 'path': trail(path).round(1).tolist(), 'dots': trail_points(spots), 'good': clear.tolist(),
                'near': round(float(gaps[DOTS // 5:-DOTS // 5, floor].min())), 'turned': round(turned(path)), 'why': why,
                'trees': [edges(tree) for values in trees for tree in values['trees']]}

    def leg(self, title, start, end, held):
        """이동 하나의 길들을 비교한다. 막히지 않은 것 가운데 팔이 가장 적게 도는 길이 best다."""
        start = self.view if start == 'view' else self.joints(start, self.view)
        end = self.joints(end, start)
        ways = [self.candidate('곧장 가기', [start, end], held, 0)]
        for seed, (name, shift) in enumerate(WAYS):
            try:
                ways.append(self.candidate(name, [start, self.middle(start, end, np.array(shift, float)), end], held, seed))
            except ValueError:                      # 그쪽으로는 팔이 닿지 않는다.
                continue
        good = [number for number, way in enumerate(ways) if not way['why']]
        return {'kind': 'study', 'title': title, 'ways': ways, 'best': min(good, key=lambda number: ways[number]['turned'], default=None)}


def robot_open(robot):
    """집게를 연 폭(mm)."""
    return robot.ev.OPEN_MM


def trail_points(joints):
    """관절 각도(도)마다 손끝의 위치를 반환한다."""
    from .motion_log import hands
    return hands(joints)[:, :3, 3].round(1).tolist()


def edges(tree):
    """나무 하나를 손끝이 지나는 선분들로 바꾼다."""
    spots = np.array(trail_points(np.degrees(tree[0])))
    return [[spots[parent].tolist(), spots[number].tolist()] for number, parent in enumerate(tree[1]) if parent >= 0]


def ask(task, blocks=(), spot=None):
    """다른 프로그램으로 천천히 계산해 결과를 받는다. 로봇 프로그램이 쓰는 계산 능력을 빼앗지 않는다. 못 하면 빈 목록이다."""
    slow = {**os.environ, 'OMP_NUM_THREADS': '1', 'OPENBLAS_NUM_THREADS': '1'}
    try:
        done = subprocess.run(['nice', '-n', '15', sys.executable, '-m', __name__, task, json.dumps({'blocks': list(blocks), 'spot': spot})],
                              cwd=Path(__file__).parents[1], env=slow, capture_output=True, text=True, timeout=LONGEST, check=True)
        return json.loads(done.stdout)
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        logging.warning('길을 비교하지 못했습니다: %s', getattr(error, 'stderr', '') or error)
        return []


def study(task, blocks=(), spot=None):
    """동작 이름의 이동마다 비교한 결과를 반환한다."""
    work, legs = Study(task, blocks, spot), []
    for leg in LEGS[task]:
        try:
            legs.append(work.leg(*leg))
        except ValueError:                          # 출발이나 도착 자리에 팔이 닿지 않는다.
            continue
    return legs


if __name__ == '__main__':
    print(json.dumps(study(sys.argv[1], **json.loads(sys.argv[2])), ensure_ascii=False))
