"""모드 2가 잡을 곳과 길을 계산하는 과정을 받아, 앱이 그릴 만큼만 추린다.

입력은 assistant_grasp의 trace.py가 남기는 임시 파일이다. 보고 있다고 알리는 동안에만 남는다. 지난 계산이 화면에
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


class PlanTrace:
    """지금 하는 계산만 들고 있는다. poll을 부르는 동안에만 계산 과정이 남는다."""

    def __init__(self, folder=FOLDER):
        """폴더를 정한다. 켜기 전에 남은 파일은 지난 계산이므로 쓰지 않는다."""
        self.folder, self.begin, self.seen, self.items = folder, time.time(), set(), []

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
            self.items = [(number, at, thin_grasps(values))]
        elif kind == 'route':
            self.items.append((number, at, {**thin_route(values), 'joints': values['path']}))
        elif kind == 'mission':                            # 정한 계획에 쓰지 않은 길은 뺀다.
            used = [path for _, path, _ in values['steps'] if path is not None]
            self.items = [item for item in self.items if item[2]['kind'] != 'route' or item[2]['joints'] is not None and any(
                len(path) == len(item[2]['joints']) and np.allclose(path, item[2]['joints']) for path in used)]

    def drop_before(self, at):
        """로봇이 at에 움직이기 시작했으면 그 전의 계산은 끝난 것이므로 버린다."""
        self.items = [item for item in self.items if item[1] > at]

    def get(self, number):
        """번호로 계산 하나를 반환한다. 이미 버렸으면 None이다."""
        return next(({key: value for key, value in item.items() if key != 'joints'}
                     for one, _, item in self.items if one == number), None)
