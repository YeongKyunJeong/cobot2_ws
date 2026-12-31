"""관리자의 수동 조작을 허용할지 판단하고, 누르고 있는 동안만 로봇을 움직인다.

입력은 관리자 앱의 요청, 출력은 로봇에 대한 이동·정지다. 두산 드라이버의 조그는 정지를 보낼 때까지
계속 움직이므로, 누르고 있다는 신호가 끊기면 여기서 멈춘다. 물리 비상정지 버튼을 대신하지 않는다.
"""
import asyncio
import logging
import time
from collections import OrderedDict

from .arm import JOINTS, TCP
from .mock_robot import AUTONOMOUS, MANUAL

AXES = (*JOINTS, *TCP, 'HOME', 'GUIDE')   # GUIDE는 가짜 로봇에서 손으로 미는 흉내다.
METHODS = ('JOG', 'TEACH')                 # 버튼 조작, 직접교시
SLOW_LIMIT = 250   # 사람이 가까이 있는 수동 조작의 속도 상한(mm/초). 설정이 이보다 빠르면 시작하지 않는다.
NO_ROBOT = '모의 작업 관리자와 시험하는 실행(--test)이라 로봇이 없습니다. 실제 로봇은 옵션 없이 켜세요.'
KEEP = 1000        # 끝난 조작을 기억하는 수. 늦게 도착한 신호가 로봇을 다시 움직이지 않게 한다.


class ManualError(ValueError):
    """지금 할 수 없는 조작을 요청했을 때 이유와 함께 낸다."""


class ManualControl:
    """수동 모드의 켜짐과 현재 조작 하나를 관리한다."""

    def __init__(self, config, robot, manager, notify):
        """설정, 로봇, 작업 관리자, 관리자 화면을 갱신할 함수를 보관한다."""
        self.speeds, self.timeout = config['speeds'], config['hold_timeout_seconds']
        if any(speed['linear'] > SLOW_LIMIT for speed in self.speeds.values()):
            raise ValueError(f'config/manual.yaml의 linear는 {SLOW_LIMIT}mm/초를 넘을 수 없습니다')
        self.robot, self.manager, self.notify = robot, manager, notify
        self.on, self.method = False, 'JOG'
        self.current = None           # 지금 누르고 있는 조작 (조작 번호, 축, 방향, 속도 이름)
        self.last_signal = 0
        self.ended = OrderedDict()    # 끝난 조작 번호와 이유
        self.watcher = None

    def gate(self):
        """새 자동 작업을 막아야 하는 이유의 코드를 반환한다. 막지 않으면 빈 문자열이다."""
        if self.on:
            return 'MANUAL'
        # 파지 상태를 모르면 물건을 떨어뜨릴 수 있으므로 관리자가 열거나 닫을 때까지 막는다.
        unsure = self.robot.gripper_state == 'UNKNOWN' and not self.manager.active
        return 'ROBOT_LOCKED' if self.robot.inhibited or unsure else ''

    def view(self):
        """관리자 화면에 보일 수동 조작 상태를 반환한다."""
        return {'available': True, 'on': self.on, 'method': self.method, 'guided': self.robot.guided,
                'can_pretend': self.robot.can_pretend, 'moving': self.current[1] if self.current else '',
                'locked': self.robot.inhibited, 'gate': self.gate(), 'speeds': self.speeds,
                'position': dict(zip((*JOINTS, *TCP), self.robot.position))}

    async def switch(self, on):
        """수동 모드를 켜거나 끈다. 자동 작업이 끝나지 않았으면 켤 수 없다."""
        if on and self.manager.active:
            raise ManualError('자동 작업이 진행 중입니다. 작업을 취소한 뒤 켜세요.')
        self._require_hands_off()
        self._finish('OFF')
        self.robot.set_mode(MANUAL if on else AUTONOMOUS)
        self.on, self.method = on, 'JOG'
        logging.warning('수동 모드 %s', '켜짐' if on else '꺼짐')
        self.notify()

    async def choose(self, method):
        """버튼 조작과 직접교시를 바꾼다. 로봇은 움직이지 않는다.

        두산의 수동 모드(ROBOT_MODE_MANUAL)는 조그와 직접교시에 함께 쓰이고 switch에서 이미 바꿨다.
        여기서는 사람이 팔을 잡는 동안 이동 버튼과 그리퍼를 막는다.
        """
        self._require_ready()
        self._require_hands_off()
        if self.current:
            raise ManualError('로봇이 멈춘 뒤 바꾸세요.')
        self.method = method
        logging.warning('수동 조작 방법: %s', method)
        self.notify()

    def _require_hands_off(self):
        """사람이 손으로 움직이는 동안 다른 조작으로 넘어가지 않게 한다."""
        if self.robot.guided:
            raise ManualError('손으로 움직이는 중입니다. 로봇의 직접교시 버튼에서 손을 뗀 뒤 바꾸세요.')

    def _require_ready(self):
        """수동 모드가 켜져 있고 로봇이 정지 상태가 아닌지 확인한다."""
        if not self.on:
            raise ManualError('수동 모드를 먼저 켜세요.')
        if self.robot.inhibited:
            raise ManualError('로봇이 정지돼 있습니다. 주변을 확인하고 정지를 해제하세요.')

    def hold(self, motion_id, axis, direction, speed):
        """누르고 있다는 신호를 받는다. 처음이면 움직이기 시작하고, 이미 끝난 조작이면 무시한다."""
        if motion_id in self.ended:
            return {'moving': False, 'reason': self.ended[motion_id]}
        self._require_ready()
        if self.method == 'TEACH' and axis != 'GUIDE':
            raise ManualError('직접교시 중에는 버튼으로 움직일 수 없습니다. 버튼 조작으로 바꾸세요.')
        if axis == 'GUIDE' and not (self.method == 'TEACH' and self.robot.can_pretend):
            raise ManualError('손으로 미는 흉내는 가짜 로봇의 직접교시에서만 할 수 있습니다.')
        command = (motion_id, axis, direction, speed)
        if self.current and self.current != command:
            raise ManualError('다른 조작으로 이미 움직이고 있습니다.')
        self.last_signal = time.monotonic()
        if not self.current:
            self.current = command
            limits = self.speeds[speed]
            if axis == 'HOME':
                self.robot.go_home(limits)
            elif axis == 'GUIDE':
                self.robot.pretend_guide()
            else:
                kind = 'joint' if axis in JOINTS else 'linear' if axis in TCP[:3] else 'rotation'
                self.robot.jog(axis, direction * limits[kind])
            self.watcher = asyncio.create_task(self._watch(motion_id))
            self.notify()
        return {'moving': True, 'reason': ''}

    def release(self, motion_id):
        """버튼에서 손을 뗐을 때 멈춘다. 시작 신호보다 먼저 도착해도 그 조작은 시작되지 않는다."""
        if self.current and self.current[0] == motion_id:
            self._finish('RELEASED')
            self.notify()
        else:
            self._remember(motion_id, 'RELEASED')

    async def _watch(self, motion_id):
        """신호가 끊기거나 홈에 도착하면 조작을 끝낸다."""
        while self.current and self.current[0] == motion_id:
            left = self.last_signal + self.timeout - time.monotonic()
            if left <= 0 or not self.robot.moving:
                self._finish('LOST' if left <= 0 else 'LIMIT' if self.robot.limited
                             else 'FAILED' if self.robot.failed else 'DONE')
                return self.notify()
            await asyncio.sleep(min(left, 0.05))

    def _remember(self, motion_id, reason):
        """끝난 조작을 기억하고 너무 오래된 것은 잊는다."""
        self.ended.setdefault(motion_id, reason)
        while len(self.ended) > KEEP:
            self.ended.popitem(last=False)

    def _finish(self, reason):
        """현재 조작을 멈추고 끝난 이유를 남긴다."""
        self.robot.stop(soft=reason == 'RELEASED')     # 손을 뗀 것이 아니면 급히 세운다.
        if self.current:
            self._remember(self.current[0], reason)
            self.current = None

    async def stop_now(self):
        """어떤 모드에서든 로봇을 멈추고, 해제할 때까지 모든 동작을 막는다."""
        self._finish('STOPPED')
        self.method = 'JOG'
        logging.warning('관리자가 로봇을 긴급 정지함')
        if not self.manager.halt():
            if not self.robot.inhibited:
                self.robot.lock()
            self.notify()

    async def clear_safety(self):
        """보호 정지를 푼다. 이 화면의 잠금은 그대로 두며 로봇은 움직이지 않는다."""
        if self.robot.safety_state == 'EMERGENCY_STOP':
            raise ManualError('비상정지 버튼이 눌려 있습니다. 현장의 버튼을 직접 푼 뒤 다시 누르세요.')
        if self.robot.safety_state != 'PROTECTIVE_STOP':
            raise ManualError('로봇이 이미 정상 상태라 풀 것이 없습니다.')
        self.robot.safety_state = 'NORMAL'
        logging.warning('관리자가 안전모드를 해제함')
        self.notify()

    async def unlock(self):
        """현장을 확인한 관리자의 요청으로 정지를 해제한다. 로봇은 움직이지 않는다."""
        if not self.on and not self.manager.active:    # 보류 중에는 수동 모드를 켤 수 없어 바로 해제한다.
            raise ManualError('수동 모드를 먼저 켜세요.')
        if self.robot.safety_state == 'EMERGENCY_STOP':
            raise ManualError('현장의 비상정지 버튼이 눌려 있습니다. 버튼을 직접 풀어야 합니다.')
        if self.robot.safety_state == 'UNKNOWN':
            raise ManualError('보호 상태를 확인할 수 없어 해제하지 않았습니다.')
        self.robot.release()
        logging.warning('관리자가 로봇 정지를 해제함')
        self.notify()

    async def grip(self, opened):
        """움직이지 않을 때만 그리퍼를 열거나 닫는다."""
        self._require_ready()
        if self.method == 'TEACH':
            raise ManualError('직접교시 중에는 손이 끼일 수 있어 그리퍼를 조작할 수 없습니다.')
        if self.current:
            raise ManualError('로봇이 움직이는 동안에는 그리퍼를 조작할 수 없습니다.')
        self.robot.grip(opened)
        self.notify()

    async def close(self):
        """백엔드가 꺼질 때 로봇을 멈춘다."""
        self._finish('OFF')
        if self.watcher:
            await asyncio.gather(self.watcher, return_exceptions=True)


class NoManualControl:
    """팀의 모의 작업 관리자와 시험할 때 ManualControl 대신 모든 조작을 거절한다.

    가짜 로봇을 움직이면 실제 로봇이 움직이거나 멈춘 것으로 잘못 알 수 있어 흉내도 내지 않는다.
    """

    on = False

    def __init__(self, config, manager):
        """화면에 보일 속도 설정과 작업 관리자를 보관한다."""
        self.speeds, self.manager = config['speeds'], manager
        self.canceling = None

    def gate(self):
        """새 작업을 막아야 하는 이유의 코드를 반환한다. 연결돼 있으면 빈 문자열이다."""
        return '' if self.manager.connected else 'MANAGER_OFFLINE'

    def view(self):
        """관리자 화면이 모든 조작 버튼을 잠그도록 꺼진 상태를 반환한다."""
        return {'available': False, 'on': False, 'method': 'JOG', 'guided': False,
                'can_pretend': False, 'moving': '', 'locked': False, 'gate': self.gate(),
                'speeds': self.speeds, 'position': {}, 'problem': NO_ROBOT}

    async def _refuse(self, *_):
        """조작을 거절하고 이유를 알린다."""
        raise ManualError(NO_ROBOT)

    switch = choose = unlock = clear_safety = grip = _refuse

    def hold(self, *_):
        """이동을 거절하고 이유를 알린다."""
        raise ManualError(NO_ROBOT)

    def release(self, motion_id):
        """움직이는 조작이 없으므로 손을 뗐다는 신호는 할 일이 없다."""

    async def stop_now(self):
        """로봇을 멈출 수 없으므로 작업 취소만 요청하고, 정지는 실패로 알린다."""
        if self.manager.can_cancel:
            self.canceling = asyncio.create_task(self.manager.cancel(self.manager.state['task_id']))
        raise ManualError('시험 실행이라 로봇에 정지를 전달하지 못했습니다. '
                          '현장의 비상정지 버튼을 누르세요.')

    async def close(self):
        """멈출 로봇이 없다."""
