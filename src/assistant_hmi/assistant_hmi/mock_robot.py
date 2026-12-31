"""실제 로봇 없이 수동 조작과 정지 상태를 흉내 낸다.

입력은 축·속도와 정지·해제, 출력은 RobotState와 같은 이름의 상태와 관절·끝점 값이다.
관절과 끝점은 arm.py로 계산해 서로 맞는다. ROS나 드라이버에는 접근하지 않는다.
"""
import asyncio
import time

import numpy as np

from .arm import JOINTS, LIMITS, TCP, Unreachable, frames, pose, reading, solve, turn

PERIOD = 1 / 30   # 가짜 위치를 다시 계산하는 간격(초)
MANUAL, AUTONOMOUS = 0, 1   # 두산 set_robot_mode의 값. 0은 조그와 직접교시, 1은 자동 작업에 쓴다.
NOTICE = 0.1      # 관리자 화면에 위치를 알리는 간격(초)


class MockRobot:
    """두산 드라이버처럼 stop을 부를 때까지 계속 움직이는 가짜 로봇이다."""

    simulated = False   # Gazebo에 그릴 동작까지 만들면 True
    failed = False      # 수동 이동이 문제로 멈췄는지. 가짜 로봇은 고장 나지 않는다.
    can_pretend = True  # 손으로 미는 흉내를 낼 수 있는지. 실제 로봇을 연결하는 코드는 False다.

    def __init__(self, config):
        """홈 자세에서 시작한다. on_change는 위치나 파지 상태가 바뀔 때 부를 함수다."""
        self.home = np.radians(np.array(config['home_joints_deg'], float))
        self.floor = config['floor_z_mm'] / 1000
        self.joints = self.home
        self.safety_state, self.inhibited = 'NORMAL', False
        self.gripper_state, self.held_object_id = 'OPEN', ''
        self.on_change = lambda: None
        self.mover, self.limited, self.noticed = None, False, 0
        self.by_hand, self.mode = False, AUTONOMOUS

    @property
    def moving(self):
        """수동 조작으로 움직이는 중인지 반환한다."""
        return self.mover is not None and not self.mover.done()

    @property
    def guided(self):
        """사람이 손으로 움직이는 중인지 반환한다. 두산에서는 STATE_TEACHING(4)에 해당한다."""
        return self.by_hand and MockRobot.moving.fget(self)

    @property
    def position(self):
        """관절(도)과 끝점(mm, 도)을 JOINTS, TCP 순서로 반환한다."""
        return reading(self.joints)

    def snapshot(self):
        """자동 작업이 없을 때의 로봇 상태를 RobotState의 이름으로 반환한다."""
        ready = not self.inhibited and not self.moving
        return {'state': 'STOPPED' if self.inhibited else 'MOVING' if self.moving else 'READY',
                'driver_connected': True, 'gripper_connected': True,
                'safety_state': self.safety_state, 'gripper_state': self.gripper_state,
                'held_object_id': self.held_object_id, 'can_execute': ready,
                'motion_inhibited': self.inhibited}

    async def perform(self, action, seconds):
        """작업의 한 단계를 한다. 여기서는 seconds만큼 기다리고 홈 복귀만 위치에 반영한다."""
        await asyncio.sleep(seconds)
        if action and action['name'] == 'HOME':
            self.joints = self.home

    def set_mode(self, mode):
        """로봇 모드를 MANUAL이나 AUTONOMOUS로 바꾼다. 로봇은 움직이지 않는다."""
        self.mode = mode

    def jog(self, axis, velocity):
        """축 하나를 velocity(mm/초 또는 도/초, 부호는 방향)로 계속 움직인다."""
        self._start(self._jog(axis, velocity))

    def go_home(self, speed):
        """현재 자세에서 홈까지 speed를 넘지 않는 속도로 움직인다."""
        self._start(self._go_home(speed))

    def pretend_guide(self):
        """직접교시 화면을 확인할 수 있게 사람이 팔을 천천히 미는 것처럼 움직인다."""
        self._start(self._guide(), by_hand=True)

    def _start(self, motion, by_hand=False):
        """수동 이동을 시작한다. by_hand는 손으로 움직이는지, limited는 더 갈 수 없어 스스로 멈췄는지를 뜻한다."""
        self.limited, self.by_hand = False, by_hand
        self.mover = asyncio.create_task(self._until_limit(motion))

    async def _until_limit(self, motion):
        """이동하다가 책상이나 관절 한계에 닿으면 그 앞에서 멈춘다."""
        try:
            await motion
        except Unreachable:
            self.limited = True

    def stop(self, soft=False):
        """수동 이동을 바로 멈춘다. soft는 실제 로봇에서만 뜻이 있다."""
        if self.mover:
            self.mover.cancel()
            self.mover = None

    def lock(self, safety_state='NORMAL', unsure_grip=False):
        """로봇을 멈추고, 관리자가 해제할 때까지 새 동작을 막는다."""
        self.stop()
        self.inhibited, self.safety_state = True, safety_state
        if unsure_grip:
            self.gripper_state, self.held_object_id = 'UNKNOWN', ''

    def release(self):
        """정지를 해제한다. 멈춘 자리에 그대로 있고 이전 동작을 이어 가지 않는다."""
        self.inhibited, self.safety_state = False, 'NORMAL'

    def grip(self, opened):
        """그리퍼를 열거나 닫는다. 닫힘은 물건을 잡았다는 뜻이 아니다."""
        self.gripper_state, self.held_object_id = 'OPEN' if opened else 'CLOSED', ''

    def _place(self, joints, guard=True):
        """팔을 joints로 옮긴다. guard면 한계를 넘거나 책상 쪽으로 더 내려가는 이동을 막는다."""
        if guard:
            now, after = (frames(value)[-1][2, 3] for value in (self.joints, joints))
            if (np.abs(joints) > LIMITS).any() or after < min(self.floor, now - 1e-9):
                raise Unreachable('더 갈 수 없는 위치입니다')
        self.joints = joints
        if time.monotonic() - self.noticed >= NOTICE:
            self.noticed = time.monotonic()
            self.on_change()

    async def _jog(self, axis, velocity):
        """멈출 때까지 지난 시간만큼 축 하나를 움직인다. 회전은 끝점을 제자리에 두고 돈다."""
        start, begin = self.joints, time.monotonic()
        tip = frames(start)[-1]
        while True:
            await asyncio.sleep(PERIOD)
            moved = velocity * (time.monotonic() - begin)
            if axis in JOINTS:
                goal = start + np.radians(moved) * np.eye(6)[JOINTS.index(axis)]
            else:
                unit = np.eye(3)[TCP.index(axis) % 3]
                straight = axis in TCP[:3]
                goal = solve(pose(tip[:3, 3] + (unit * moved / 1000 if straight else 0),
                                  tip[:3, :3] if straight
                                  else turn(unit, np.radians(moved)) @ tip[:3, :3]), self.joints)
                if np.abs(goal - self.joints).max() > np.radians(10):
                    raise Unreachable('관절이 갑자기 크게 돌아야 하는 위치입니다')
            self._place(goal)

    async def _guide(self):
        """멈출 때까지 팔을 좌우와 위아래로 부드럽게 흔든다. 관절 속도는 10도/초를 넘지 않는다."""
        start, begin = self.joints, time.monotonic()
        while True:
            await asyncio.sleep(PERIOD)
            wave = np.sin(0.5 * (time.monotonic() - begin))
            self._place(start + np.radians([18, 6, -8, 0, 5, 0]) * wave)

    async def _go_home(self, speed):
        """끝점이 홈보다 낮으면 홈 높이까지만 수직으로 올린 뒤 홈으로 간다."""
        tip, height = frames(self.joints)[-1], frames(self.home)[-1][2, 3]
        if tip[2, 3] < height - 1e-4:
            begin, low = time.monotonic(), tip[2, 3]
            while tip[2, 3] < height:
                await asyncio.sleep(PERIOD)
                tip[2, 3] = min(height, low + speed['linear'] / 1000 * (time.monotonic() - begin))
                self._place(solve(tip, self.joints))
        start, begin = self.joints, time.monotonic()
        seconds = np.degrees(np.abs(self.home - start).max()) / speed['joint']
        done = 0
        while done < 1:
            await asyncio.sleep(PERIOD)
            done = min(1, (time.monotonic() - begin) / seconds) if seconds else 1
            self._place(start + (self.home - start) * done if done < 1 else self.home)
        self.on_change()
