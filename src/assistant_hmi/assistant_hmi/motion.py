"""관리자 앱의 로봇 동작 화면에 보낼 내용을 만든다.

실기가 돌고 있으면 그 기록을, 아니면 연결된 로봇(가짜 로봇이나 드라이버의 관절 토픽)의 자세를 지금 모습으로
보낸다. 지난 실행은 원하는 순간의 모습과 기간별 값으로 보낸다. 읽기만 하고 로봇에 명령하지 않는다.
화면은 매번 여기서 보낸 것만으로 새로 그리므로, 지난 그림이 남지 않는다.
"""
import json
import threading
import time
from collections import deque
from pathlib import Path

import numpy as np
import yaml

from .cloud import HOME, LIVE_FAR, LiveCloud, merge, pack, shoot
from .motion_log import KINDS, STARTS, Session, describe, iso
from . import path_study
from .plan_trace import PlanTrace
from .route_log import RouteLog

FOLDER = Path(__file__).parents[2] / 'assistant_grasp' / 'records'    # 모드 2의 실기 기록
GUESS = FOLDER.parent / 'config' / 'capture.yaml'                     # 손목에서 본 카메라의 위치가 적힌 곳
LIVE_SECONDS = 3.0        # 기록이 이 시간 안에 늘어났으면 지금 돌고 있는 것으로 본다.
WINDOW = 60.0             # 움직임 화면의 그래프에 보이는 시간(초)
KEPT = 10.0               # 이보다 오래된 토크는 지금 값으로 보이지 않는다. 움직이는 동안에는 보통 2초에 한 번 온다.
HELD = 600.0              # 기록이 없는 로봇의 관절 각도를 기억하는 시간(초)
CHART_POINTS = 400        # 그래프 하나에 그리는 구간 수. 넘으면 구간마다 가장 작은 값과 큰 값만 남긴다.
STUDIED = 40.0            # 길을 비교한 결과를 보일 시간(초). 두 이동을 다 보여 주고도 남는다.
ROWS = 500                # 표에 보이는 줄 수


def thin(times, values):
    """그래프에 그릴 점을 줄인다. 잠깐 튄 값도 사라지지 않게 구간의 가장 작은 값과 큰 값을 남긴다."""
    if len(times) <= CHART_POINTS * 2:
        return times, values
    cuts = np.linspace(0, len(times), CHART_POINTS + 1).astype(int)[:-1]
    ends = np.r_[cuts[1:], len(times)] - 1
    return (np.stack([times[cuts], times[ends]], 1).ravel(),
            np.stack([np.minimum.reduceat(values, cuts), np.maximum.reduceat(values, cuts)], 1).reshape(-1, values.shape[1]))


def chart(begin, times, values):
    """그래프에 그릴 시각(1970년부터의 초)과 값을 목록으로 바꾼다."""
    times, values = thin(times, values)
    return {'times': (begin + times).round(3).tolist(), 'values': np.round(values.astype(float), 3).tolist()}


def read_guess(path=GUESS):
    """손목에서 본 카메라의 위치를 읽는다. 파일이 없으면 None이다."""
    try:
        return yaml.safe_load(path.read_text(encoding='utf-8'))['camera_guess']
    except (OSError, KeyError, yaml.YAMLError):
        return None


def read_shot(when, path):
    """모드 2가 저장한 사진 한 장을 점들로 바꾼다. 파일이 온전하지 않으면 None이다."""
    import cv2
    guess = read_guess(path.parents[2] / 'capture.yaml') or read_guess()
    try:
        saved = json.loads(path.with_suffix('.json').read_text(encoding='utf-8'))
        with np.load(path.with_suffix('.npz')) as file:
            depths = file['depth_mm']
        image = cv2.imread(str(path.with_suffix('.png')))[..., ::-1]
        fx, _, cx, _, fy, cy, *_ = saved['camera']['k']
        return shoot(when, depths, image, (fx, fy, cx, cy), saved['joints_deg'], guess)
    except (OSError, ValueError, KeyError, TypeError):
        return None


def live_shot(shot, guess):
    """카메라의 지금 깊이 한 장을 Shot으로 바꾼다. 로봇 자세를 모르면 HOME에 있는 것으로 보고 그린다."""
    import cv2
    depth = shot['depth']
    image = cv2.imdecode(np.frombuffer(shot['image'], np.uint8), cv2.IMREAD_COLOR) if shot['image'] else None
    image = np.full((*depth.shape, 3), 150, np.uint8) if image is None or image.shape[:2] != depth.shape else image[..., ::-1]
    return shoot(0, depth[None], image, shot['lens'], shot['joints'] or HOME, guess, far=LIVE_FAR)


class Connected:
    """기록을 남기지 않는 로봇에서 앱이 켜져 있는 동안 받은 관절 각도. Session처럼 찾을 수 있게 한다."""

    id, begin, events = '', 0.0, ()

    def __init__(self, samples):
        """받아 둔 (시각, 관절 각도)를 옮긴다."""
        self.times = np.array([at for at, _ in samples])
        self.joints = np.array([joints for _, joints in samples], float).reshape(-1, 6)

    def series(self, name, begin, end):
        """관절 각도만 반환한다. 다른 값은 이 연결로 알 수 없다."""
        keep = (self.times >= begin) & (self.times <= end) & (name == 'angle')
        return self.times[keep], self.joints[keep] if name == 'angle' else np.zeros((0, len(KINDS[name].axes)))

    def stage(self, at):
        """단계는 알 수 없다."""
        return ''


class Motion:
    """기록 폴더와 연결된 로봇에서 화면에 보일 내용을 꺼낸다. 여러 흐름에서 불러도 된다."""

    def __init__(self, folder=FOLDER, trace=None, route_log=None):
        """기록 폴더를 정한다. 폴더가 없어도 지금 로봇의 자세는 보인다."""
        self.folder, self.sessions, self.lock = folder, {}, threading.Lock()
        self.samples = deque(maxlen=int(HELD * 10))        # 연결된 로봇의 (시각, 관절 각도)
        self.trace, self.route_log = trace or PlanTrace(), route_log or RouteLog()
        self.seen = LiveCloud()                            # 카메라가 지금까지 본 곳
        self.job, self.studies = None, []                  # 길을 비교한 동작 [이름, 때], 그 결과 [(번호, 때, 내용)]
        self.shots, self.shot_lock = {}, threading.Lock()  # 한 번 바꾼 사진은 다시 바꾸지 않는다.

    def _open(self, name):
        """기록 하나를 열어 새로 늘어난 줄까지 읽는다. 없는 번호면 None이다."""
        if name not in self.sessions and name in {folder.name for folder in self._folders()}:
            self.sessions[name] = Session(self.folder / name)
        if name in self.sessions:
            self.sessions[name].refresh()
        return self.sessions.get(name)

    def _folders(self):
        """로봇 값이 들어 있는 기록 폴더를 최신순으로 반환한다."""
        found = [path.parent for path in self.folder.glob('*_session/robot.jsonl')
                 if path.stat().st_size and (path.parent / 'events.jsonl').exists()]
        return sorted(found, key=lambda folder: (folder / 'events.jsonl').stat().st_mtime, reverse=True)

    def _running(self):
        """지금 돌고 있는 실기의 번호를 반환한다. 없으면 None이다."""
        return next((folder.name for folder in self._folders()[:3]
                     if time.time() - (folder / 'robot.jsonl').stat().st_mtime < LIVE_SECONDS), None)

    def is_running(self):
        """모드 2 실기가 돌고 있는지 반환한다."""
        return self._running() is not None

    def list(self):
        """지난 실행의 목록을 최신순으로 반환한다."""
        with self.lock:
            for folder in self._folders():
                if folder.name not in self.sessions:
                    self.sessions[folder.name] = Session(folder)
                self.sessions[folder.name].refresh(robot=False)
            rows = [session.summary() for session in self.sessions.values()]
        return sorted(rows, key=lambda row: row['begin'], reverse=True)

    def view(self, name, at, data, robot, watching=False):
        """한 순간의 모습과 그 앞 WINDOW초의 그래프를 반환한다. name이 비면 지금 모습이다.

        robot은 연결된 로봇의 {source, joints(도), width(mm), title}이며, 연결되지 않았으면 None이다.
        """
        with self.lock:
            live = not name
            name = name or self._running()
            session = self._open(name) if name else None
            calc = self._calculating(session) if live and watching else []     # 카메라 화면을 볼 때만 남기게 한다.
            if session is None:
                if not live:
                    return None
                seen = self._connected(robot, data)
                return {**seen, **(self._avoiding(robot) if watching and seen['joints'] else {'calc': calc})}
            at = session.end if live or at is None else min(max(at, 0), session.end)
            values, ages = {}, {}
            for kind in ('joint_torque', 'force', 'angle'):
                times, last = session.series(kind, at - KEPT, at)
                if len(times):
                    values[kind], ages[kind] = last[-1].astype(float).round(2).tolist(), round(float(at - times[-1]), 1)
            return {'source': 'RECORD', 'id': session.id, 'live': live, 'begin': iso(session.begin),
                    'length': session.end, **session.moment(at), 'values': values, 'calc': calc, **self._seen(session, at), 'ages': ages,
                    'chart': chart(session.begin, *session.series(data, at - WINDOW, at))}

    def _avoiding(self, robot):
        """모드 1이 피해 가는 물건, 지금 지나는 길, 하고 있는 계산을 반환한다."""
        joints, before = np.array(robot['joints']), [joints for at, joints in self.samples if .3 < time.time() - at < 2]
        if before and np.abs(joints - before[-1]).max() > .3:
            self.trace.keep_going(joints)
        doing = (self.route_log.now() if robot['source'] != 'MOCK' else None) or {}
        self._study(doing if doing or robot['source'] == 'MOCK' or not self.route_log.path.exists() else None, robot)
        looked = {key: value for key, value in doing.items() if key not in ('job', 'looked', 'spot')}
        return {**looked, 'route': self.trace.route(joints), 'calc': [number for number, _, _ in (*self.studies, *self.trace.items)]}

    def _study(self, doing, robot):
        """새 동작이 시작되면 갈 수 있는 길들을 따로 계산해 비교한다. 로봇이 막혀서 직접 길을 찾으면 그것을 대신 보인다.

        doing은 이 PC의 로봇 기록, robot의 task는 작업 관리자가 알려 온 [동작 이름, 작업 번호]다. 기록이 있으면 책상을 다 살핀 뒤에
        발견한 물건까지 넣어 계산한다. doing이 None이면 기록을 기다린다.
        """
        if any(item['kind'] == 'route' and item['trees'] for _, _, item in self.trace.items) or (
                self.studies and time.time() - self.studies[-1][1] > STUDIED):
            self.studies = []
        job = doing['job'] if doing and doing['looked'] else robot.get('task') if doing == {} else None
        if job is None or job == self.job or job[0] not in path_study.LEGS:
            return
        self.job, self.studies = job, []
        what = {'blocks': doing['blocks'], 'spot': doing['spot']} if doing else {}
        threading.Thread(target=self._compare, args=(job, what, doing == {} and robot['source'] != 'MOCK'), daemon=True).start()

    def _compare(self, job, what, blind):
        """비교 결과를 화면에 보낼 목록에 넣는다. 계산하는 동안 다른 동작이 시작됐으면 버린다. blind는 새로 놓인 물건을 모르고 계산했는지다."""
        legs = path_study.ask(job[0], **what)
        with self.lock:
            if job == self.job:
                self.studies = [(time.time_ns() + number, time.time(), {**leg, 'blind': blind}) for number, leg in enumerate(legs)]

    def _calculating(self, session):
        """지금 하는 계산의 번호들을 반환한다. 로봇이 움직이기 시작했으면 그 전의 계산은 보이지 않는다."""
        self.trace.poll()
        moved = [event['t'] for event in session.events if event['kind'] in STARTS and event.get('path')] if session else []
        if moved:
            self.trace.drop_before(session.begin + moved[-1])
        return [number for number, _, _ in self.trace.items]

    def calculation(self, number):
        """계산 하나의 내용을 반환한다. 이미 끝나 버렸으면 None이다."""
        with self.lock:
            return next((item for one, _, item in self.studies if one == number), None) or self.trace.get(number)

    @staticmethod
    def _seen(session, at):
        """그때까지 찍은 사진과 점들의 번호를 반환한다. 번호가 같으면 앱이 다시 받지 않는다."""
        photos = [when for when, _ in session.photos if when <= at + 1]     # 찍은 때는 초까지만 적혀 있다.
        if not photos:
            return {'photo': '', 'photo_at': '', 'cloud': ''}
        return {'photo': f'{session.id}/{len(photos)}', 'photo_at': iso(session.begin + photos[-1]),
                'cloud': f'{session.id}/{len(photos)}/{len(session.taken(at))}'}

    def photo(self, name, at):
        """그때까지 찍은 마지막 사진(PNG)을 반환한다. 없으면 None이다."""
        with self.lock:
            session = self._open(name)
            paths = [path for when, path in session.photos if when <= at + 1] if session else []
        return paths[-1].with_suffix('.png').read_bytes() if paths else None

    def cloud(self, name, at):
        """그때까지 찍은 사진들로 만든 점들을 앱에 보낼 바이트로 반환한다. 옮긴 물건은 원래 자리에서 뺀다."""
        with self.lock:
            session = self._open(name)
            if session is None:
                return None
            photos, taken = [one for one in session.photos if one[0] <= at + 1], session.taken(at)
        with self.shot_lock:
            for when, path in photos:
                if path not in self.shots:
                    self.shots[path] = read_shot(when, path)
            shots = [self.shots[path] for _, path in photos if self.shots[path]]
        return pack(*merge(shots, taken))

    def live_cloud(self, shot):
        """카메라의 지금 깊이를 더해, 지금까지 본 모든 곳의 점을 앱에 보낼 바이트로 반환한다. 카메라 위치를 모르면 None이다."""
        guess = read_guess()
        return guess and self.seen.add(shot['number'], shot['joints'], lambda: live_shot(shot, guess))

    def _connected(self, robot, data):
        """실기 기록이 없을 때 연결된 로봇의 자세만 보낸다. 토크와 단계는 이 연결로는 알 수 없다."""
        now = time.time()
        if robot is None:
            self.samples.clear()
            return {'source': 'NONE', 'live': True, 'joints': None, 'values': {}, 'photo': '', 'photo_at': '', 'cloud': '',
                    'chart': chart(0, np.zeros(0), np.zeros((0, 1)))}
        if robot['joints']:
            self.samples.append((now, robot['joints']))
        rows = [(at, joints) for at, joints in self.samples if now - at < WINDOW] if data == 'angle' else []
        return {'source': robot['source'], 'live': True, 'clock': iso(now), 'title': robot['title'], 'note': '', 'tone': '',
                'joints': robot['joints'], 'width': robot['width'], 'gap': None, 'route': [], 'steps': [],
                'item': None, 'boxes': [], 'log': [], 'photo': '', 'photo_at': '', 'cloud': robot.get('cloud', ''),
                'values': {'angle': robot['joints']} if robot['joints'] else {}, 'ages': {},
                'chart': chart(0, np.array([at for at, _ in rows]), np.array([joints for _, joints in rows]).reshape(-1, 6))}

    def search(self, data, first, last):
        """first부터 last까지(1970년부터의 초)의 값을 표, 그래프, 가장 큰 값으로 반환한다. 기록이 여럿이면 잇는다."""
        with self.lock:
            sessions = []
            for folder in reversed(self._folders()):
                session = self.sessions.get(folder.name) or Session(folder)
                self.sessions[folder.name] = session
                if session.begin <= last and folder.joinpath('events.jsonl').stat().st_mtime + LIVE_SECONDS >= first:
                    session.refresh()
                    sessions.append(session)
            sessions.append(Connected(self.samples))
            return (self._events if data == 'events' else self._numbers)(sessions, data, first, last)

    @staticmethod
    def _events(sessions, _, first, last):
        """기간 안의 판단과 단계를 최신순으로 반환한다."""
        rows = [{'at': iso(session.begin + event['t']), 'session': session.id, 't': event['t'],
                 'stage': describe(event)[0], 'note': describe(event)[1], 'tone': describe(event)[2]}
                for session in sessions for event in session.events if first <= session.begin + event['t'] <= last]
        return {'count': len(rows), 'rows': rows[::-1][:ROWS], 'peaks': [], 'chart': None}

    @staticmethod
    def _numbers(sessions, data, first, last):
        """기간 안의 값을 최신순 표와 그래프로 반환한다. 축마다 가장 컸던 값과 그때 하던 단계도 찾는다."""
        found = [(session, *session.series(data, first - session.begin, last - session.begin)) for session in sessions]
        found = [(session, times, values) for session, times, values in found if len(times)]
        if not found:
            return {'count': 0, 'rows': [], 'peaks': [], 'chart': None}
        rows, peaks = [], []
        for session, times, values in reversed(found):
            for at, value in zip(times[::-1][:ROWS - len(rows)], values[::-1]):
                rows.append({'at': iso(session.begin + at), 'session': session.id, 't': float(at),
                             'stage': session.stage(at), 'values': value.astype(float).round(2).tolist()})
        for axis, name in enumerate(KINDS[data].axes):
            session, times, values = max(found, key=lambda one: np.abs(one[2][:, axis]).max())
            spot = int(np.abs(values[:, axis]).argmax())
            peaks.append({'name': name, 'value': round(float(values[spot, axis]), 2), 'at': iso(session.begin + times[spot]),
                          'session': session.id, 't': float(times[spot]), 'stage': session.stage(times[spot])})
        times = np.concatenate([session.begin + times for session, times, _ in found])
        return {'count': len(times), 'rows': rows, 'peaks': peaks,
                'chart': chart(0, times, np.concatenate([values for *_, values in found]))}
