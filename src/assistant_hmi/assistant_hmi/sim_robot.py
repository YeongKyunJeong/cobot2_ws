"""작업의 각 단계를 가짜 로봇의 팔·그리퍼·물건 움직임으로 만든다.

입력은 mock_manager.py가 보내는 단계, 출력은 Gazebo에 그릴 자세와 판서다. 충돌, 힘, 미끄러짐은
계산하지 않으므로 집는 데 성공하는지는 알 수 없다. ROS와 실제 로봇에는 접근하지 않는다.
"""
import asyncio
import logging
import sys
import time
from contextlib import suppress
from pathlib import Path

import numpy as np

from .arm import Unreachable, frames, pose, rotation_between, solve, solve_far, turn
from .mock_robot import PERIOD, MockRobot

OPEN = 0.096                                   # 그리퍼를 열었을 때 손가락 사이(m)
REACH = 0.03                                   # TCP보다 손끝 쪽으로 이만큼 아래에서 물건을 잡는다.
TILT = np.radians(45)                          # 책과 펜을 책상에 놓을 때 기울이는 각도
CAMERA = 0.09                                  # 손목 중심에서 카메라까지의 거리
VIEW_HEIGHT = 0.30
BOARD_TOP = 0.006
DOWN = np.diag([-1.0, 1.0, -1.0])              # 홈과 같이 손끝이 아래를 보는 방향
# 물건의 (폭, 길이, 두께). 물건의 y축이 길이 방향이며 책은 윗변, 펜과 마카는 뒤끝이 +y다.
SIZES = {'math_book': (0.19, 0.26, 0.02), 'pen': (0.009, 0.145, 0.009),
         'eraser': (0.045, 0.022, 0.012), 'board_marker': (0.018, 0.14, 0.018)}
FROM_TOP = {'math_book': 0.025, 'pen': 0.02, 'board_marker': 0.06}   # 뒤끝에서 잡는 곳까지
WIDTHS = {'math_book': 0.02, 'pen': 0.009, 'eraser': 0.022, 'board_marker': 0.018}
LIFT = {'math_book': 0.12, 'pen': 0.10, 'eraser': 0.08, 'board_marker': 0.08}
STAND, BLOCK = 0.01, 0.03                      # 세워 둔 물건의 바닥 높이, 지우개 받침 높이


def above(goal, height):
    """goal에서 수직으로 height만큼 위의 자세를 반환한다."""
    return pose((0, 0, height)) @ goal


def lying(item, x, y, tilt=0.0):
    """책상에 누운 물건의 자세를 반환한다. tilt면 학생 쪽 끝을 책상에 댄 채 그만큼 세운다."""
    _, length, thick = SIZES[item]
    turned = turn((1, 0, 0), tilt)
    edge = np.array([x, y - length / 2, 0])
    return pose(edge + turned @ (0, length / 2, thick / 2), turned)


def stored(item, x, y):
    """보관 위치에 있는 물건의 자세를 반환한다."""
    _, length, thick = SIZES[item]
    if item == 'eraser':
        return pose((x, y, BLOCK + thick / 2))
    standing = turn((1, 0, 0), np.pi / 2)      # 길이 방향이 위를 보게 세운다.
    if item == 'math_book':                    # 책등이 학생 쪽을 보게 꽂는다.
        standing = turn((0, 0, 1), np.pi / 2) @ standing
    return pose((x, y, STAND + length / 2), standing)


def grasp(item):
    """물건에서 본 TCP의 자세를 반환한다."""
    if item == 'eraser':
        return pose((0, 0, 0.014 + REACH), DOWN)
    toward = np.array([[-1, 0, 0], [0, 0, -1], [0, -1, 0]], float)
    return pose((0, SIZES[item][1] / 2 - FROM_TOP[item] + REACH, 0), toward)


def board_strokes(lines):
    """로봇 담당의 판서 경로 코드로 식을 획(보드 위 mm 좌표)으로 바꾼다."""
    folder = str(Path(__file__).parents[2] / 'assistant_robot')
    if folder not in sys.path:
        sys.path.append(folder)
    from assistant_robot.pen_route import optimize
    return optimize(list(lines))


class SimRobot(MockRobot):
    """MockRobot의 수동 조작에 작업별 동작과 물건을 더한 가짜 로봇이다."""

    simulated = True

    def __init__(self, config, sim):
        """모든 물건을 보관 위치에 두고 시작한다."""
        super().__init__(config)
        self.sim = sim
        self.items = {item: self._spot(item, 'STORAGE') for item in sim['places']}
        self.held = None              # 잡은 물건과 그 물건의 TCP 기준 자세
        self.book_open = False
        self.width = OPEN
        self.ink = []                 # 판서한 선 (번호, 시작, 끝). 비우면 보드를 지운 것이다.
        self.ink_count = 0
        self.acting = self.writing = False
        self.fingers = None

    @property
    def moving(self):
        """작업이나 수동 조작으로 움직이는 중인지 반환한다."""
        return self.acting or super().moving

    def snapshot(self):
        """판서 중이면 상태를 WRITING으로 바꿔 반환한다."""
        state = super().snapshot()
        return {**state, 'state': 'WRITING'} if self.writing and not self.inhibited else state

    def drawing(self):
        """Gazebo에 그릴 {관절과 물건: 자세}와 판서 목록을 반환한다. 다른 스레드에서 부른다."""
        held, items = self.held, dict(self.items)
        links = frames(self.joints)
        if held:
            items[held[0]] = links[-1] @ held[1]
        opened = self.book_open and not (held and held[0] == 'math_book')
        hidden = pose((0, 0, -5))
        items['math_book_open'] = items['math_book'] if opened else hidden
        if opened:
            items['math_book'] = hidden
        return {'links': links, 'width': self.width, 'items': items}, self.ink

    def grip(self, opened):
        """수동으로 그리퍼를 열거나 닫는다. 잡고 있던 물건은 열면 책상으로 떨어진다."""
        super().grip(opened)
        self.fingers = asyncio.create_task(self._manual_grip(opened))

    async def _manual_grip(self, opened):
        """손가락을 움직이고, 열었으면 물건을 떨어뜨린다."""
        if self.held and not opened:
            return
        await self._fingers(OPEN if opened else 0)
        if self.held:
            (item, tool_item), self.held = self.held, None
            start = self.items[item] = frames(self.joints)[-1] @ tool_item
            end = lying(item, start[0, 3], start[1, 3])
            async for done in self._progress(0.3):
                self.items[item] = above(start, (end[2, 3] - start[2, 3]) * done ** 2)
            self.items[item] = end

    async def perform(self, action, seconds):
        """작업의 한 단계를 끝까지 움직인다. 취소되면 그 자리에 멈추고 잡은 물건을 놓지 않는다."""
        begin = time.monotonic()
        if action:
            self.acting = True
            try:
                await self._act(**action)
            finally:
                self.acting = self.writing = False
                self.on_change()
        await asyncio.sleep(max(0, seconds - time.monotonic() + begin))

    async def _act(self, name, item='', to='', lines=(), half=False):
        """단계의 이름에 맞는 동작을 한다. half면 도중에 멈춘 상황을 만든다."""
        tip = frames(self.joints)[-1]
        if name != 'OPEN' and tip[2, 3] < 0.12:                   # 책상 가까이에서 멈췄다면 옆으로 움직이기 전에 올린다.
            with suppress(Unreachable):
                await self._line(above(tip, 0.16 - tip[2, 3]))
        if self.held and name != 'OPEN':       # 지난 작업이 취소돼 들고 있던 물건을 먼저 돌려놓는다.
            await self._put(self.held[0], 'STORAGE')
        if name == 'OPEN':                     # 복구. grip이 시작한 손가락이 멈출 때까지 기다린다.
            if self.fingers:
                await self.fingers
        elif name == 'LOOK':
            await self._look(*((0.35, 0.33) if to == 'DESK' else (0.42, -0.17)))
        elif name == 'MOVE':
            await self._take(item, 'STORAGE' if to == 'DESK' else 'DESK')
            if not half:
                await self._put(item, to)
        elif name == 'VIEW':
            self._open_book()
            await self._look(*(value / 1000 for value in self.sim['places']['math_book']['desk']))
        elif name == 'SHOOT':
            await asyncio.sleep(self.sim['pause_seconds'])
        elif name == 'WRITE':
            await self._write(lines, half)
        elif name == 'CHECK_BOARD':
            await self._look(*(value / 1000 for value in self.sim['board']['center']), 0.2)
            await self._home()
        elif name == 'HOME':
            await self._home()
            if item == 'math_book' and to == 'DESK':
                self._open_book()

    def _open_book(self):
        """교재를 책상에 펼친 것으로 둔다. 펼치는 것은 학생이 한다."""
        self.items['math_book'], self.book_open = self._spot('math_book', 'DESK'), True

    def _spot(self, item, place):
        """배치 설정에서 물건이 놓일 자세를 반환한다."""
        x, y = (value / 1000 for value in self.sim['places'][item][place.lower()])
        return (stored if place == 'STORAGE' else lying)(item, x, y)

    def _release_spot(self, item, place):
        """물건을 잡거나 놓는 순간의 자세를 반환한다. 책상의 책과 펜은 비스듬히 세운다."""
        if place == 'STORAGE' or item == 'eraser':
            return self._spot(item, place)
        x, y = (value / 1000 for value in self.sim['places'][item]['desk'])
        return lying(item, x, y, TILT)

    async def _tip_over(self, item, start, end):
        """책상에 한쪽 끝을 댄 물건을 start에서 end 각도로 기울인다."""
        if start == end:
            return
        x, y = (value / 1000 for value in self.sim['places'][item]['desk'])
        async for done in self._progress(0.4):
            self.items[item] = lying(item, x, y, start + (end - start) * done)

    async def _take(self, item, place):
        """place에 있는 물건을 잡아 들어 올린다. 다른 곳에 있으면 사람이 되돌려 둔 것으로 본다."""
        self.items[item] = self._spot(item, place)
        goal = self._release_spot(item, place) @ grasp(item)
        tilted = place == 'DESK' and item != 'eraser'
        await self._fingers(OPEN)
        await self._swing(above(goal, LIFT[item]))
        if tilted:
            self.book_open = self.book_open and item != 'math_book'
            await self._tip_over(item, 0, TILT)
        await self._line(goal)
        await self._fingers(WIDTHS[item])
        self.held = item, np.linalg.inv(grasp(item))
        self.gripper_state, self.held_object_id = 'HOLDING', item
        self.on_change()
        await self._line(above(goal, LIFT[item]))

    async def _put(self, item, place):
        """들고 있는 물건을 place에 놓고 물러난다."""
        spot = self._release_spot(item, place)
        goal = spot @ grasp(item)
        await self._swing(above(goal, LIFT[item]))
        await self._line(goal)
        self.items[item], self.held = spot, None
        self.gripper_state, self.held_object_id = 'OPEN', ''
        await self._fingers(OPEN)
        self.on_change()
        if place == 'DESK' and item != 'eraser':
            await self._line(goal @ pose((0, 0, -0.05)))
            await self._tip_over(item, TILT, 0)
        else:
            await self._line(above(goal, LIFT[item]))

    async def _write(self, lines, half):
        """마카를 들어 식을 쓰고 제자리에 돌려놓는다."""
        try:
            strokes = board_strokes(lines)
        except (ImportError, ValueError) as error:
            logging.warning('판서 경로를 만들지 못해 쓰는 동작을 건너뜁니다: %s', error)
            return
        self.ink = []                          # 학생이 지난 판서를 지운 것으로 본다.
        await self._take('board_marker', 'STORAGE')
        center, scale = np.array(self.sim['board']['center']), self.sim['board']['scale']
        hand = SIZES['board_marker'][1] - FROM_TOP['board_marker'] + REACH   # 펜 끝에서 TCP까지

        def tip(point, lift=0.0):
            """보드 위 한 점에 펜 끝을 댄 TCP 자세를 반환한다."""
            x, y = (center + (np.array(point) - (150, 120)) * (scale, -scale)) / 1000
            return pose((x, y, BOARD_TOP + hand + lift), DOWN)

        self.writing = True
        speed = self.sim['writing_mm_per_second']
        await self._swing(tip(strokes[0][0], 0.05))
        for number, stroke in enumerate(strokes):
            if half and number > len(strokes) / 2:
                return
            await self._line(tip(stroke[0], 0.01))
            await self._line(tip(stroke[0]), speed)
            for start, end in zip(stroke, stroke[1:]):
                await self._line(tip(end), speed)
                self.ink_count += 1
                self.ink = [*self.ink, (self.ink_count, tip(start)[:2, 3], tip(end)[:2, 3])]
            await self._line(tip(stroke[-1], 0.01))
        await self._line(tip(strokes[-1][-1], 0.05))
        self.writing = False
        await self._put('board_marker', 'STORAGE')

    async def _look(self, x, y, height=VIEW_HEIGHT):
        """손목 카메라가 (x, y)를 내려다보게 하고 잠시 멈춘다."""
        await self._swing(pose((x + CAMERA, y, height), DOWN))
        await asyncio.sleep(self.sim['pause_seconds'])

    async def _home(self):
        """홈 자세로 물러난다."""
        await self._joints(self.home)

    async def _swing(self, goal):
        """관절을 함께 돌려 goal로 간다."""
        await self._joints(solve_far(goal, self.joints))

    async def _joints(self, goal):
        """가장 많이 도는 관절에 시간을 맞춰 goal까지 부드럽게 움직인다."""
        start = self.joints
        seconds = np.degrees(np.abs(goal - start).max()) / self.sim['joint_deg_per_second']
        async for done in self._progress(seconds):
            self._place(start + (goal - start) * done, guard=False)

    async def _line(self, goal, speed=None):
        """끝점을 goal까지 곧게 움직인다."""
        start = frames(self.joints)[-1]
        turned = rotation_between(start[:3, :3], goal[:3, :3])
        angle = np.linalg.norm(turned)
        seconds = max(np.linalg.norm(goal[:3, 3] - start[:3, 3]) * 1000
                      / (speed or self.sim['linear_mm_per_second']),
                      np.degrees(angle) / self.sim['joint_deg_per_second'])
        async for done in self._progress(seconds):
            rotation = turn(turned, angle * done) @ start[:3, :3] if angle > 1e-6 else start[:3, :3]
            place = start[:3, 3] + (goal[:3, 3] - start[:3, 3]) * done
            self._place(solve(pose(place, rotation), self.joints), guard=False)

    async def _fingers(self, width):
        """손가락 사이를 width까지 벌리거나 좁힌다."""
        start = self.width
        async for done in self._progress(abs(width - start) * 5):
            self.width = start + (width - start) * done

    async def _progress(self, seconds):
        """seconds 동안 0에서 1로 부드럽게 늘어나는 값을 차례로 낸다. 마지막 값은 늘 1이다."""
        begin, done = time.monotonic(), 0
        while done < 1:
            await asyncio.sleep(PERIOD)
            done = min(1, (time.monotonic() - begin) / seconds) if seconds else 1
            yield done * done * (3 - 2 * done)
