"""로봇이 길을 계산하는 과정을 받아, 앱이 그릴 만큼만 추린다. 모드 2면 잡을 곳을 고르는 과정도 받는다.

입력은 assistant_grasp의 trace.py가 남기는 임시 파일이다. 모드 1(route_run.py)도 같은 길 찾기를 써서 함께 남는다. 보고 있다고 알리는 동안에만 남는다. 지난 계산이 화면에
쌓이지 않도록, 새 물건의 계산이 시작되거나 로봇이 움직이거나 KEEP초가 지나면 앞의 것을 모두 버린다.
"""
import os
import pickle
import tempfile
import time
from pathlib import Path

import numpy as np

from .motion_log import hands, trail

FOLDER = Path(tempfile.gettempdir()) / f'grasp_trace_{os.getuid()}'      # trace.py와 같은 폴더
KEEP = 20.0          # 계산이 끝난 뒤 이만큼(초) 지나면 화면에서 뺀다.
OLD = 5.0            # 읽은 파일을 지우기까지의 시간. RViz로 함께 보는 사람이 먼저 읽을 수 있게 둔다.
NEAR = 3.0           # 관절이 모두 길에서 이 각도(도) 안이면 그 길을 지나는 것으로 본다.
DOTS, ARCS, MISSES = 300, 200, 400       # 까닭마다 보일 후보 수, 비교한 이동 수, 부딪혀 버린 가지 수


def few(rows, count):
    """rows에서 고르게 count개만 뽑는다."""
    return rows if len(rows) <= count else rows[np.linspace(0, len(rows) - 1, count).astype(int)]


def thin_grasps(values):
    """잡을 곳 후보와 비교한 이동을 추린다. state는 0 안 닿음, 1 부딪힘, 2 건너뜀, 3 가능이다."""
    state, tips = np.asarray(values['state']), np.asarray(values['tips'])
    shown = np.sort(np.concatenate([few(np.flatnonzero(state == kind), DOTS) for kind in range(4)]))
    starts, ends, kinds, _, scores, total = values['moves']
    good = np.flatnonzero(kinds == 3)
    good = good[np.argsort(-scores[good])][:30]
    picked = np.r_[few(np.flatnonzero(kinds != 3), ARCS), good].astype(int)
    share = np.linspace(0, 1, 9)[:, None, None]
    arcs = hands(np.degrees(starts[picked] * (1 - share) + ends[picked] * share).reshape(-1, 6))[:, :3, 3]
    best = values['best']
    return {'kind': 'grasps', 'counts': [int((state == kind).sum()) for kind in range(4)], 'pairs': int(total),
            'dots': tips[shown].round().tolist(), 'states': state[shown].tolist(),
            'arcs': arcs.reshape(9, -1, 3).transpose(1, 0, 2).round().tolist(), 'usable': kinds[picked].tolist(),
            'best': None if best is None else {'hand': np.asarray(best[0]).round(4).tolist(), 'width': float(best[1]),
                                               'score': float(best[2])}}


def thin_route(values):
    """길을 찾으며 뻗은 가지와 찾은 길을 추린다."""
    trees = []
    for nodes, parents in values['trees']:
        spots, parents = hands(np.degrees(nodes))[:, :3, 3].round(), np.array(parents, int)
        trees.append(np.stack([spots[parents[1:]], spots[1:]], 1).tolist())
    missed = np.array(values.get('missed', ())).reshape(-1, 2, 6)
    missed = few(missed, MISSES)
    return {'kind': 'route', 'trees': trees, 'found': bool(values['found']), 'checked': int(values.get('checked', 0)),
            'missed': hands(np.degrees(missed)).reshape(-1, 2, 4, 4)[:, :, :3, 3].round().tolist() if len(missed) else [],
            'path': trail(np.degrees(values['path'])).round(1).tolist() if values['path'] is not None else []}


def ends_of(values):
    """길 찾기의 출발과 도착 관절(라디안)을 반환한다. 알 수 없으면 None이다."""
    if len(values['trees']) == 2:
        return np.array([values['trees'][0][0][0], values['trees'][1][0][0]])
    return None if values['path'] is None else np.array(values['path'])[[0, -1]]


def turned(path):
    """길을 다 갈 때 가장 많이 도는 관절의 각도를 반환한다. 로봇은 이것이 가장 작은 길을 고른다."""
    return np.abs(np.diff(path, axis=0)).sum(0).max()


def far_from(path, joints):
    """관절 각도가 길(모두 도)에서 벗어난 정도를 반환한다. 가장 많이 벗어난 관절로 잰다."""
    parts = [np.linspace(a, b, max(2, int(np.abs(b - a).max()) + 1)) for a, b in zip(path, path[1:])]
    return np.abs(np.concatenate(parts) - joints).max(1).min()


class PlanTrace:
    """지금 하는 계산만 들고 있는다. poll을 부르는 동안에만 계산 과정이 남는다."""

    def __init__(self, folder=FOLDER):
        """폴더를 정한다. 켜기 전에 남은 파일은 지난 계산이므로 쓰지 않는다."""
        self.folder, self.begin, self.seen, self.items = folder, time.time(), set(), []
        self.legs = []       # 이동마다 {ends 출발과 도착, ways 찾은 길들, numbers 계산 번호들}. 한 이동의 길은 잇달아 여러 번 찾는다.

    def poll(self):
        """보고 있다고 알리고, 새로 남은 계산을 읽어 지금 보일 [(번호, 받은 때, 내용)]을 반환한다."""
        self.folder.mkdir(mode=0o700, exist_ok=True)
        (self.folder / 'on').touch()
        for file in sorted(self.folder.glob('*.pkl')):
            number = int(file.name.split('_')[0])
            at = number / 1e9
            if file.name not in self.seen and at >= self.begin:
                self.seen.add(file.name)
                try:
                    self._add(number, at, *pickle.loads(file.read_bytes()))
                except (OSError, EOFError, pickle.UnpicklingError, KeyError, ValueError):
                    continue
            if time.time() - at > OLD:
                file.unlink(missing_ok=True)
                self.seen.discard(file.name)
        if self.items and time.time() - self.items[-1][1] > KEEP:
            self.items = []
        return self.items

    def _add(self, number, at, kind, values):
        """계산 하나를 더한다. 새 물건의 후보가 오면 앞의 계산은 버린다."""
        if kind == 'grasps':
            self.items, self.legs = [(number, at, thin_grasps(values))], []
        elif kind == 'route':
            compared = self._compare(number, values)       # 목록에서 옛 계산을 빼므로 더하기 전에 부른다.
            self.items.append((number, at, {**thin_route(values), **compared, 'joints': values['path']}))
        elif kind == 'mission':                            # 정한 계획에 쓰지 않은 길은 뺀다.
            used = [path for _, path, _ in values['steps'] if path is not None]
            self.items = [item for item in self.items if item[2]['kind'] != 'route' or item[2]['joints'] is not None and any(
                len(path) == len(item[2]['joints']) and np.allclose(path, item[2]['joints']) for path in used)]

    def _compare(self, number, values):
        """같은 이동에서 앞서 찾은 길과 비교해, 고른 길(path)과 나머지(others)와 몇 번째인지(turn)를 반환한다."""
        ends = ends_of(values)
        if ends is None:
            return {'others': [], 'turn': 1}
        path = None if values['path'] is None else np.array(values['path'])
        same = self.legs and np.allclose(self.legs[-1]['ends'], ends, atol=1e-4)
        again = same and path is not None and any(len(path) == len(way) and np.allclose(path, way) for way in self.legs[-1]['ways'])
        if not same or again:                              # 다른 이동이거나, 가기 직전에 처음부터 다시 찾는 것이다.
            old = [leg for leg in self.legs if np.allclose(leg['ends'], ends, atol=1e-4)]
            gone = {one for leg in old for one in leg['numbers']}
            self.items = [item for item in self.items if item[0] not in gone]
            self.legs = [leg for leg in self.legs if not any(leg is one for one in old)][-20:] + [{'ends': ends, 'ways': [], 'numbers': []}]
        leg = self.legs[-1]
        leg['numbers'].append(number)
        if path is not None:
            leg['ways'] = sorted([*leg['ways'], path], key=turned)
        lines = [trail(np.degrees(way)).round(1).tolist() for way in leg['ways']]
        return {'path': lines[0] if lines else [], 'others': lines[1:], 'turn': len(leg['numbers']),
                'degrees': [round(float(np.degrees(turned(way)))) for way in leg['ways']]}

    def _leg(self, joints):
        """관절 각도(도)로 보아 지금 지나는 이동을 반환한다. 막 도착한 것보다 이제 떠날 것을, 옛것보다 새것을 고른다."""
        near = [leg for leg in self.legs if leg['ways'] and far_from(np.degrees(leg['ways'][0]), joints) < NEAR]
        going = [leg for leg in near if np.abs(np.degrees(leg['ends'][1]) - joints).max() >= NEAR]
        starting = [leg for leg in going if np.abs(np.degrees(leg['ends'][0]) - joints).max() < NEAR]
        middle = [leg for leg in going if not any(leg is one for one in starting)]
        return middle[-1] if middle else starting[0] if starting else near[-1] if near else None

    def route(self, joints):
        """지금 지나는 길을 손끝이 지나는 점들로 반환한다. 계산한 길 위에 있지 않으면 비어 있다."""
        leg = self._leg(np.array(joints, float))
        return trail(np.degrees(leg['ways'][0])).round(1).tolist() if leg else []

    def keep_going(self, joints):
        """로봇이 움직이는 동안에는 지금 지나는 이동의 계산만 남긴다."""
        leg = self._leg(np.array(joints, float))
        self.items = [item for item in self.items if leg and item[0] in leg['numbers']]

    def drop_before(self, at):
        """로봇이 at에 움직이기 시작했으면 그 전의 계산은 끝난 것이므로 버린다."""
        self.items = [item for item in self.items if item[1] > at]

    def get(self, number):
        """번호로 계산 하나를 반환한다. 이미 버렸으면 None이다."""
        return next(({key: value for key, value in item.items() if key != 'joints'}
                     for one, _, item in self.items if one == number), None)
