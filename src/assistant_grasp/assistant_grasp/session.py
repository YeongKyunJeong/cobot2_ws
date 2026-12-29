"""실기 시험을 처음부터 끝까지 한 번에 한다. **실제 로봇과 그리퍼가 움직인다.**

사용: ./real_test.sh [50|80|100] [book] [pen] [eraser] [board] [wipe] [step] [dry]
  50, 80, 100  전체 속도(%). 적지 않으면 50이다.
  book, pen, eraser, board  적은 것만 한다. board는 보드마카 지우개다. 하나도 적지 않으면 네 개를 모두 한다.
  wipe         판의 글씨를 힘 제어로 지운다. 아직 실물로 확인하지 않아 적었을 때만 한다.
  step         단계마다, 그리고 물건에 닿기 직전에 멈춰 Enter를 기다린다. 처음 해 볼 때 쓴다.
  dry          로봇과 카메라 없이 계획만 계산해 본다.

순서: 책상 전체 스캔 → 준비(책, 펜, 지우개를 학생 책상으로) → 보드마카 지우개(아크릴판에 놓았다가 다시 찾아 제자리로) → 다시 스캔 → 정리(지우개, 펜, 책을 제자리로).
물건 하나를 옮길 때마다 Enter를 누른다. 집기 직전에 그 물건만 다시 찍어 위치를 잰다. 모든 것을 records/<날짜>_session에 남긴다.
"""
import argparse
import shutil
import sys
import time
import traceback

import cv2
import numpy as np

from assistant_hmi.arm import Unreachable

from . import reach
from .choose import load_scene, place_family, pose_at, without
from .find import lying, neighbour, shelved_book, standing_pen, strangers
from .guide import Guide, Screen, ask, say
from .ink import find_ink, rows
from .logbook import Logbook
from .mission import CLOSE, HOME, Step, simple
from .real import Worker, in_order, read_shots, thin, view_joints, view_routes
from .reach import hand_of
from .record import ROOT, load_config, read_gripper
from .route import Route, box_points, slide
from .scan import merge
from .wipe import Wiper

KOREAN = {'math_book': '수매씽 책', 'pen': '네임펜', 'eraser': '지우개', 'board_eraser': '보드마카 지우개'}
# 물건마다 (평소 자리, 준비된 자리). 책은 자리를 많이 차지해 준비는 먼저, 정리는 나중에 한다.
SPOTS = {'math_book': ('shelf_book', 'desk_book'), 'pen': ('cup_pen', 'desk_pen'), 'eraser': ('eraser_tray', 'desk_eraser'),
         'board_eraser': ('board_eraser_home', 'board_start')}
ORDER = ('math_book', 'pen', 'eraser')
NAMES = {'book': 'math_book', 'pen': 'pen', 'eraser': 'eraser', 'board': 'board_eraser', 'wipe': 'wipe'}      # 실행할 때 적는 이름
ERRORS = (RuntimeError, ValueError, TimeoutError)


def box_of(pose, size):
    """놓인 물건을 감싸는 충돌 상자를 만든다."""
    return {'center': pose[:3, 3].round(1).tolist(), 'size': (np.abs(pose[:3, :3]) @ np.array(size, float) + 2).round(1).tolist()}


class Session:
    """스캔, 준비, 판 지우기, 정리를 차례로 하고 모두 기록한다."""

    def __init__(self, arm, recorder, finder, config, log, percent=50, step=False, ask=ask, only=(), **grip):
        """arm은 드라이버, recorder는 촬영, finder는 물건 찾기, log는 기록이다. grip은 그리퍼를 움직이고 읽는 함수다."""
        self.arm, self.recorder, self.finder, self.config, self.log = arm, recorder, finder, config, log
        self.percent, self.step, self.ask, self.grip = percent, step, ask, grip
        self.order, self.wiping = [name for name in ORDER if not only or name in only], 'wipe' in only
        self.trip = not only or 'board_eraser' in only
        for part, name in (('real', 'speed_deg_s'), ('real', 'slow_deg_s'), ('wipe', 'speed')):
            config[part][name] *= percent / 100
        config['move']['acc_deg_s2'] = config['real']['speed_deg_s'] * 1.5
        self.scene = load_scene()
        self.scene['hand']['floor'] = config['real']['floor']
        for stop in config['real']['scan'].values():
            if stop.get('on_desk'):
                stop['aim'][:2] = np.add(stop['aim'][:2], self.scene['desk_moved']).tolist()
        self.fixed, self.scan, self.homes, self.moved, self.side = dict(self.scene['boxes']), None, {}, {}, None

    # ── 촬영 ──────────────────────────────────────────────────────────────

    def shoot(self, title, aims, scene, **more):
        """자세들을 돌며 찍고 HOME으로 돌아와 [scan.merge가 받는 사진]을 반환한다. 쥔 채 찍을 때는 more에 그 조건을 준다."""
        after = more.pop('after', None)
        paths = view_routes(aims, self.config, scene, **more)
        folder = self.log.folder / 'photos' / f'{len(list((self.log.folder / "photos").glob("*"))):02d}_{title.replace(" ", "_")}'
        self.recorder.scene, self.recorder.folder = title, folder
        say(f'{title}: {len(paths) - 1}장을 찍습니다')
        now = more.get('start', HOME)
        for number, path in enumerate(paths, 1):
            if number == len(paths) and after is not None:
                path = after(now)                                    # HOME 대신 돌아갈 곳
            self.log.event('move', why=title, path=np.degrees(path))
            for goal in path[1:]:
                self.arm.move(np.degrees(now), np.degrees(goal), self.config['real']['speed_deg_s'])
                now = goal
            if number < len(paths):
                time.sleep(self.config['real'].get('calm', 1))       # 흔들림이 가라앉을 시간
                self.recorder.shoot(title, asked=self.arm.joints())
        return read_shots(folder, self.config)

    def survey(self, title):
        """책상 전체를 HOME에 들르지 않고 한 번에 돌며 찍어 물건, 장애물, 책장의 빈칸을 재고 화면에 보여 준다."""
        aims, goals, areas, used = [], [], {}, []
        for name, stop in self.config['real']['scan'].items():
            for aim, view in [(stop['aim'], view) for view in stop.get('views', [])] + [(None, view) for view in stop.get('joints', [])]:
                try:
                    goals.append(view_joints(aim, view, self.config))
                    aims.append((name, aim, view))
                except Unreachable:
                    say(f'⚠ {name}의 한 자세는 팔이 닿지 않아 건너뜁니다')
        aims = [aims[k] for k in in_order(goals)]
        shots = self.shoot(f'{title} 전체', [(aim, view) for _, aim, view in aims], without(self.scene), need=len(aims) / 2, used=used)
        for number, shot in zip(used, shots, strict=True):
            areas.setdefault(aims[number][0], []).append(shot)
        for name in self.config['real']['scan'].keys() - areas.keys():
            say(f'⚠ {name}은 찍지 못했습니다')
        say('사진을 합치는 중입니다')
        self.scan = merge(shots, self.finder)
        for one in self.scan.items:
            print(f'  · {KOREAN.get(one.name, one.name)}: {one.center.round().astype(int).tolist()} mm, 방향 {np.degrees(one.yaw):.0f}도, '
                  f'{one.views}장에서 보임, 차이 {one.spread:.1f} mm')
        extra = self.obstacles()
        print(f'  · 설정에 없던 높은 물건 {len(extra)}곳' + ''.join(
            f'\n      {np.round(spec["center"][:2]).astype(int).tolist()} 높이 {spec["size"][2]:.0f} mm' for spec in extra.values()))
        if '책장' in areas:
            self.look_shelf(areas['책장'])
        self.log.event('survey', title=title, items=[vars(one) for one in self.scan.items], skipped=self.scan.skipped, extra=extra,
                       shelf_side=self.side)

    def look_shelf(self, shots, book=None):
        """책장의 옆 책(버질)이 어디 서 있는지 재서 기억한다. 못 재면 설정값을 그대로 쓴다."""
        self.side = neighbour(shots, self.finder, self.fixed, book)
        if self.side is None:
            print('  · 책장의 옆 책을 재지 못해 설정값을 씁니다. 책 옆 틈을 눈으로 확인하세요')
        else:
            low, high, lean = self.side
            print(f'  · 책장의 옆 책: y {low:.0f}~{high:.0f} mm, 기울기 {lean:.0f}도')
        self.log.event('shelf', side=self.side)

    def obstacles(self):
        """마지막 스캔에서 설정에 없던 높은 것들. 우리가 옮기는 물건 둘레는 뺀다."""
        if self.scan is None:
            return {}
        near = [(one.center, max(one.size[:2].max() / 2, 40) + 40) for one in self.scan.items]
        return strangers(self.scan, {**self.scene, 'boxes': self.fixed}, near)

    # ── 물건 하나 옮기기 ───────────────────────────────────────────────────

    def measure(self, name, back):
        """집기 직전에 그 물건만 다시 찍어 자세를 잰다."""
        real, thing = self.config['real'], self.scene['things'][name]
        spot = SPOTS[name][back]
        expected = place_family(self.scene['places'][spot])[0]
        seen = [one for one in (self.scan.items if self.scan else []) if one.name == name]
        aim = expected[:3, 3]
        if seen and spot not in ('shelf_book', 'cup_pen'):
            aim = min((one.center for one in seen), key=lambda center: np.linalg.norm(center[:2] - aim[:2]))
        if spot == 'shelf_book':
            aims = [(real['scan']['책장']['aim'], view) for view in real['scan']['책장']['views']]
        else:
            aims = [(aim, view) for view in real['views']]
            stops = sorted((stop for stop in real['scan'].values() if 'aim' in stop), key=lambda stop: np.linalg.norm(np.subtract(stop['aim'][:2], aim[:2])))
            aims += [(stop['aim'], view) for stop in stops[:2] for view in stop['views']]      # 책상 끝은 가까운 스캔 자세로 본다.
        shots = self.shoot(f'{KOREAN[name]} 재기', aims, without(self.scene), most=real['shots'])
        if spot == 'shelf_book':
            pose = shelved_book(shots, self.finder, thing, real['spread'])
            self.look_shelf(shots, (pose, thing['size']))
        else:
            scan = merge(shots, self.finder)
            self.log.event('items', items=[vars(one) for one in scan.items], skipped=scan.skipped)
            pose = standing_pen(scan, expected, thing, np.array(self.fixed['cup']['center']), real['spread']) if spot == 'cup_pen' \
                else lying(scan, name, expected, thing, real['spread'])
        off = pose[:3, 3] - expected[:3, 3]
        say(f'{KOREAN[name]}: 위치 {pose[:3, 3].round(1).tolist()} mm, 설정한 자리에서 {np.linalg.norm(off[:2]):.0f} mm 떨어짐')
        self.log.event('pose', thing=name, pose=pose, expected=expected)
        return pose

    def plan(self, name, back, pick, scene=None, accept=None):
        """잰 자세에서 집어 제자리로 옮기는 계획을 만든다."""
        scene = scene or self.around(name, pick)
        source, target = SPOTS[name][::-1] if back else SPOTS[name]
        if name == 'math_book':
            from .book_task import prepare, tidy
            return tidy(scene, pick) if back else prepare(scene, pick)
        if back and name == 'pen':
            target = 'cup_drop'
        elif back and name in self.homes:                            # 준비할 때 집었던 바로 그 자리로 돌려놓는다.
            home = self.homes[name]
            turn = float(np.degrees(np.arctan2(home[1, 0], home[0, 0])))
            scene['places'][target] = {**scene['places'][target], 'at': home[:3, 3].tolist(), 'turn': [turn, 0, 0]}
        floor = self.config['real']['floor']
        for low in (floor, 3, 2):                                    # 얇은 펜은 바닥에 가까이 내려가야 쥘 수 있다.
            try:
                mission = simple(source, target, {**scene, 'hand': {**scene['hand'], 'floor': low}}, pick, accept)
            except ValueError as error:
                why = error
                continue
            if low < floor:
                say(f'⚠ 손끝이 바닥에서 {low} mm까지 내려갑니다. 바닥에 닿는지 잘 보세요')
            return mission
        raise ValueError(why)

    def around(self, name, pick):
        """name을 옮길 때 피해야 할 것들을 모은 배치를 만든다. 스캔에서 본 것, 지금 다른 물건들, 책장 옆 책이 들어간다."""
        boxes = {**self.fixed, **self.obstacles()}
        boxes.pop('desk_book', None)
        for one in self.scan.items if self.scan else []:
            if one.name != name and one.size.any() and one.name not in self.moved:
                label = 'desk_book' if one.name == 'math_book' else f'item_{one.name}'
                boxes[label] = box_of(pose_at(one.center, [np.degrees(one.yaw), 0, 0]), one.size)
        for other, (pose, long) in self.moved.items():
            if other != name:
                boxes['desk_book' if other == 'math_book' else f'item_{other}'] = box_of(pose, long)
        if self.side is not None:
            low, high, _ = self.side
            center, long = boxes['virgil']['center'], boxes['virgil']['size']
            boxes['virgil'] = {**boxes['virgil'], 'center': [center[0], (low + high) / 2, center[2]], 'size': [long[0], high - low, long[2]]}
        return {**self.scene, 'boxes': boxes, 'places': dict(self.scene['places'])}

    def carry(self, name, back):
        """물건 하나를 재고, 계획하고, 옮긴다. 옮겼으면 True다. 잘못되면 다시 할지 묻는다."""
        while True:
            try:
                pick = self.measure(name, back)
                say('잡는 방법과 길을 계산합니다. 책은 1분쯤 걸립니다')
                mission = self.plan(name, back, pick)
                self.show(mission)
                if self.ask(f'\n▶ {KOREAN[name]}을(를) {"제자리로 정리" if back else "아크릴판 위에 놓기" if name == "board_eraser" else "학생 책상으로 준비"}합니다. 비상정지에 손을 두고 Enter '
                            '(s는 건너뛰기, q는 끝내기): ').strip() == '':
                    worker = self.worker(self.scene['things'][name]['force'])
                    if worker.run(mission.steps):
                        self.moved = {**self.moved, name: (mission.place, self.scene['things'][name]['size'])}
                        if not back:
                            self.homes[name] = pick
                        self.log.event('moved', thing=name, back=back)
                        return True
                    if not worker.back():
                        raise KeyboardInterrupt
                else:
                    self.log.event('skipped', thing=name)
                    return False
            except ValueError as error:                              # 못 재거나 계획이 없을 때. 로봇은 HOME에 있다.
                say(f'⚠ {KOREAN[name]}: {error}')
                self.log.event('failed', thing=name, why=str(error))
            if self.ask('Enter는 다시 하기 (물건을 바로 놓고 누르세요), s는 건너뛰기: ').strip():
                return False

    def worker(self, force):
        """단계를 실행할 것을 만든다."""
        return Worker(self.arm, self.config, force, self.step, self.note, self.ask, **self.grip)

    def note(self, kind, **values):
        """단계를 기록하고, 로봇 기록에도 지금 단계를 표시한다."""
        if kind == 'step':
            self.log.stage = values['name']
        self.log.event(kind, **values)

    def show(self, mission):
        """잡는 방법을 짧게 보여 주고 자세한 것은 기록에 남긴다."""
        choice = mission.choice
        say(f'잡는 방법 점수 {choice.score:.2f}, 쥐는 폭 {choice.width:.0f} mm, 단계 {len(mission.steps)}개')
        self.log.event('plan', thing=mission.thing, score=choice.score, detail=choice.detail, grasp=choice.grasp, width=choice.width,
                       pick=mission.pick, place=mission.place, notes=mission.notes,
                       steps=[(one.name, one.width, None if one.path is None else len(one.path)) for one in mission.steps])

    # ── 판 지우기 ─────────────────────────────────────────────────────────

    def look_board(self, title, **more):
        """판을 찍어 (글씨, 보인 곳)을 찾고 화면과 사진으로 남긴다. more는 지우개를 쥔 채 찍을 때의 조건이다."""
        cover = more.pop('cover', None)
        shots = self.shoot(title, [(self.config['real']['scan']['아크릴판']['aim'], view) for view in self.config['wipe']['views']],
                           more.pop('scene', None) or without(self.scene), most=3, **more)
        board = self.fixed['board']
        ink, seen = find_ink(shots, board, cover and (lambda number, image: cover(shots[number], image)))
        picture = np.full((*ink.shape, 3), 235, np.uint8)
        picture[~seen], picture[ink] = (170, 170, 170), (0, 0, 220)
        cv2.imwrite(str(self.recorder.folder / 'ink.png'), picture)
        say(f'글씨 {int(ink.sum())} mm², 판의 {seen.mean() * 100:.0f}%를 봤습니다 (그림: {self.recorder.folder / "ink.png"})')
        self.log.event('ink', area=int(ink.sum()), seen=float(seen.mean()))
        return ink, seen

    def wipe(self):
        """판의 글씨를 찾아 지우고, 다시 찍어 깨끗해질 때까지 되풀이한 뒤 지우개를 제자리에 놓는다."""
        name, thing, board = 'board_eraser', self.scene['things']['board_eraser'], self.fixed['board']
        ink, _ = self.look_board('판 보기')
        lines = rows(ink, board, thing['size'])
        if not lines:
            say('지울 글씨가 없습니다')
            return
        pick = self.measure(name, 0)
        top = board['center'][2] + board['size'][2] / 2
        scene = self.around(name, pick)
        scene['places']['board_start'] = {**scene['places']['board_start'], 'at': [lines[0][0], lines[0][1], top + thing['size'][2] / 2],
                                          'turn': [0, 0, 0], 'release': self.config['wipe']['above']}
        for highest in (999, 190, 150, 110):                          # 판 안쪽 끝은 마카 거치대 때문에 손이 못 갈 수 있다.
            cut = [(x, low, min(high, highest)) for x, low, high in lines if low < highest]
            try:
                mission = self.plan(name, 0, pick, scene, lambda option: self.reachable(option, cut, scene))
                break
            except ValueError as error:
                why = error
        else:
            raise ValueError(f'글씨가 있는 곳까지 지우개가 닿지 않습니다: {why}')
        if cut != lines:
            say(f'⚠ 거치대에 가까운 곳은 손이 닿지 않아 y={highest} mm까지만 지웁니다')
            self.log.event('shortened', highest=highest)
        lines = cut
        self.show(mission)
        steps = mission.steps
        put = [step.name for step in steps].index('놓기')
        if self.ask(f'\n▶ 보드마카 지우개를 집어 {len(lines)}줄을 {self.config["wipe"]["force"]} N으로 {self.config["wipe"]["trips"]}번씩 왕복해 지웁니다. '
                    '비상정지에 손을 두고 Enter (s는 건너뛰기): ').strip():
            return
        worker = self.worker(self.config['wipe']['grip'])
        if not worker.run(steps[:put]):
            if not worker.back():
                raise KeyboardInterrupt
            return
        try:
            self.rub_all(lines, worker, mission, scene)
        except ValueError as error:                                  # 지우개를 쥔 채로 다음 물건으로 넘어가면 안 된다.
            raise RuntimeError(f'지우개를 쥔 채 멈췄습니다: {error}') from error

    def reachable(self, option, lines, scene):
        """모든 줄의 시작과 끝까지 손 방향을 지키며 갈 수 있는지 본다. 안 되면 ValueError를 낸다."""
        route = Route(without(scene), option.width, None, ['board'], CLOSE)
        center, up = self.held_at(option), self.config['wipe']['lift']
        for x, low, high in lines:
            path = option.place
            for move in ((0, 0, up), (x - center[0], low - center[1], 0), (0, 0, -up), (0, high - low, 0)):
                part = slide(path, move)
                if not route.free(part).all():
                    raise ValueError(f'{route.nearest(part)}에 닿습니다')
                path = part[-1]

    @staticmethod
    def held_at(option):
        """손이 option.place에 있을 때 쥔 물건의 가운데 위치."""
        return (hand_of(option.place)[0] @ np.linalg.inv(option.grasp))[:3, 3]

    def rub_all(self, lines, worker, mission, scene):
        """쥔 지우개로 문지르고 다시 찍기를 되풀이한 뒤, 집을 때 온 길로 제자리에 놓는다."""
        thing, board, steps, option = self.scene['things']['board_eraser'], self.fixed['board'], mission.steps, mission.choice
        held = box_points(option.grasp, thing['size'])
        above = slide(option.place, (0, 0, 60))
        for turn in range(self.config['wipe']['tries']):
            self.rub(lines, option, worker)
            worker.walk(np.array([option.place, *above[1:]]), True)
            ink, _ = self.look_board(f'판 확인 {turn + 1}', scene=without(scene), start=above[-1], width=option.width,
                                     held=held, load=option.load, need=1, cover=self.cover(held),
                                     after=lambda now: Route(without(scene), option.width, held, load=option.load).plan(now, above[-1]))
            lines = rows(ink, board, thing['size'])
            if not lines:
                say('깨끗해졌습니다')
                break
            say(f'{len(lines)}줄이 남았습니다')
            if turn + 1 < self.config['wipe']['tries']:
                try:
                    self.reachable(option, lines, scene)
                except ValueError as error:
                    say(f'⚠ 남은 곳은 손이 닿지 않습니다: {error}')
                    break
                worker.walk(above[::-1], True)
        # 집을 때 온 길을 거꾸로 따라가 제자리에 놓는다.
        path = {step.name: step.path for step in steps if step.path is not None}
        come = Route(without(scene), option.width, held, load=option.load).plan(above[-1], path['빼기'][-1])
        worker.trail = [above[-1]]
        back = [Step('제자리로', come), Step('내려놓기', path['빼기'][::-1], True), Step('놓기', width=option.opened[0]),
                Step('물러나기', path['다가가기'][::-1], True), Step('돌아가기', path['물건 앞으로'][::-1])]
        if not worker.run(back):
            raise RuntimeError('지우개를 제자리에 놓다가 멈췄습니다')

    def rub(self, lines, option, worker):
        """줄마다 힘 제어로 문지른다. 시작과 끝에 손은 option.place(첫 계획의 시작 자세)에 있다."""
        wiper, wipe = Wiper(self.arm, self.config['wipe'], self.note), self.config['wipe']
        start = hand_of(option.place)[0]
        first = self.held_at(option)
        for number, (x, low, high) in enumerate(lines, 1):
            say(f'  {number}/{len(lines)}줄: x={x:.0f}, y {low:.0f}~{high:.0f} mm')
            goal = start[:3, 3] + [x - first[0], low - first[1], 0]
            now = wiper.tip()
            wiper.line((0, 0, goal[2] + wipe['lift'] - now[2]), wipe['speed'])          # 들어서 옮기고 내린다.
            now = wiper.tip()
            wiper.line((goal[0] - now[0], goal[1] - now[1], 0), wipe['speed'])
            wiper.line((0, 0, goal[2] - wiper.tip()[2]), wipe['speed'] / 2)
            for reading in wiper.rub(max(high - low, 30), wipe['speed']):
                self.log.event('press_summary', down_mm=reading[0], force_z=reading[1])
            worker.check_hold()
        now = wiper.tip()
        wiper.line(tuple(start[:3, 3] + [0, 0, wipe['lift']] - now), wipe['speed'])
        wiper.line((0, 0, start[2, 3] - wiper.tip()[2]), wipe['speed'] / 2)
        self.arm.move(self.arm.joints(), np.degrees(option.place), self.config['real']['slow_deg_s'])     # 직선 이동의 작은 차이를 없앤다.
        worker.trail = [option.place]

    def cover(self, held):
        """사진에서 손가락과 쥔 지우개가 가린 곳을 칠하는 함수를 만든다."""
        fingers = np.array([[x, y, z] for x in (-75, 75) for y in (-25, 25) for z in (-130, 5)], float)

        def hidden(shot, image):
            """손 기준 점들을 사진에 옮겨 그 둘레를 채운다."""
            _, _, lens, hand, camera = shot
            tip = self.tip_of(hand)
            spots = np.r_[held, fingers] @ tip[:3, :3].T + tip[:3, 3]
            local = (spots - camera[:3, 3]) @ camera[:3, :3]
            local = local[local[:, 2] > 20] @ lens.T
            mask = np.zeros(image.shape[:2], np.uint8)
            if len(local):
                hull = cv2.convexHull((local[:, :2] / local[:, 2:]).astype(np.float32))
                cv2.fillConvexPoly(mask, hull.round().astype(np.int32), 1)
            return cv2.dilate(mask, np.ones((25, 25), np.uint8)) > 0
        return hidden

    @staticmethod
    def tip_of(hand):
        """손목 끝(link_6) 자세에서 손끝 자세를 구한다. 둘 사이는 늘 같다."""
        from .hand_eye import wrist
        return hand @ np.linalg.inv(wrist(np.degrees(HOME))) @ hand_of(HOME)[0]

    # ── 전체 순서 ─────────────────────────────────────────────────────────

    def run(self):
        """스캔 → 준비 → 판 지우기 → 스캔 → 정리."""
        self.title('1. 책상 전체 스캔', '물건을 평소 자리에 두고, 판에 보드마카로 글씨를 써 두세요. 로봇이 여러 자세로 돌며 찍습니다.')
        self.survey('처음')
        ready = tidied = ()
        names = [KOREAN[name] for name in self.order]
        if self.order:
            self.title('2. 준비', f'{" → ".join(names)} 순서로 학생 책상에 놓습니다. 위에 나온 물건 위치가 실제와 맞는지 먼저 보세요.')
            ready = [name for name in self.order if self.carry(name, 0)]
        if self.trip:
            self.title('3. 보드마카 지우개', '카메라로 찾아 집어 아크릴판 위에 놓고 HOME으로 돌아온 뒤, 다시 카메라로 찾아 제자리에 놓습니다.')
            there = self.carry('board_eraser', 0)
            back = there and self.carry('board_eraser', 1)
            say(f'보드마카 지우개: 판에 놓기 {"됨" if there else "안 됨"}, 제자리 {"됨" if back else "안 됨"}')
            self.log.event('board_eraser', there=there, back=back)
            self.moved.pop('board_eraser', None)
        if self.wiping:
            self.title('3. 판 지우기', '판의 글씨를 찾아 보드마카 지우개로 지우고, 다시 찍어 확인합니다.')
            try:
                self.wipe()
            except ValueError as error:
                say(f'⚠ 판 지우기를 하지 못했습니다: {error}')
                self.log.event('failed', thing='wipe', why=str(error))
        if self.order:
            self.title('4. 정리', f'책상을 다시 스캔한 뒤 {" → ".join(names[::-1])} 순서로 제자리에 놓습니다. 공부한 것처럼 물건을 조금 움직여도 됩니다.')
            self.moved = {}
            self.survey('정리 전')
            tidied = [name for name in reversed(self.order) if self.carry(name, 1)]
        say(f'끝났습니다. 준비 {len(ready)}/{len(self.order)}, 정리 {len(tidied)}/{len(self.order)}')
        self.log.event('end', ready=ready, tidied=tidied)

    def title(self, name, todo):
        """새 단계를 안내하고 Enter를 기다린다."""
        print(f'\n━━━ {name} ━━━\n  {todo}')
        self.log.event('cycle', name=name)
        if self.ask('  준비되면 비상정지에 손을 두고 Enter (q는 끝내기): ').strip():
            raise KeyboardInterrupt


def preflight(guide, config, log):
    """움직이기 전에 로봇, TCP와 툴 무게, 그리퍼, 카메라를 점검해 보여 준다. 하나라도 안 되면 False다."""
    def robot():
        """로봇이 대기 상태이고 HOME에서 시작할 수 있는지 본다."""
        guide.arm.ready(guide.arm.joints())
        return f'관절 {guide.arm.joints().round(1).tolist()}'

    def gripper():
        """그리퍼를 읽고, 빈손인지 본다."""
        state = read_gripper(config['gripper'])
        if state is None:
            raise RuntimeError('그리퍼 상태를 읽지 못했습니다. 그리퍼 랜선과 전원을 확인하세요')
        if state['gripped']:
            raise RuntimeError('그리퍼가 무언가를 쥐고 있습니다. 비우고 다시 하세요')
        return f'폭 {state["width_mm"]} mm, 빈손'

    def camera():
        """한 장을 찍어 저장까지 되는지 본다."""
        guide.recorder.scene, guide.recorder.folder = '점검', log.folder / 'photos' / '00_점검'
        guide.recorder.shoot('점검', asked=guide.arm.joints())
        return '촬영과 저장이 됨'
    say('움직이기 전 점검')
    good = True
    for name, look in (('로봇, TCP, 툴 무게', robot), ('그리퍼', gripper), ('카메라', camera)):
        try:
            result, mark = look(), '✔'
        except ERRORS as error:
            result, mark, good = str(error), '✘', False
        print(f'  {mark} {name}: {result}')
        log.event('check', name=name, good=mark == '✔', result=result)
    return good


def dry():
    """설정에 적힌 자리로 모든 동작의 계획만 만들어 본다."""
    from .replay import plan
    for back in (0, 1):
        for name in (*ORDER, 'board_eraser') if not back else ('board_eraser', *ORDER[::-1]):
            begin = time.time()
            try:
                mission = plan('book' if name == 'math_book' else name, back)
                say(f'{"정리" if back else "준비"} {KOREAN[name]}: 점수 {mission.choice.score:.2f}, 단계 {len(mission.steps)}개, '
                    f'이동 자세 {sum(len(thin(step.path)) for step in mission.steps if step.path is not None)}개 ({time.time() - begin:.0f}초)')
            except ValueError as error:
                say(f'{"정리" if back else "준비"} {KOREAN[name]}: ⚠ {error}')


def main():
    """설정을 읽고 로봇과 카메라를 켠 뒤 전체 순서를 시작한다."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('options', nargs='*', help='속도 50, 80, 100과 book, pen, eraser, board, wipe, step, dry')
    options = parser.parse_args().options
    if unknown := [one for one in options if one not in ('50', '80', '100', 'step', 'dry', *NAMES)]:
        sys.exit(f'모르는 값: {unknown}\n{__doc__}')
    percent = next((int(one) for one in options if one.isdigit()), 50)
    config = load_config()
    reach.TIP += config['real']['tip_longer']
    if 'dry' in options:
        dry()
        return
    import rclpy
    from rclpy.signals import SignalHandlerOptions
    folder = ROOT / 'records' / f'{time.strftime("%m%d_%H%M%S")}_session'
    log = Logbook(folder)
    sys.stdout = Screen(folder / 'screen.log')
    for name in ('capture.yaml', 'scene.yaml'):
        shutil.copy(ROOT / 'config' / name, folder / name)           # 그때의 설정도 함께 남긴다.
    log.event('start', percent=percent, step='step' in options, arguments=sys.argv[1:])
    rclpy.init(signal_handler_options=SignalHandlerOptions.NO)       # Ctrl+C 뒤에도 정지를 요청할 수 있게 한다.
    node = rclpy.create_node('grasp_session')
    guide = Guide(node, config, folder / 'programs')
    print(f'\n실기 시험 (속도 {percent}%{", 단계마다 확인" if "step" in options else ""})\n'
          '  순서: 전체 스캔 → 준비 → 보드마카 지우개 → 정리(적은 것만). 물건 하나마다 Enter를 누릅니다.\n'
          '  멈추기: Ctrl+C(정지 요청), 위험하면 비상정지 버튼.\n'
          f'  기록: {folder}\n')
    try:
        if guide.finder is None:
            raise RuntimeError('물건을 찾는 모델 파일이 없습니다')
        if guide.connect() and guide.usable():
            log.watch(config)
            guide.show_camera()
            if not guide.move(guide.go_auto) or not preflight(guide, config, log):
                say('위의 ✘를 고친 뒤 다시 실행하세요. 로봇은 움직이지 않았습니다')
            elif guide.home():
                Session(guide.arm, guide.recorder, guide.finder.find, config, log, percent, 'step' in options,
                        only=[NAMES[one] for one in options if one in NAMES]).run()
    except ERRORS as error:
        say(f'멈췄습니다: {error}')
        say('로봇은 지금 자세에 있습니다. 물건을 쥐고 있으면 손으로 받친 뒤 펜던트로 정리하세요')
        log.event('stopped', why=str(error), trace=traceback.format_exc())
    except (KeyboardInterrupt, EOFError):
        print()
        say('그만뒀습니다. 로봇은 지금 자세에 있습니다. 물건을 쥐고 있으면 손으로 받친 뒤 펜던트로 정리하세요')
        log.event('stopped', why='사람이 멈춤')
    finally:
        guide.close()
        log.close()
        node.destroy_node()
        rclpy.shutdown()
        say(f'기록을 남겼습니다: {folder}')


if __name__ == '__main__':
    main()
