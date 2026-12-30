"""로봇이 움직인 기록을 읽어 한 순간의 모습과 기간별 값으로 바꾼다.

입력은 모드 2(assistant_grasp)가 실기 때 남기는 records/<날짜>_session 폴더의 events.jsonl(판단과 단계),
robot.jsonl(관절과 토크), scene.yaml(책상과 물건)이다. 파일을 읽기만 하고 로봇에는 접근하지 않는다.
실기 중에는 파일이 계속 늘어나므로 새로 늘어난 줄만 이어 읽는다. 길이는 mm, 각도는 도다.
"""
import json
from bisect import bisect_right
from collections import namedtuple
from datetime import datetime, timedelta
from functools import cached_property

import numpy as np
import yaml

from .arm import FIXED, JOINTS

TIP = 237.2                       # 손목 끝에서 다 닫은 손끝까지. 기록의 손 자세가 이 점을 기준으로 한다.
Kind = namedtuple('Kind', 'name unit axes what field part')
XYZ = ('X', 'Y', 'Z')
# 화면에서 고르는 데이터. what, field, part는 robot.jsonl에서 값을 꺼낼 곳이다.
KINDS = {
    'joint_torque': Kind('관절 토크', 'Nm', JOINTS, 'joint_torque', 'value', slice(6)),
    'external_torque': Kind('외부에서 받은 토크', 'Nm', JOINTS, 'external_torque', 'value', slice(6)),
    'force': Kind('손끝 힘', 'N', XYZ, 'tool_force', 'value', slice(3)),
    'moment': Kind('손끝을 비트는 힘', 'Nm', XYZ, 'tool_force', 'value', slice(3, 6)),
    'gap': Kind('계획한 길과의 차이', 'mm', ('거리',), '', '', None),
    'gripper': Kind('그리퍼 폭', 'mm', ('폭',), '', '', None),
    'angle': Kind('관절 각도', '°', JOINTS, 'joints', 'deg', slice(6)),
    'speed': Kind('관절 속도', '°/s', JOINTS, 'joints', 'deg_s', slice(6))}
THINGS = {'math_book': '수학책', 'pen': '네임펜', 'eraser': '지우개', 'board_eraser': '보드마카 지우개',
          'board_marker': '보드마카', 'wipe': '판 지우기'}
STARTS = ('step', 'move')                                  # 로봇이 새 길을 따라가기 시작하는 기록
STOPS = ('failed', 'stopped', 'end', 'moved', 'cycle')     # 따라가던 길이 끝난 것으로 보는 기록


def hands(degrees):
    """관절 각도(도) 여러 개에서 손끝 자세 (N, 4, 4)를 한 번에 구한다. 길이는 mm다."""
    joints = np.radians(np.asarray(degrees, float).reshape(-1, 6))
    now = np.broadcast_to(np.eye(4), (len(joints), 4, 4))
    for number, fixed in enumerate(FIXED):
        fixed = fixed.copy()
        fixed[:3, 3] *= 1000
        spin = np.broadcast_to(np.eye(4), (len(joints), 4, 4)).copy()
        cos, sin = np.cos(joints[:, number]), np.sin(joints[:, number])
        spin[:, 0, 0], spin[:, 0, 1], spin[:, 1, 0], spin[:, 1, 1] = cos, -sin, sin, cos
        now = now @ fixed @ spin
    now = now.copy()
    now[:, :3, 3] += now[:, :3, 2] * TIP
    return now


def trail(path):
    """관절 각도로 적힌 길을 손끝이 지나는 점들 (N, 3)로 바꾼다."""
    path = np.asarray(path, float)
    parts = [np.linspace(a, b, max(2, int(np.abs(b - a).max() / 3) + 2))[1:] for a, b in zip(path, path[1:])]
    return hands(np.concatenate([path[:1], *parts]))[:, :3, 3]


def distance(points, line):
    """점마다 꺾은선 line까지의 가장 가까운 거리를 구한다."""
    if len(line) < 2:
        return np.linalg.norm(points - line[0], axis=1)
    start, along = line[:-1], np.diff(line, axis=0)
    away = points[:, None] - start
    share = np.clip((away * along).sum(-1) / np.maximum((along ** 2).sum(-1), 1e-9), 0, 1)
    return np.linalg.norm(away - share[..., None] * along, axis=-1).min(1)


def describe(event):
    """기록 한 건을 (무슨 일, 자세한 내용, 색)으로 바꾼다."""
    kind, thing = event['kind'], THINGS.get(event.get('thing'), event.get('thing') or '')
    state = event.get('state') or {}
    if kind == 'gripper':
        return ('그리퍼', f"{event['asked']:.0f}mm로 요청 → {width_of(event):.0f}mm"
                f"{' · 물건 닿음' if state.get('gripped') else ''}", '')
    if kind == 'hold':
        return ('쥐고 있는지 확인', f"폭 {width_of(event):.0f}mm · {'쥐고 있음' if state.get('gripped') else '빈손'}",
                '' if state.get('gripped') else 'bad')
    if kind == 'check':
        return f"확인: {event['name']}", event['result'], '' if event['good'] else 'bad'
    if kind == 'plan':
        score = f"잡는 점수 {event['score']:.2f}" if 'score' in event else ''
        return '방법 정함', ' · '.join(filter(None, (thing, score, *event['notes']))), ''
    if kind in ('survey', 'items'):
        found = ', '.join(THINGS.get(one['name'], one['name']) for one in event['items'])
        return '물건 찾음', found or '없음', '' if found else 'warn'
    text = {'start': ('실행 시작', f"속도 {event.get('percent')}%"), 'end': ('실행 끝', ''),
            'cycle': (event.get('name'), ''), 'step': (event.get('name'), ''), 'move': ('이동', event.get('why')),
            'shelf': ('책장 확인', ''), 'pose': ('물건 자세를 잼', thing), 'moved': ('다 옮김', thing),
            'skipped': ('건너뜀', thing), 'failed': ('실패', f"{thing} · {event.get('why')}"),
            'stopped': ('멈춤', event.get('why')), 'camera_lost': ('카메라 끊김', event.get('why')),
            }.get(kind, (kind, thing))
    return *text, {'failed': 'bad', 'stopped': 'bad', 'camera_lost': 'warn', 'skipped': 'warn'}.get(kind, '')


def width_of(event):
    """그리퍼 기록에서 손가락 사이 거리를 반환한다."""
    return float(event['state']['width_mm'])


class Session:
    """실행 한 번의 기록. refresh를 부를 때마다 새로 늘어난 줄을 이어 읽는다."""

    def __init__(self, folder):
        """폴더 이름의 날짜와 시각에서 시작한 때를 정한다. 폴더 이름에는 연도가 없어 파일 날짜로 채운다."""
        self.folder, self.id = folder, folder.name
        written = datetime.fromtimestamp((folder / 'events.jsonl').stat().st_mtime)
        begin = datetime.strptime(f'{written.year}{folder.name[:11]}', '%Y%m%d_%H%M%S')
        if begin > written + timedelta(days=1):
            begin = begin.replace(year=written.year - 1)
        self.begin, self.events, self.done = begin.timestamp(), [], {}
        self.values = {what: (np.zeros(0), {}) for what in ('joints', 'joint_torque', 'external_torque', 'tool_force')}
        self.trails, self.photos = {}, []                  # photos는 (찍은 때, 사진 파일들의 공통 이름)이다.

    @cached_property
    def layout(self):
        """그날의 책상 배치와 물건 크기를 반환한다."""
        try:
            return yaml.safe_load((self.folder / 'scene.yaml').read_text(encoding='utf-8')) or {}
        except (OSError, yaml.YAMLError):
            return {}

    def _new_lines(self, name):
        """파일에 새로 다 적힌 줄만 읽는다. 적는 중인 마지막 줄은 다음에 읽는다."""
        path, done = self.folder / name, self.done.get(name, 0)
        try:
            if path.stat().st_size <= done:
                return []
            with path.open('rb') as file:
                file.seek(done)
                data = file.read()
        except OSError:
            return []
        end = data.rfind(b'\n') + 1
        self.done[name] = done + end
        rows = []
        for line in data[:end].splitlines():
            try:
                rows.append(json.loads(line))
            except ValueError:                             # 갑자기 꺼져 깨진 줄
                continue
        return rows

    def refresh(self, robot=True):
        """새로 적힌 기록을 읽는다. 목록만 만들 때는 큰 robot.jsonl을 읽지 않는다."""
        self.events += self._new_lines('events.jsonl')
        self.times = [event['t'] for event in self.events]
        fresh = {}
        for row in self._new_lines('robot.jsonl') if robot else ():
            if row.get('what') in self.values:
                fresh.setdefault(row['what'], []).append(row)
        for what, rows in fresh.items():
            fields = ('deg', 'deg_s') if what == 'joints' else ('value',)
            rows = [row for row in rows if all(len(row[field]) == 6 for field in fields)]
            times, old = self.values[what]
            new = {field: np.array([row[field] for row in rows], np.float32).reshape(-1, 6) for field in fields}
            self.values[what] = (np.r_[times, [row['t'] for row in rows]],
                                 {field: np.concatenate([old[field], new[field]]) if field in old else new[field]
                                  for field in fields})

        known = {path for _, path in self.photos}
        for path in self.folder.glob('photos/*/*.json') if robot else ():
            if path.with_suffix('') not in known:
                try:
                    saved = json.loads(path.read_text(encoding='utf-8'))['saved']
                except (OSError, ValueError, KeyError):    # 아직 쓰는 중이면 다음에 읽는다.
                    continue
                self.photos.append((datetime.strptime(saved, '%Y-%m-%d %H:%M:%S').timestamp() - self.begin, path.with_suffix('')))
        self.photos.sort()

    def taken(self, at):
        """at초까지 로봇이 옮긴 물건들의 (옮긴 때, 원래 자세, 크기)를 반환한다."""
        rows, plan = {}, None
        for number, event in enumerate(self.events[:bisect_right(self.times, at)]):
            if event['kind'] == 'plan':
                plan = number
            elif event['kind'] == 'step' and plan is not None:
                source = self.events[plan]
                size = self.layout.get('things', {}).get(source['thing'], {}).get('size')
                if size and event.get('path') and (not source.get('grasp') or event['name'] == '빼기'):
                    rows[plan] = event['t'], np.array(source['pick'], float), size
        return list(rows.values())

    @property
    def end(self):
        """마지막 기록까지 걸린 시간(초)을 반환한다."""
        last = [times[-1] for times, _ in self.values.values() if len(times)]
        return max([self.times[-1] if self.times else 0, *last])

    def summary(self):
        """목록에 보일 {번호, 시작, 다룬 물건, 끝난 모습}을 반환한다."""
        things = dict.fromkeys(event['thing'] for event in self.events if event['kind'] in ('plan', 'pose'))
        last = next((event for event in reversed(self.events) if event['kind'] in ('failed', 'stopped', 'moved')), None)
        result = '' if last is None else describe(last)[0]
        return {'id': self.id, 'begin': iso(self.begin), 'end': iso(self.begin + (self.times[-1] if self.times else 0)),
                'things': [THINGS.get(thing, thing) for thing in things], 'result': result}

    def route(self, number):
        """number번째 기록에서 따라가기로 한 손끝의 길을 반환한다. 길이 없는 단계면 None이다."""
        if number not in self.trails:
            path = self.events[number].get('path')
            self.trails[number] = trail(path) if path else None
        return self.trails[number]

    def series(self, name, begin=-np.inf, end=np.inf):
        """begin부터 end초까지의 (시각, 값)을 반환한다. 값은 축마다 한 열이다."""
        if name == 'gripper':
            rows = [event for event in self.events
                    if event['kind'] in ('gripper', 'hold') and begin <= event['t'] <= end and event.get('state')]
            return np.array([row['t'] for row in rows]), np.array([[width_of(row)] for row in rows]).reshape(-1, 1)
        if name == 'gap':
            return self._gaps(begin, end)
        kind = KINDS[name]
        times, fields = self.values[kind.what]
        first, last = np.searchsorted(times, begin), np.searchsorted(times, end, 'right')
        if first >= last:
            return np.zeros(0), np.zeros((0, len(kind.axes)))
        return times[first:last], fields[kind.field][first:last, kind.part]

    def _gaps(self, begin, end):
        """길을 따라가는 동안 손끝이 계획한 길에서 떨어진 거리를 구한다."""
        times, joints = self.series('angle', begin, end)
        marks = [(number, event['t']) for number, event in enumerate(self.events)
                 if event['kind'] in STARTS + STOPS]
        kept, gaps = [], []
        for (number, start), (_, stop) in zip(marks, [*marks[1:], (None, np.inf)]):
            first, last = np.searchsorted(times, start), np.searchsorted(times, stop)
            if first < last and self.route(number) is not None:
                kept.append(times[first:last])
                gaps.append(distance(hands(joints[first:last])[:, :3, 3], self.route(number)))
        if not kept:
            return np.zeros(0), np.zeros((0, 1))
        return np.concatenate(kept), np.concatenate(gaps)[:, None]

    def stage(self, at):
        """그때 하던 단계의 이름을 반환한다."""
        for event in reversed(self.events[:bisect_right(self.times, at)]):
            if event['kind'] in STARTS + STOPS:
                title, note, _ = describe(event)
                return note if event['kind'] == 'move' else title
        return ''

    def moment(self, at):
        """시작하고 at초 뒤의 모습을 화면에 그릴 dict로 반환한다."""
        count = bisect_right(self.times, at)
        past = self.events[:count]
        joints = self.series('angle', at - 3, at)[1]
        joints = joints[-1].tolist() if len(joints) else None
        plan = next((number for number in reversed(range(count)) if past[number]['kind'] == 'plan'), None)
        current = next((number for number in reversed(range(count)) if past[number]['kind'] in STARTS + STOPS), None)
        moving = current is not None and past[current]['kind'] in STARTS
        route = self.route(current) if moving else None
        gaps = self.series('gap', at - 1, at)[1]
        widths = self.series('gripper', end=at)[1]
        shown = past[-1] if past else {'kind': 'start', 'percent': '-'}
        if moving and shown['kind'] in ('gripper', 'hold'):
            shown = past[current]
        title, note, tone = describe(shown)
        return {'at': at, 'clock': iso(self.begin + at), 'title': title, 'note': note, 'tone': tone,
                'joints': joints, 'width': float(widths[-1, 0]) if len(widths) else None,
                'gap': float(gaps[-1, 0]) if len(gaps) else None,
                'route': [] if route is None else np.r_[route[::max(1, len(route) // 150)], route[-1:]].round(1).tolist(),
                'steps': self._steps(plan, past), 'item': self._item(plan, past, at),
                'boxes': [[*box['center'], *box['size']] for name, box in self.layout.get('boxes', {}).items()
                          if name != 'desk_book'],
                'log': [[iso(self.begin + event['t']), *describe(event)] for event in past[-40:]][::-1]}

    def _steps(self, plan, past):
        """지금 계획의 단계를 [이름, 상태]로 반환한다. 전체 순서가 적히지 않은 계획은 지나온 단계만 보인다."""
        if plan is None:
            return []
        done = [event['name'] for event in past[plan:] if event['kind'] == 'step']
        names = [name for name, *_ in past[plan].get('steps', [])]
        names = names if names[:len(done)] == done else done
        over = next((event['kind'] for event in past[plan:] if event['kind'] in STOPS + ('move',)), None)
        last = {None: 'ACTIVE', 'failed': 'STOPPED', 'stopped': 'STOPPED'}.get(over, 'DONE')
        rest = 'WAITING' if over is None else 'SKIPPED'
        return [[name, 'DONE' if number < len(done) - 1 else last if number == len(done) - 1 else rest]
                for number, name in enumerate(names)]

    def _item(self, plan, past, at):
        """지금 다루는 물건의 자세와 목표를 반환한다. 쥐고 있으면 손을 따라간다."""
        measured = next((event for event in reversed(past) if event['kind'] == 'pose'), None)
        if plan is None or measured is None:
            return None
        plan = past[plan]
        size = self.layout.get('things', {}).get(plan['thing'], {}).get('size')
        if size is None or measured['thing'] != plan['thing']:
            return None
        pose = np.array(measured['pose'] if measured['t'] > plan['t'] else plan['pick'], float)
        grasp, held = plan.get('grasp'), False
        if grasp is not None:
            steps = [(event['name'], event['t']) for event in past if event['kind'] == 'step' and event['t'] >= plan['t']]
            caught = next((when for name, when in steps if name == '쥐기'), None)
            left = next((when for name, when in steps if name == '놓기'), None)
            if caught is not None and measured['t'] <= plan['t']:
                joints = self.series('angle', caught, at if left is None else left)[1]
                if len(joints):
                    pose, held = hands(joints[-1:])[0] @ np.linalg.inv(np.array(grasp, float)), left is None
        return {'name': THINGS.get(plan['thing'], plan['thing']), 'size': size, 'pose': pose.round(4).tolist(),
                'goal': plan['place'], 'held': held,
                'grasp': (np.array(plan['pick'], float) @ np.array(grasp, float)).round(4).tolist() if grasp else None}


def iso(stamp):
    """초로 적힌 시각을 시간대가 있는 글자로 바꾼다."""
    return datetime.fromtimestamp(stamp).astimezone().isoformat(timespec='milliseconds')
