"""실기에서 로봇을 움직이는 부품들. 찍는 자세까지의 길을 만들고, 계획한 단계를 실행한다. **실제 로봇이 움직인다.**

물건마다 처음에 한 번 확인받고 끝까지 이어서 한다. step으로 켜면 단계마다, 닿기 직전에 한 번 더 확인받는다. 물건을 못 잡으면
온 길로 되돌아가고, 쥐고 있던 물건은 집었던 자리에 내려놓는다. 전체 순서는 session.py에 있다.
"""
import json

import cv2
import numpy as np

from assistant_hmi.arm import Unreachable

from .finger_test import set_width
from .guide import ask, say
from .gripper import closing_push
from .hand_eye import wrist
from .mission import HOME
from .reach import hand_of
from .record import read_gripper
from .route import Route
from .scene_match import pose_of
from .tour import camera_goal, nearest

AWAY = 40                                # 찍으러 다닐 때 주변과 두는 최소 거리(mm)


def in_order(goals, start=HOME):
    """start에서 떠나 모든 자세를 보고 돌아올 때 적게 도는 순서(번호)를 반환한다. 가까운 곳부터 고른 뒤, 구간을 뒤집어 줄인다."""
    points = np.degrees(np.vstack([start, *goals]))
    cost = np.abs(points[:, None] - points[None]).max(2)
    order, left = [0], set(range(1, len(points)))
    while left:
        order.append(min(left, key=lambda k: cost[order[-1], k]))
        left.remove(order[-1])
    order.append(0)
    better = True
    while better:
        better = False
        for i in range(1, len(order) - 2):
            for j in range(i + 1, len(order) - 1):
                if cost[order[i - 1], order[j]] + cost[order[i], order[j + 1]] < cost[order[i - 1], order[i]] + cost[order[j], order[j + 1]] - 1e-6:
                    order[i:j + 1] = order[i:j + 1][::-1]
                    better = True
    return [k - 1 for k in order[1:-1]]


def view_joints(aim, view, config):
    """aim을 view처럼 보는 관절 각도(라디안). aim이 None이면 view가 바로 관절 각도(도)다."""
    home = np.array(config['move']['home'], float)
    return np.radians(view if aim is None else nearest(camera_goal(aim, view, config['camera_guess'], home), home))


def view_routes(aims, config, scene, width=100, held=None, start=HOME, need=2, most=None, load=None, used=None):
    """[(aim, view)]를 차례로 보는 [(관절 각도 길)]을 만들고 마지막에 HOME으로 온다. most장이 모이면 그만 찾는다.

    가지 못하는 자세는 건너뛰고, need장도 볼 수 없으면 ValueError를 낸다. held는 쥔 물건의 점들이다.
    used에 목록을 주면 실제로 가는 자세의 번호를 담는다.
    """
    route, now, result = Route(scene, width, held, away=AWAY, load=load), start, []
    for number, (aim, view) in enumerate(aims):
        if most and len(result) == most:
            break
        try:
            joints = view_joints(aim, view, config)
            route.plan(joints, HOME)                             # 어디서 그만둬도 HOME으로 돌아올 수 있어야 한다.
            result.append(route.plan(now, joints))
        except (Unreachable, ValueError):
            continue
        now = joints
        if used is not None:
            used.append(number)
    if len(result) < need:
        raise ValueError(f'볼 수 있는 자세가 {len(result)}개뿐입니다')
    return [*result, route.plan(now, HOME)]


def read_shots(folder, config):
    """저장한 사진들을 scan.merge가 받는 모양으로 읽는다."""
    return [read_shot(path, config) for path in sorted(folder.glob('*.json'))]


def read_shot(path, config):
    """저장한 사진 한 장을 (사진, 깊이들, 렌즈, 손목 자세, 카메라 자세)로 읽는다. path는 json 파일이다."""
    guess, shot = config['camera_guess'], json.loads(path.read_text(encoding='utf-8'))
    camera, hand = pose_of(np.r_[np.radians(guess['turn']), guess['position']]), wrist(shot['joints_deg'])
    return (cv2.imread(str(path.with_suffix('.png'))), np.load(path.with_suffix('.npz'))['depth_mm'],
            np.array(shot['camera']['k']).reshape(3, 3), hand, hand @ camera)


def thin(path, close=1.0):
    """촘촘한 직선 길을, 관절로 곧장 이어도 손이 원래 길에서 close(mm) 안에 있는 적은 수의 자세로 줄인다."""
    path, kept, now = np.asarray(path, float), [0], 0
    spots = hand_of(path)[:, :3, 3]
    while now < len(path) - 1:
        for end in range(len(path) - 1, now, -1):
            line = spots[end] - spots[now]
            long = max(np.linalg.norm(line), 1e-9)
            walk = hand_of(np.linspace(path[now], path[end], 12))[:, :3, 3]
            points = np.concatenate([walk, spots[now:end + 1]]) - spots[now]
            if end == now + 1 or np.linalg.norm(np.cross(points, line / long), axis=1).max() <= close:
                break
        kept.append(end)
        now = end
    return path[kept]


def squeeze(width):
    """물건 폭에서 얼마나 더 좁게 닫으라고 할지(mm). 헛잡아 끝까지 닫혀도 손끝이 3.4mm 넘게 내려가지 않는 만큼만 좁힌다.

    그리퍼는 시킨 폭에 닿기 전에 막혀야 '잡음'이라고 한다. 실물은 재 둔 크기보다 4~6mm 좁게 읽혀(고무와 물건이 눌림) 여유가 필요하다.
    """
    return next((more for more in range(14, 6, -1) if closing_push(width, max(width - more, 0)) <= 3.4), 6)


OPENING = (10, 25, 40)      # 그리퍼를 여는 힘(N). 12월 30일 실기에서 40N으로 1분 쥔 책을 10N으로는 놓지 못했다.


class Worker:
    """계획한 단계를 실행하고, 잘못되면 온 길로 되돌아간다."""

    def __init__(self, arm, config, force, step=False, log=lambda *_, **__: None, ask=ask, grip=set_width, read=read_gripper):
        """force는 잡는 힘(N), step이면 단계마다 묻는다. log는 기록 함수, grip과 read는 그리퍼를 움직이고 읽는 함수다."""
        self.arm, self.config, self.force, self.step, self.log = arm, config, force, step, log
        self.ask, self.set, self.read = ask, grip, read
        self.trail, self.holding, self.opened = [HOME], None, None      # 지나온 자세, 쥔 순간의 번호, 벌렸던 폭

    def confirm(self, text):
        """step이 아니면 그대로 True다. 빈 Enter면 True, 다른 글자면 False를 반환한다."""
        return not self.step or not self.ask(f'\n{text}\n  Enter면 실행, 다른 글자면 되돌아가기: ').strip()

    def walk(self, path, slow):
        """길을 따라간다. 물건을 쥐고 있으면 도착한 뒤 아직 쥐고 있는지 본다."""
        speed = self.config['real']['slow_deg_s' if slow else 'speed_deg_s']
        for goal in path[1:]:
            self.arm.move(np.degrees(self.trail[-1]), np.degrees(goal), speed)
            self.trail.append(goal)
        if self.holding is not None:
            self.check_hold()

    def width(self, width, force):
        """그리퍼를 그 폭으로 움직이고 상태를 반환한다."""
        state = self.set({**self.config['gripper'], 'force': force}, width)
        self.log('gripper', asked=width, force=force, state=state)
        return state

    def release(self, width):
        """그리퍼를 width까지 연다. 안 열리면 힘을 올려 다시 하고, 그래도 안 열리면 예외를 낸다. 쥔 채 손을 빼면 물건이 끌려 나온다."""
        for force in OPENING:
            state = self.width(width, force)
            if state['width_mm'] >= width - 5:
                return state
            say(f'⚠ 그리퍼가 {force} N으로 열리지 않았습니다(폭 {state["width_mm"]} mm, 시킨 폭 {width:.0f} mm, 상태 {state.get("status")})')
        raise RuntimeError('그리퍼가 열리지 않아 팔을 멈췄습니다. 물건을 손으로 받치고, 손가락이 무엇에 막혔는지와 그리퍼의 안전 스위치를 확인하세요')

    def check_hold(self):
        """물건을 놓쳤으면 예외를 낸다."""
        state = self.read(self.config['gripper'])
        self.log('hold', state=state)
        if state is None:
            raise RuntimeError('그리퍼 상태를 읽지 못했습니다. 물건을 쥐고 있는지 눈으로 확인하세요')
        if not state['gripped']:
            self.holding = None
            raise RuntimeError(f'물건을 놓쳤습니다(폭 {state["width_mm"]} mm)')

    def close(self, width):
        """물건을 쥔다. 폭이 물건보다 넓거나 손가락끼리 닿았거나 아무것도 안 잡혔으면 다시 벌리고 False를 반환한다."""
        state = self.width(max(width - squeeze(width), 0), self.force)
        say(f'쥔 폭 {state["width_mm"]} mm (물건은 {width:.0f} mm), 잡음: {"예" if state["gripped"] else "아니요"}')
        if state['gripped'] and 1.5 < state['width_mm'] <= width + 5:
            self.holding = len(self.trail) - 1
            return True
        say('제대로 잡지 못했습니다. 다시 벌립니다')
        self.release(self.opened)
        return False

    def back(self):
        """온 길을 거꾸로 돌아가 떠난 자세로 간다. 쥔 물건은 집었던 자리에 내려놓는다. 끝까지 왔으면 True다."""
        if self.ask('\n온 길로 천천히 되돌아갑니다. 길을 보고 Enter (다른 글자면 여기서 그대로 끝내기): ').strip():
            return False
        speed = self.config['real']['slow_deg_s']
        while len(self.trail) > 1:
            if self.holding == len(self.trail) - 1:
                self.release(self.opened)
                self.holding = None
            self.arm.move(np.degrees(self.trail[-1]), np.degrees(self.trail[-2]), speed)
            self.trail.pop()
        say('떠난 자세로 돌아왔습니다')
        return True

    def run(self, steps):
        """단계를 차례로 한다. 끝까지 했으면 True, 사람이 멈췄거나 못 잡았으면 False다. 되돌아가는 것은 부른 쪽이 정한다."""
        near = self.config['real']['check']
        for number, step in enumerate(steps, 1):
            self.log('step', number=number, name=step.name, width=step.width, path=None if step.path is None else np.degrees(step.path))
            if step.path is None:
                what = f'그리퍼를 {step.width:.0f} mm로 {"닫아 쥡니다" if step.grip else "벌립니다"}'
                say(f'  {number}/{len(steps)} {step.name}: {what}')
                if not self.confirm(f'[{step.name}] {what}. 손가락 근처에서 손을 빼세요.'):
                    return False
                if step.grip:
                    if not self.close(step.width):
                        return False
                else:
                    self.release(step.width)
                    self.holding, self.opened = None, step.width
                continue
            tip = hand_of(step.path[-1:])[0][:3, 3]
            say(f'  {number}/{len(steps)} {step.name}: 손끝이 {tip.round().astype(int).tolist()} mm로')
            if not self.confirm(f'[{step.name}] 비상정지에 손을 두세요.'):
                return False
            path = step.path
            if self.step and (step.name in ('다가가기', '내려놓기', '책등에 다가가기', '윗변에 다가가기', '꽂기', '책등 앞까지') or step.name.endswith('에 내려가기')):    # 닿기 직전에 멈춰 눈으로 확인한다.
                left = np.linalg.norm(hand_of(path)[:, :3, 3] - tip, axis=1)
                stop = int(np.flatnonzero(left >= near)[-1]) if (left >= near).any() else 0
                self.walk(thin(path[:stop + 1]), True)
                if not self.confirm(f'{left[stop]:.0f} mm 남았습니다. 손끝이 물건이나 자리와 맞고, 바닥에 닿지 않겠는지 보세요.'):
                    return False
                path = path[stop:]
            self.walk(thin(path) if step.smooth else path, step.smooth)
        return True
