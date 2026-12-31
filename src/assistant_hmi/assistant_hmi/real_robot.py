"""관리자의 수동 조작을 실제 두산 드라이버와 로봇 담당의 그리퍼 도구로 전달한다.

입력은 ManualControl의 이동·정지, 출력은 드라이버 서비스 요청이다. 두산 조그는 정지를 받을 때까지 움직이므로
쓰지 않고, STEP_SECONDS만큼만 가는 이동을 이어서 보낸다. 백엔드가 갑자기 꺼져도 로봇은 거기서 멈춘다.
"""
import asyncio
import fcntl
import logging
import os
import sys
import time
from pathlib import Path

import numpy as np

from .arm import JOINTS, LIMITS, TCP, Unreachable, frames, pose, reading, solve, turn
from .manual import ManualControl, ManualError
from .mock_robot import AUTONOMOUS, MANUAL

ROOT = Path(__file__).resolve().parents[3]
LOCK = ROOT / 'build/pen_real.lock'     # 로봇 담당의 모든 로봇 프로그램이 움직이는 동안 잡는 잠금
STEP_SECONDS = 3      # 이동 한 번의 길이. 신호와 백엔드가 모두 끊겨도 이보다 오래 움직이지 않는다.
CHECKS = 24           # 이동 한 번에서 관절 한계와 높이를 확인할 지점 수. `빠르게` 속도에서 15mm 간격이다.
QUICK, SOFT = 1, 2     # 두산의 정지 방법. QUICK은 바로 서서 덜컥거리고, SOFT는 속도를 줄이며 선다.
SOFT_SECONDS = 1.0    # 부드럽게 멈추기를 기다리는 시간. 이 안에 서지 않으면 급히 세운다.
REPLY = 2.0           # 드라이버의 답을 기다리는 시간(초)
WATCH = 0.2           # 관리자 화면의 위치와 연결을 확인하는 간격(초)
GRIP_SECONDS = 20     # 그리퍼 도구가 끝나기를 기다리는 시간. 도구는 보통 몇 초 안에 끝난다.
STANDBY, MOVING, TEACHING = 1, 2, 4
STATES = {0: '초기화 중', STANDBY: '대기', MOVING: '움직이는 중', 3: '서보 꺼짐', TEACHING: '직접교시 중', 5: '안전 정지',
          6: '비상정지', 7: '원점 맞추는 중', 8: '복구 모드', 9: '안전 정지 2', 10: '서보 꺼짐 2', 15: '준비 안 됨'}
SAFETY = {STANDBY: 'NORMAL', MOVING: 'NORMAL', TEACHING: 'NORMAL', 5: 'PROTECTIVE_STOP', 9: 'PROTECTIVE_STOP',
          6: 'EMERGENCY_STOP'}
# 두산이 멈춘 상태마다 푸는 명령(set_robot_control). 9와 10은 복구 모드를 거친다. 비상정지(6)는 현장의 버튼으로만 푼다.
CLEAR = {3: 3, 5: 2, 8: 7, 9: 4, 10: 5}
CLEAR_SECONDS = 8     # 풀리기를 기다리는 시간. 서보를 켜는 데 몇 초 걸린다.
SERVICES = {'move_line': ('motion', 'MoveLine'), 'move_joint': ('motion', 'MoveJoint'),
            'move_stop': ('motion', 'MoveStop'), 'check_motion': ('motion', 'CheckMotion'),
            'get_current_posx': ('aux_control', 'GetCurrentPosx'), 'get_current_tcp': ('tcp', 'GetCurrentTcp'),
            'get_current_tool': ('tool', 'GetCurrentTool'), 'get_robot_state': ('system', 'GetRobotState'),
            'set_robot_mode': ('system', 'SetRobotMode'), 'set_robot_control': ('system', 'SetRobotControl')}


def tip_pose(values):
    """두산의 끝점 값(mm, Z-Y-Z 도)을 4×4 자세로 바꾼다."""
    first, second, third = np.radians(values[3:6])
    return pose(np.array(values[:3]) / 1000,
                turn((0, 0, 1), first) @ turn((0, 1, 0), second) @ turn((0, 0, 1), third))


def tip_values(matrix):
    """4×4 자세를 두산의 끝점 값(mm, Z-Y-Z 도)으로 바꾼다."""
    turned = matrix[:3, :3]
    second = np.arctan2(np.hypot(turned[0, 2], turned[1, 2]), turned[2, 2])
    if np.sin(second) > 1e-4:
        first, third = np.arctan2(turned[1, 2], turned[0, 2]), np.arctan2(turned[2, 1], -turned[2, 0])
    else:   # 똑바로 위나 아래를 볼 때는 두 각도를 나눌 수 없어 한쪽에 모은다.
        first, third = 0, np.arctan2(turned[1, 0], turned[1, 1])
    return [float(value) for value in (*matrix[:3, 3] * 1000, *np.degrees([first, second, third]))]


def lowest(joints):
    """팔꿈치부터 손끝까지 가장 낮은 곳의 높이(m)를 반환한다."""
    return min(frame[2, 3] for frame in frames(joints)[2:])


def describe(state):
    """대기 상태가 아닌 로봇의 상태를 관리자에게 보일 문장으로 반환한다."""
    return (f"로봇이 대기 상태가 아닙니다(지금: {STATES.get(state, state)}). "
            + ('주변을 확인하고 안전모드 해제를 누르세요.' if state in CLEAR else '펜던트에서 알람과 서보를 확인하세요.'))


class RealRobot:
    """두산 드라이버로 짧은 이동을 이어 보내고 멈춘다. ManualControl이 MockRobot처럼 쓴다."""

    can_pretend = False

    def __init__(self, config, node, sensors):
        """드라이버 접속을 만든다. 두산 메시지를 찾지 못하면 조작을 잠근 채로 둔다."""
        self.home, self.floor = np.radians(np.array(config['home_joints_deg'], float)), config['floor_z_mm'] / 1000
        self.tcp, self.node, self.sensors = config['tcp_name'], node, sensors
        self.gripper_host = config['gripper_host']
        self.gripper = config.get('gripper_command') or [sys.executable, str(ROOT / 'scripts/gripper.py')]
        self.lock_file, self.lock_path = None, Path(config.get('lock_file') or LOCK)
        self.mover = self.stopping = self.sent = None
        self.soft = False       # 지금 하는 정지를 부드럽게 하는지
        self.inhibited = self.limited = self.failed = self.gripping = False
        self.problem, self.state, self.gripper_state = '', None, 'UNKNOWN'
        self.clients = {}
        try:
            from dsr_msgs2 import srv
        except ImportError:
            return
        for name, (group, kind) in SERVICES.items():
            self.clients[name] = node.create_client(getattr(srv, kind), f"{config['driver']}{group}/{name}")

    # 상태 ------------------------------------------------------------------

    @property
    def offline(self):
        """조작할 수 없는 연결 문제를 반환한다. 연결돼 있으면 빈 문자열이다."""
        if not self.clients:
            return ('백엔드가 두산 메시지(dsr_msgs2)를 찾지 못했습니다. .env의 DOOSAN에 두산 드라이버의 '
                    'setup.bash 위치를 적고 백엔드를 다시 켜세요.')
        if not self.sensors.connected('robot'):
            return '로봇 드라이버가 보이지 않습니다. 로봇 전원, 드라이버, 도메인 번호를 확인하세요.'
        if self.node.count_services(self.clients['move_stop'].srv_name) > 1:
            return '로봇 드라이버가 둘 이상 켜져 있습니다. 하나만 남기세요.'
        return ''

    @property
    def moving(self):
        """이 화면에서 시킨 이동이 진행 중인지 반환한다."""
        return self.mover is not None and not self.mover.done()

    @property
    def halting(self):
        """정지를 확인하는 중인지 반환한다."""
        return self.stopping is not None and not self.stopping.done()

    @property
    def guided(self):
        """사람이 손으로 움직이는 중인지 반환한다."""
        return self.state == TEACHING

    @property
    def safety_state(self):
        """마지막으로 읽은 안전 상태의 이름을 반환한다."""
        return SAFETY.get(self.state, 'UNKNOWN')

    @property
    def position(self):
        """관절(도)과 끝점(mm, 도)을 반환한다. 최근 값이 없으면 빈 목록이다."""
        joints = self.sensors.pose()
        return reading(np.radians(joints)) if joints else []

    def _joints(self):
        """지금 관절 각도(라디안)를 반환한다. 최근 값이 없으면 움직이지 않게 오류를 낸다."""
        if not (joints := self.sensors.pose()):
            raise ManualError('로봇의 관절 값이 오지 않습니다. 드라이버를 확인하세요.')
        return np.radians(np.array(joints, float))

    async def call(self, name, **fields):
        """드라이버에 한 번 요청하고 답을 반환한다. 답이 없거나 실패면 ManualError를 낸다."""
        client = self.clients.get(name)
        if not client or not client.service_is_ready():
            raise ManualError(self.offline or f'로봇 드라이버의 {name}이 준비되지 않았습니다.')
        loop = asyncio.get_running_loop()
        reply = loop.create_future()

        def finish(done):
            """답을 기다리는 쪽을 깨운다. 이미 포기했으면 버린다."""
            if not reply.done():
                reply.set_result(done.result())

        def pass_on(done):
            """ROS 흐름에서 받은 답을 웹 서버의 흐름으로 넘긴다."""
            try:
                loop.call_soon_threadsafe(finish, done)
            except RuntimeError:
                pass    # 백엔드가 꺼지는 중이다.
        waiting = client.call_async(client.srv_type.Request(**fields))
        if name in ('move_line', 'move_joint'):
            self.sent = waiting
        waiting.add_done_callback(pass_on)
        try:
            result = await asyncio.wait_for(reply, REPLY)
        except TimeoutError:
            raise ManualError(f'로봇 드라이버가 {name}에 답하지 않습니다. 다른 프로그램이 로봇을 움직이고 있는지 '
                              '확인하세요.') from None
        if not result.success:
            raise ManualError(f'로봇 드라이버가 {name} 요청을 거절했습니다. 펜던트의 알람을 확인하세요.')
        return result

    async def refresh(self):
        """로봇 상태를 새로 읽어 반환한다. 읽지 못하면 모름으로 두고 오류를 낸다."""
        try:
            self.state = (await self.call('get_robot_state')).robot_state
        except ManualError:
            self.state = None
            raise
        return self.state

    async def check(self):
        """움직여도 되는 대기 상태인지 확인한다."""
        if await self.refresh() != STANDBY:
            raise ManualError(describe(self.state))

    # 켜고 끄기 --------------------------------------------------------------

    def hold_lock(self):
        """다른 로봇 프로그램이 시작하지 못하게 공용 잠금을 잡는다. 이미 쓰고 있으면 오류를 낸다."""
        self.lock_path.parent.mkdir(exist_ok=True)
        file = self.lock_path.open('a')
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            file.close()
            raise ManualError('다른 로봇 프로그램이 로봇을 쓰고 있습니다. 끝난 뒤 다시 하세요.') from None
        self.lock_file = file

    def drop_lock(self):
        """공용 잠금을 놓는다."""
        if self.lock_file:
            self.lock_file.close()
            self.lock_file = None

    async def begin(self):
        """잠금을 잡고 로봇의 상태와 끝점 설정을 확인한다. 로봇은 움직이지 않는다."""
        self.hold_lock()
        try:
            await self.check()
            for _ in range(20):     # 관절 값은 요청한 뒤부터 받기 시작한다.
                if self.sensors.pose():
                    break
                await asyncio.sleep(0.05)
            self._joints()
            tcp = (await self.call('get_current_tcp')).info
            if tcp != self.tcp:
                raise ManualError(f"끝점(TCP) 설정이 '{tcp}'입니다. 펜던트에서 {self.tcp}로 바꾸세요.")
            await self.call('set_robot_mode', robot_mode=AUTONOMOUS)    # 이동 명령은 자동 모드에서만 받는다.
        except BaseException:
            self.drop_lock()
            raise
        self.problem, self.failed = '', False

    async def clear_safety(self, teaching):
        """제어기의 안전 정지, 서보 꺼짐, 복구 모드를 풀고 대기 상태가 됐는지 확인한다. 이동 명령은 보내지 않는다."""
        state, tried, calm = await self.refresh(), set(), 0
        if state in (STANDBY, MOVING, TEACHING):
            raise ManualError('로봇이 이미 정상 상태라 풀 것이 없습니다.')
        if state == 6:
            raise ManualError('비상정지 버튼이 눌려 있습니다. 현장의 버튼을 직접 푼 뒤 다시 누르세요.')
        if state not in CLEAR:
            raise ManualError(describe(state))
        end = time.monotonic() + CLEAR_SECONDS
        while time.monotonic() < end:
            # 드라이버는 요청이 통하지 않아도 성공이라고 답하므로 상태로 확인한다. 풀자마자 다시 멈추면 되풀이하지 않는다.
            if state in CLEAR and state not in tried:
                tried.add(state)
                await self.call('set_robot_control', robot_control=CLEAR[state])
            await asyncio.sleep(0.2)
            state = await self.refresh()
            calm = calm + 1 if state == STANDBY else 0
            if calm >= 3:
                await self.call('set_robot_mode', robot_mode=MANUAL if teaching else AUTONOMOUS)
                return
        raise ManualError(f'안전모드가 풀리지 않았습니다(지금: {STATES.get(state, state)}). 팔이 부딪힌 채이거나 움직일 수 있는 '
                          '범위를 벗어났을 수 있습니다. 펜던트에서 알람을 확인하세요.')

    async def teach(self, on):
        """직접교시를 할 수 있는 두산의 수동 모드로 바꾸거나 되돌린다. 로봇은 움직이지 않는다."""
        await self.check()
        if on and not (await self.call('get_current_tool')).info.strip():
            raise ManualError('툴 무게가 비어 있어 직접교시 때 팔이 처질 수 있습니다. 펜던트에서 툴 무게를 고르세요.')
        await self.call('set_robot_mode', robot_mode=MANUAL if on else AUTONOMOUS)

    async def end(self):
        """자동 모드로 되돌리고 잠금을 놓는다. 되돌리지 못해도 잠금은 놓고 오류를 낸다."""
        try:
            if not await self.settled():
                raise ManualError(self.problem)
            await self.call('set_robot_mode', robot_mode=AUTONOMOUS)
        finally:
            self.drop_lock()

    # 이동 ------------------------------------------------------------------

    def jog(self, axis, velocity):
        """축 하나를 velocity(mm/초 또는 도/초)로 stop을 부를 때까지 움직인다."""
        self._start(self._jog(axis, velocity))

    def go_home(self, speed):
        """팔이 낮으면 홈 높이까지 올린 뒤 홈으로 간다."""
        self._start(self._go_home(speed))

    def _start(self, motion):
        """이동을 시작한다. 한계에 닿으면 limited, 문제가 생기면 failed와 problem으로 알린다."""
        self.limited = self.failed = False
        self.problem, self.sent = '', None
        self.mover = asyncio.create_task(self._run(motion))

    async def _run(self, motion):
        """이동을 끝까지 하고 끝난 이유를 남긴다. 중간에 문제가 생기면 정지를 요청한다."""
        try:
            await self.check()
            await motion
        except Unreachable:
            self.limited = True
        except Exception as error:
            if not isinstance(error, ManualError):
                logging.exception('수동 이동 오류')
            self.failed = True
            self.problem = str(error) if isinstance(error, ManualError) else '수동 이동 중 오류가 나서 멈췄습니다.'
            if self.sent:       # 아직 아무것도 보내지 않았으면 다른 프로그램의 이동을 건드리지 않는다.
                self.halt()
        finally:
            motion.close()

    def _path(self, goals):
        """goals(관절 자세들)를 차례로 확인해 갈 수 있는 지점의 수를 반환한다. 한 곳도 못 가면 Unreachable을 낸다."""
        before, count = self._joints(), 0
        for goal in goals:
            if (np.abs(goal) > LIMITS).any() or lowest(goal) < min(self.floor, lowest(before) - 1e-9) \
                    or np.abs(goal - before).max() > np.radians(20):
                break
            before, count = goal, count + 1
        if not count:
            raise Unreachable('더 갈 수 없는 위치입니다')
        return count

    async def _finish(self, seconds, arrived):
        """이동이 끝나기를 기다리고 목표에 도착했는지 확인한다."""
        begin = time.monotonic()
        while True:
            await asyncio.sleep(0.05)
            spent = time.monotonic() - begin
            if spent > 0.3 and (await self.call('check_motion')).status == 0:
                break
            if spent > seconds * 2 + 3:
                raise ManualError('이동이 예상보다 오래 걸려 멈췄습니다.')
        for _ in range(20):     # 관절 값은 조금 늦게 오고, 팔은 도착한 뒤에도 잠시 자리를 잡는다.
            if await arrived():
                return
            await asyncio.sleep(0.1)
        await self.check()
        raise ManualError('로봇이 목표까지 가지 않고 멈췄습니다. 부딪힌 곳이 없는지 확인하세요.')

    async def _to_joints(self, goal, speed):
        """관절을 goal(라디안)까지 speed(도/초)로 움직인다."""
        far = np.degrees(np.abs(goal - self._joints()).max())
        await self.call('move_joint', pos=np.degrees(goal).tolist(), vel=float(speed), acc=speed * 2.0, sync_type=1)

        async def arrived():
            """목표 관절에 왔는지 반환한다."""
            return np.degrees(np.abs(goal - self._joints()).max()) < 0.5
        await self._finish(far / speed, arrived)

    async def _tip(self):
        """제어기가 계산한 지금 끝점 자세를 반환한다."""
        return tip_pose((await self.call('get_current_posx', ref=0)).task_pos_info[0].data[:6])

    async def _shift(self, unit, amount, linear, rotation, straight=True):
        """끝점을 unit 방향으로 amount(m)만큼 옮긴다. straight가 False면 제자리에서 amount(라디안)만큼 돌린다."""
        def moved(tip, part):
            """tip에서 part(0~1)만큼 갔을 때의 자세를 반환한다."""
            if straight:
                return pose(tip[:3, 3] + unit * amount * part, tip[:3, :3])
            return pose(tip[:3, 3], turn(unit, amount * part) @ tip[:3, :3])
        joints, goals = self._joints(), []
        start, begin = frames(joints)[-1], await self._tip()
        for index in range(CHECKS):
            try:
                joints = solve(moved(start, (index + 1) / CHECKS), joints)
            except Unreachable:
                break
            goals.append(joints)
        goal = moved(begin, self._path(goals) / CHECKS)
        await self.call('move_line', pos=tip_values(goal), vel=[float(linear), float(rotation)],
                        acc=[linear * 2.0, rotation * 2.0], ref=0, sync_type=1)

        async def arrived():
            """목표 끝점에 왔는지 반환한다."""
            now = await self._tip()
            angle = np.arccos(np.clip((np.trace(now[:3, :3].T @ goal[:3, :3]) - 1) / 2, -1, 1))
            return np.linalg.norm(now[:3, 3] - goal[:3, 3]) < 0.001 and np.degrees(angle) < 0.5
        await self._finish(STEP_SECONDS, arrived)

    async def _jog(self, axis, velocity):
        """멈출 때까지 짧은 이동을 이어 간다."""
        amount, speed = velocity * STEP_SECONDS, abs(velocity)
        while True:
            if axis in JOINTS:
                start, step = self._joints(), np.radians(amount) * np.eye(6)[JOINTS.index(axis)]
                count = self._path([start + step * (index + 1) / CHECKS for index in range(CHECKS)])
                await self._to_joints(start + step * count / CHECKS, speed)
            elif axis in TCP[:3]:
                await self._shift(np.eye(3)[TCP.index(axis)], amount / 1000, speed, 5)
            else:
                await self._shift(np.eye(3)[TCP.index(axis) - 3], np.radians(amount), 10, speed, straight=False)

    async def _go_home(self, speed):
        """끝점이 홈보다 낮으면 수직으로 올리고, 홈까지 관절을 짧게 나눠 움직인다."""
        height = frames(self.home)[-1][2, 3]
        while (left := height - frames(self._joints())[-1][2, 3]) > 0.002:
            await self._shift(np.array([0, 0, 1.0]), min(left, speed['linear'] / 1000 * STEP_SECONDS),
                              speed['linear'], speed['rotation'])
        while True:
            start = self._joints()
            way = self.home - start
            far = np.degrees(np.abs(way).max())
            if far < 0.05:
                return
            part = min(1, speed['joint'] * STEP_SECONDS / far)
            if self._path([start + way * part * (index + 1) / CHECKS for index in range(CHECKS)]) < CHECKS:
                raise Unreachable('홈으로 가는 길이 너무 낮습니다')
            await self._to_joints(start + way * part, speed['joint'])
            if part == 1:
                return

    # 정지 ------------------------------------------------------------------

    def stop(self, soft=False):
        """이 화면에서 시킨 이동을 멈춘다. soft면 속도를 줄이며 선다. 다른 프로그램의 이동은 건드리지 않는다."""
        if self.moving:
            self.mover.cancel()
            if self.sent:
                self.halt(soft)

    def halt(self, soft=False):
        """정지를 요청하고 멈췄는지 확인하기 시작한다. 부드럽게 멈추는 중에 급한 정지가 오면 급히 세운다."""
        self.soft = soft and (self.soft or not self.halting)
        if not self.halting:
            self.stopping = asyncio.create_task(self._confirm_stop())

    async def _confirm_stop(self):
        """멈춘 것을 확인한다. 부드러운 정지는 한 번만, 급한 정지는 멈출 때까지 요청한다. 확인하지 못하면 새 이동을 막는다."""
        begin, still, asked = time.monotonic(), 0, False
        while (spent := time.monotonic() - begin) < 4:
            # 이동 요청이 아직 답을 받지 못했으면 정지가 먼저 도착했을 수 있어 다시 보낸다.
            late = self.sent is not None and not self.sent.done()
            try:
                soft = self.soft and spent < SOFT_SECONDS
                if not soft or not asked:    # 줄어드는 중에 다시 보내면 감속이 끊긴다.
                    await self.call('move_stop', stop_mode=SOFT if soft else QUICK)
                    asked = not late
                still = still + 1 if not late and (await self.call('check_motion')).status == 0 else 0
            except ManualError:
                still = 0
            if still >= 2:
                return True
            await asyncio.sleep(0.05)
        self.inhibited = True
        self.problem = '로봇이 멈췄는지 확인하지 못했습니다. 현장의 비상정지 버튼을 누르고 로봇을 확인하세요.'
        logging.error('수동 이동의 정지를 확인하지 못함')
        return False

    async def settled(self):
        """정지 확인이 끝날 때까지 기다리고 멈춘 것을 확인했는지 반환한다."""
        return await asyncio.shield(self.stopping) if self.stopping else True

    def release(self):
        """이 화면의 정지 잠금을 해제한다. 로봇은 움직이지 않는다."""
        self.inhibited, self.problem = False, ''

    # 그리퍼 ----------------------------------------------------------------

    async def _run_tool(self, *command, **options):
        """프로그램을 끝까지 실행해 (종료 코드, 출력)을 반환한다. 너무 오래 걸리면 끄고 오류를 낸다."""
        tool = await asyncio.create_subprocess_exec(
            *command, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT, **options)
        try:
            output, _ = await asyncio.wait_for(tool.communicate(), GRIP_SECONDS)
        except TimeoutError:
            tool.kill()
            await tool.wait()
            raise ManualError('그리퍼가 답하지 않습니다. 그리퍼 연결을 확인하세요.') from None
        return tool.returncode, output.decode(errors='replace').strip()

    async def grip(self, opened):
        """로봇 담당의 그리퍼 도구로 열거나 닫는다. 도구가 같은 잠금을 쓰므로 그동안만 놓는다."""
        self.gripping = True
        try:
            await self.check()
            # 공유기를 거치면(via) 같은 주소의 다른 기기일 수 있어 랜선으로 이어졌을 때만 보낸다.
            code, route = await self._run_tool('ip', 'route', 'get', self.gripper_host)
            if code or ' via ' in route:
                raise ManualError('이 PC가 그리퍼와 랜선으로 연결돼 있지 않습니다. 로봇에 연결된 PC에서 백엔드를 켜세요.')
            self.gripper_state = 'UNKNOWN'
            paths = [str(ROOT / 'src/assistant_robot'), os.environ.get('PYTHONPATH', '')]
            self.drop_lock()
            try:
                code, output = await self._run_tool(
                    *self.gripper, 'open' if opened else 'close', cwd=ROOT,
                    env={**os.environ, 'PYTHONPATH': os.pathsep.join(filter(None, paths))})
            finally:
                self.hold_lock()
            if code:
                raise ManualError(f"그리퍼를 움직이지 못했습니다. {output.splitlines()[-1] if output else ''}")
            self.gripper_state = 'OPEN' if opened else 'CLOSED'
        finally:
            self.gripping = False


class RealControl(ManualControl):
    """실제 로봇의 수동 조작. 누르고 있는 동안만 움직이는 규칙은 ManualControl과 같다."""

    def __init__(self, config, robot, manager, notify, busy):
        """busy는 로봇을 다른 곳에서 쓰는 이유를 반환하는 함수다. 쓰지 않으면 빈 문자열이다."""
        super().__init__(config, robot, manager, notify)
        self.busy, self.guard, self.shown, self.changing = busy, None, None, False
        self.lost = ''          # 켜져 있는 동안 로봇 상태를 읽지 못한 이유
        self.canceling = None

    def start(self):
        """연결과 상태를 지켜보기 시작한다."""
        self.guard = asyncio.create_task(self._guard())

    def gate(self):
        """새 자동 작업을 막아야 하는 이유의 코드를 반환한다."""
        if not self.manager.connected:
            return 'MANAGER_OFFLINE'
        return 'MANUAL' if self.on else 'ROBOT_LOCKED' if self.robot.inhibited else ''

    def view(self):
        """관리자 화면에 보일 상태를 반환한다. problem은 지금 조작할 수 없는 이유다."""
        robot, offline = self.robot, self.robot.offline
        problem = offline or self.lost or robot.problem
        if self.on and not problem and robot.state not in (None, STANDBY, MOVING, TEACHING):
            problem = describe(robot.state)
        state = {'available': not offline or self.on, 'on': self.on, 'method': self.method,
                 'guided': self.on and robot.guided, 'can_pretend': False,
                 'moving': self.current[1] if self.current else '', 'locked': robot.inhibited, 'gate': self.gate(),
                 'speeds': self.speeds, 'position': dict(zip((*JOINTS, *TCP), robot.position)) if self.on else {},
                 'problem': problem}
        # 로봇 서버가 꺼져 있어도 이 화면에서 직접 읽은 상태로 조작할 수 있게 한다.
        return {**state, 'safety_state': robot.safety_state, 'gripper_state': robot.gripper_state} if self.on else state

    async def _guard(self):
        """연결이 바뀌면 화면을 갱신하고, 수동 모드 중에 자동 작업이 시작되면 로봇을 넘긴다."""
        asked = 0
        while True:
            await asyncio.sleep(WATCH)
            try:
                if self.on and not self.changing and self.manager.active:
                    logging.warning('자동 작업이 시작돼 수동 모드를 끔')
                    self.robot.problem = '자동 작업이 시작돼 수동 모드를 껐습니다.'
                    await self._leave()
                if self.on and not self.robot.moving and time.monotonic() - asked > 1:
                    asked = time.monotonic()
                    await self.robot.refresh()
                self.lost = ''
            except ManualError as error:
                self.lost = str(error) if self.on else ''
            except Exception:
                logging.exception('수동 조작 확인 오류')
            shown = self.view()
            if shown != self.shown:
                self.shown = shown
                self.notify()

    async def _leave(self):
        """이동을 멈추고 수동 모드를 끈다."""
        self._finish('OFF')
        self.on, self.method, self.lost = False, 'JOG', ''
        await self.robot.end()

    async def switch(self, on):
        """확인을 거쳐 수동 모드를 켜거나 끈다. 로봇은 움직이지 않는다."""
        self._require_idle()
        self.changing = True
        try:
            if on and not self.on:
                if reason := self.robot.offline or await self.busy():
                    raise ManualError(reason)
                await self.robot.begin()
                if self.manager.active:
                    self.robot.drop_lock()
                    raise ManualError('자동 작업이 시작됐습니다. 끝난 뒤 켜세요.')
                self.on, self.method = True, 'JOG'
            elif not on and self.on:
                if self.method == 'TEACH':
                    await asyncio.gather(self.robot.refresh(), return_exceptions=True)
                    self._require_hands_off()
                await self._leave()
            logging.warning('실제 로봇 수동 모드 %s', '켜짐' if self.on else '꺼짐')
        finally:
            self.changing = False
            self.notify()

    def _require_idle(self):
        """켜고 끄기, 그리퍼, 정지 확인이 겹치지 않게 한다."""
        if self.changing or self.robot.gripping:
            raise ManualError('앞의 조작을 처리하고 있습니다. 끝난 뒤 다시 하세요.')
        if self.robot.halting:
            raise ManualError('로봇이 멈추는 중입니다. 잠시 뒤 다시 하세요.')

    def _require_ready(self):
        """움직이기 전에 켜짐, 정지 잠금, 앞 조작의 정지를 확인한다."""
        super()._require_ready()
        self._require_idle()

    async def choose(self, method):
        """버튼 조작과 직접교시를 바꾼다. 로봇은 움직이지 않는다."""
        self._require_ready()
        if self.current:
            raise ManualError('로봇이 멈춘 뒤 바꾸세요.')
        self.changing = True
        try:
            if method != self.method:
                await self.robot.teach(method == 'TEACH')
                self.method = method
                logging.warning('실제 로봇 수동 조작 방법: %s', method)
        finally:
            self.changing = False
            self.notify()

    async def grip(self, opened):
        """움직이지 않을 때만 그리퍼를 열거나 닫는다."""
        self._require_ready()
        if self.method == 'TEACH' or self.current:
            raise ManualError('직접교시 중이거나 움직이는 동안에는 그리퍼를 조작할 수 없습니다.')
        try:
            await self.robot.grip(opened)
        finally:
            if not self.robot.lock_file:    # 그사이 다른 프로그램이 로봇을 쓰기 시작했다.
                self.on = False
            self.notify()

    async def stop_now(self):
        """수동 이동을 멈추고 잠근다. 수동 모드가 아니면 작업 취소만 요청하고 정지는 실패로 알린다."""
        if not self.on:
            if self.manager.can_cancel:
                self.canceling = asyncio.create_task(self.manager.cancel(self.manager.state['task_id']))
                raise ManualError('작업 취소를 요청했습니다. 이 버튼은 자동 작업 중인 로봇을 바로 멈추지 못합니다. '
                                  '위험하면 현장의 비상정지 버튼을 누르세요.')
            raise ManualError('이 화면에서 움직이고 있는 것이 없습니다. 위험하면 현장의 비상정지 버튼을 누르세요.')
        self.robot.inhibited = True
        self._finish('STOPPED')
        self.robot.halt()
        logging.warning('관리자가 실제 로봇의 수동 이동을 긴급 정지함')
        self.notify()
        stopped = await self.robot.settled()
        self.notify()
        if not stopped:
            raise ManualError(self.robot.problem)

    async def clear_safety(self):
        """제어기의 안전모드를 푼다. 수동 모드는 대기 상태에서만 켜지므로 꺼져 있어도 할 수 있다.

        풀리자마자 다른 프로그램이 이어서 움직이지 않도록, 작업이나 로봇 프로그램이 돌고 있으면 거절한다.
        """
        self._require_idle()
        if self.robot.offline:
            raise ManualError(self.robot.offline)
        if self.current:
            raise ManualError('로봇이 멈춘 뒤 누르세요.')
        if not self.on and self.manager.active and self.manager.state['phase'] != 'BLOCKED':
            raise ManualError('자동 작업이 진행 중입니다. 작업을 취소하거나 끝난 뒤 누르세요.')
        self.changing = True
        try:
            if not self.on:
                self.robot.hold_lock()
            await self.robot.clear_safety(self.method == 'TEACH')
            self.robot.problem = ''
            logging.warning('관리자가 실제 로봇의 안전모드를 해제함')
        finally:
            if not self.on:
                self.robot.drop_lock()
            self.changing = False
            self.notify()

    async def unlock(self):
        """로봇이 대기 상태일 때만 이 화면의 잠금을 푼다. 제어기의 안전 정지는 clear_safety로 푼다."""
        if not self.on:
            raise ManualError('수동 모드를 먼저 켜세요.')
        self._require_idle()
        await self.robot.check()
        self.robot.release()
        logging.warning('관리자가 실제 로봇의 수동 조작 잠금을 해제함')
        self.notify()

    async def close(self):
        """백엔드가 꺼질 때 로봇을 멈추고 자동 모드로 되돌린다."""
        if self.guard:
            self.guard.cancel()
            await asyncio.gather(self.guard, return_exceptions=True)
        if self.on:
            try:
                await self._leave()
            except ManualError as error:
                logging.error('수동 모드를 끄지 못함: %s', error)
        await super().close()
