"""실제 로봇으로 품목 하나를 옮기거나 판서하는 실행부. scripts/의 로봇 프로그램을 자식 프로세스로 한 번 실행한다.

입력: Job과 취소 요청, 자식(scripts/action_bridge.py)이 파이프로 보내는 진행 상황, DeviceWatch의 장비 값.
출력: 진행 단계, Status, Result. 어떤 프로그램을 실행할지는 scripts/robot_mode.py가 정한다. 판서는 scripts/board_cycle.py, 복구는 scripts/recover_home.py다.
화면 출력이나 종료 코드만으로 성공을 정하지 않는다. 실패해도 다른 방식으로 다시 시도하지 않는다.
"""
import importlib.util
import json
import os
import select
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

from .device_watch import MOVING, STATES, DeviceWatch
from .robot_runner import IN_PLACE, OPERATIONS, RECOVERING, WRITING, Result, Status

MODES = {'vision': 1, 'grasp': 2}  # control_mode: robot_mode.py의 모드 번호
OPEN_MM = 90.  # 이보다 넓고 잡음 신호가 없으면 열림. 모드 1 프로그램이 시작 전에 요구하는 폭
PROGRAMS = ('robot_mode.py', 'action_bridge.py', 'board_cycle.py', 'recover_home.py')


def lock_owner(path):
    """path의 flock을 잡고 있는 프로세스 번호를 반환한다. 없으면 빈 문자열이다. 잠금을 건드리지 않는다."""
    try:
        inode = str(os.stat(path).st_ino)
        lines = Path('/proc/locks').read_text().splitlines()
    except OSError:
        return ''
    for line in lines:
        kind, owner, place = line.split()[1], line.split()[4], line.split()[5]
        if kind == 'FLOCK' and place.rpartition(':')[2] == inode:
            return owner
    return ''


def find_terminal():
    """이 프로세스의 입력 fd를 반환한다. 입력이 아예 없으면 None이다."""
    try:
        return sys.stdin.fileno()
    except (AttributeError, OSError, ValueError):
        return None


@dataclass
class Trip:
    """로봇 프로그램을 한 번 실행하는 동안 자식이 알려 준 것."""

    job: object
    hand: str = 'OPEN'  # RobotState의 그리퍼 상태 이름
    began: bool = False  # 움직이기 시작했는지
    homing: bool = False  # 그리퍼를 연 뒤 홈으로 가기 시작했는지. 복구에서만 쓴다
    wrote: bool = False  # 답까지 쓰기 시작했는지. 판서에서만 쓴다
    held: bool = False  # 물건을 들고 있다고 알렸는지
    grasped: bool = False  # 한 번이라도 들었는지
    checked: bool = False  # 드는 것을 신호나 폭, 카메라로 확인했는지
    placed: bool = False  # 목적지에서 그리퍼를 열어 놓았는지
    left: bool = False  # 놓은 뒤 빠져나오기 시작했는지
    width: float = None  # 놓을 때 확인한 폭(mm)
    missing: bool = False  # 물건을 찾거나 재지 못했는지
    in_place: bool = False  # 물건이 이미 목적지에 있어 옮기지 않았는지
    waiting: str = ''  # 터미널에서 Enter를 기다리는 질문
    why: str = ''  # 끝나거나 실패한 이유
    end: dict = field(default_factory=dict)  # 자식이 마지막에 보낸 값


class RealRunner:
    """control_mode에 맞는 로봇 프로그램을 품목마다 한 번 실행하고 장비 상태를 알리는 실행부."""

    refuses_cancel = False  # 물건을 든 뒤의 취소도 받고, 정해진 자리에 놓은 다음 끝낸다

    def __init__(self, mode, settings, node, devices=None, terminal=None):
        """settings는 robot_server.yaml의 real이다. devices와 terminal(입력 fd)은 시험에서만 넣는다."""
        self.mode, self.settings, self.log = mode, settings, node.get_logger()
        self.terminal = find_terminal() if terminal is None else terminal
        self.root = Path(settings['workspace']).expanduser().resolve()
        self.python = self.root / Path(settings['python']).expanduser()
        self.lock = self.root / 'build/pen_real.lock'
        self.trip = self.child = self.orders = None
        self.opened = None  # 마지막 동작에서 놓을 때의 폭(mm). 모드 2는 끝까지 벌리지 않는다
        self.held_id = ''  # 동작이 끝난 뒤에도 들고 있는 물건
        self.closing = False  # 서버를 끝내는 중인지
        self.programs = self.devices = None
        self.missing = self.check_setup()
        if not self.missing:
            self.programs = self.load_programs()
            self.devices = devices or DeviceWatch(node, settings)

    def check_setup(self):
        """실행에 필요한 파일과 확인 입력이 갖춰졌는지 본다. 빠진 것이 있으면 이유를 반환한다."""
        lost = [str(self.root / 'scripts' / name) for name in PROGRAMS
                if not (self.root / 'scripts' / name).is_file()]
        if not self.python.is_file():
            lost.append(f'{self.python} (robot_server.yaml의 real.python)')
        if lost:
            return f'{self.mode} 방식을 실행할 파일이 없습니다: {", ".join(lost)}'
        return '' if self.terminal is not None and os.isatty(self.terminal) else (
            '현장 확인(Enter)을 받을 터미널이 없습니다. 로봇 PC의 터미널에서 '
            f'bash scripts/robot_server.bash {self.mode}로 서버를 실행하세요.')

    def load_programs(self):
        """작업공간의 scripts/robot_mode.py를 불러온다. 할 일 목록과 명령 만들기를 그대로 쓴다."""
        spec = importlib.util.spec_from_file_location(
            'robot_mode', self.root / 'scripts/robot_mode.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def task(self, job):
        """Job에 해당하는 robot_mode.py의 작업 이름을 반환한다. 예: pen_fetch, write"""
        if job.operation in ('WRITE', 'RECOVER'):
            return OPERATIONS[job.operation]
        thing = {'math_book': 'book'}.get(job.class_id, job.class_id)
        return f'{thing}_{OPERATIONS[job.operation]}'

    def unsupported(self, job):
        """이 제어 방식에 없는 작업이면 사유를, 있으면 빈 문자열을 반환한다."""
        if self.missing:
            return ''  # 준비가 안 된 것과 지원하지 않는 것을 구분한다
        if job.operation == 'RECOVER':
            return ''
        task = self.programs.TASKS.get(self.task(job))
        return '' if task and (MODES[self.mode] == 1 or task[3]) else '지원하지 않는 동작입니다.'

    # 상태 ------------------------------------------------------------------

    def status(self):
        """마지막으로 읽은 장비 값과 자식이 알려 준 것으로 Status를 만든다. 기다리지 않는다."""
        if self.missing:
            return Status(code='ROBOT_NOT_READY', detail=self.missing)
        reading = self.devices.current()
        trip = self.trip
        if trip:
            detail = f'로봇 PC에서 Enter 확인을 기다립니다: {trip.waiting}' if trip.waiting else (
                f'{self.mode} 방식으로 {self.task(trip.job)} 실행 중')
            return Status(
                reading.alive, True, reading.safety, trip.hand,
                trip.job.object_id if trip.held and trip.checked else '',
                detail=' '.join(filter(None, (detail, reading.problem))))
        return self.rest(reading)

    def rest(self, reading):
        """로봇 프로그램이 돌지 않을 때의 Status를 만든다."""
        detail, code = reading.problem, 'OK'
        if reading.robot_state is not None and reading.safety != 'NORMAL':
            detail = f'로봇이 {STATES.get(reading.robot_state, "알 수 없는")} 상태입니다. {detail}'
        elif owner := lock_owner(self.lock):
            code, detail = 'ROBOT_NOT_READY', f'다른 로봇 프로그램이 실행 중입니다(프로세스 {owner}).'
        elif reading.robot_state == MOVING:
            code, detail = 'ROBOT_NOT_READY', '로봇이 움직이는 중입니다.'
        grip = self.grip(reading)
        if grip == 'OPEN':
            self.held_id = ''
        elif reading.grip and grip != 'CLOSED':
            detail = (f'{detail} 집게가 {reading.grip[2]} mm입니다. 잡은 것이 있으면 받치고 '
                      'scripts/gripper.py open으로 여세요.').strip()
        return Status(reading.robot_state is not None, reading.grip is not None, reading.safety,
                      grip, self.held_id, code=code, detail=detail.strip())

    def grip(self, reading):
        """RG2 값으로 그리퍼 상태 이름을 정한다. 비었는지 알 수 없는 폭이면 UNKNOWN이다."""
        if not reading.grip:
            return 'UNKNOWN'
        moving, grip, width = reading.grip
        if moving:
            return 'MOVING'
        if grip:
            return 'HOLDING'
        if width > OPEN_MM or self.opened is not None and abs(width - self.opened) <= 1:
            return 'OPEN'
        # 모드 1은 신호 없이 지우개를 잡으므로 덜 열린 집게가 빈손인지 알 수 없다
        return 'UNKNOWN' if self.mode == 'vision' or self.held_id else 'CLOSED'

    # 동작 ------------------------------------------------------------------

    def run(self, job, on_stage, canceled):
        """로봇 프로그램을 한 번 실행하고, 끝난 뒤 새로 읽은 장비 상태와 대조한 Result를 반환한다."""
        task, mode = self.task(job), MODES[self.mode]
        if reason := self.wrong_mode(task, mode):
            return Result('RETURN_MODE_MISMATCH', reason, stopped=True)
        if canceled():
            return Result('CANCELED', stopped=True)
        recovering = job.operation == 'RECOVER'
        self.trip = trip = Trip(job, 'UNKNOWN' if recovering else 'OPEN')
        self.devices.hold(True)
        try:
            self.follow(self.command(task, mode, job), trip, on_stage, canceled)
            if trip.placed and job.operation in ('FETCH_ITEM', 'RETURN_ITEM'):
                self.programs.remember(task, mode)
        finally:
            self.devices.hold(False)
            self.opened = trip.width
            if not recovering or trip.width is not None:  # 복구에서 열지 못했으면 들고 있던 물건을 잊지 않는다
                self.held_id = job.object_id if trip.held else ''
            reading = self.devices.settled()
            now = self.rest(reading)
            self.trip = None
        stopped = now.driver_connected and reading.robot_state != MOVING
        result = self.conclude(trip, now, canceled())
        self.log.info(f'{task} 모드 {mode} 종료 {trip.end} 놓은 폭 {trip.width} 장비 {reading}')
        return Result(*result, stopped=stopped)

    def wrong_mode(self, task, mode):
        """정리할 물건을 다른 방식으로 가져왔으면 이유를 반환한다. 놓는 자리가 방식마다 다르다.

        기록이 없으면 사람이 손으로 꺼낸 것이므로 카메라로 찾아보게 한다.
        """
        thing, _, way = task.partition('_')
        brought = self.programs.last_modes().get(thing) if way == 'return' else mode
        if brought in (None, mode):
            return ''
        names = {number: name for name, number in MODES.items()}
        return (f'{thing}: 지금은 {self.mode} 방식인데 {names.get(brought, brought)} 방식으로 가져왔습니다. '
                '놓은 자리가 달라 반납하지 않습니다.')

    def command(self, task, mode, job):
        """자식 프로세스의 명령을 만든다. 통로 번호 자리는 follow가 채운다."""
        head = [str(self.python), str(self.root / 'scripts/action_bridge.py')]
        auto = mode == 1 and not self.settings.get('ask', True)  # Enter 없이 이어서 움직인다
        if job.operation == 'WRITE':  # robot_mode.py의 write는 취소와 진행 보고가 없으므로 따로 만든 프로그램을 쓴다
            return head, [job.task_id, job.step_id, 'board_cycle.py', 'cycle', '--camera', self.settings['camera'],
                          *(['--auto'] if auto else []), '--', *job.lines]
        if job.operation == 'RECOVER':
            return head, [job.task_id, job.step_id, 'recover_home.py', 'run']
        _, program, *rest = self.programs.command(task, mode, auto=auto)
        return (head,
                [job.task_id, job.step_id, program, *rest, '--camera', self.settings['camera']])

    def follow(self, command, trip, on_stage, canceled):
        """자식을 켜고 끝날 때까지 진행 상황을 읽는다. 어떤 오류가 나도 자식이 끝나기 전에는 돌아가지 않는다."""
        (events, out), (orders, ask) = os.pipe(), os.pipe()
        head, tail = command
        try:
            self.child = subprocess.Popen([*head, str(out), str(orders), *tail], cwd=self.root,
                                          stdin=self.terminal, pass_fds=(out, orders))
        except OSError:
            os.close(events)
            os.close(ask)
            raise
        finally:
            os.close(out)
            os.close(orders)
        self.orders, told = os.fdopen(ask, 'w'), False
        try:
            with os.fdopen(events, 'rb', buffering=0) as stream:
                while True:
                    if self.closing:
                        self.release()
                    elif canceled() and not told:
                        told = True
                        self.tell('cancel')
                    if select.select([stream], [], [], 0.1)[0]:
                        if not (line := stream.readline()):
                            break
                        self.receive(json.loads(line), trip, on_stage)
        finally:
            self.release()
            self.child.wait()

    def tell(self, order):
        """자식에게 한 줄을 보낸다. 이미 끝났으면 넘어간다."""
        try:
            print(order, file=self.orders, flush=True)
        except (OSError, ValueError):
            pass

    def release(self):
        """자식에게 가는 통로를 닫는다. 자식은 서버가 끝난 것으로 보고 로봇을 멈춘다."""
        try:
            self.orders.close()
        except OSError:
            pass

    def receive(self, event, trip, on_stage):
        """자식이 보낸 한 줄을 Trip에 반영하고 단계를 알린다. 다른 작업의 것은 버린다."""
        job, kind = trip.job, event['kind']
        if (event['task_id'], event['step_id']) != (job.task_id, job.step_id):
            self.log.warning(f'다른 작업의 진행 상황을 버렸습니다: {event}')
        elif kind == 'stage':
            trip.began = True
            trip.wrote = trip.wrote or event['name'] == WRITING[-1]
            trip.homing = trip.homing or event['name'] == RECOVERING[-1]
            trip.left = trip.left or trip.placed and event['name'] == 'RETREATING'
            self.log.info(f'단계 {event["name"]}')
            on_stage(event['name'])
        elif kind == 'closing':
            trip.hand, trip.missing = 'MOVING', False
        elif kind == 'held':
            trip.held = trip.grasped = True
            trip.checked = event['checked']
            trip.hand = 'HOLDING' if trip.checked else 'UNKNOWN'
        elif kind == 'released':
            trip.placed, trip.width = event['placed'], event['width']
            trip.held = trip.width is None  # 벌어진 것을 확인하지 못했으면 아직 든 것으로 본다
            trip.hand = 'UNKNOWN' if trip.held else 'OPEN'
        elif kind == 'missing':
            trip.missing = True
        elif kind == 'in_place':
            trip.in_place = True
        elif kind == 'waiting':
            trip.waiting = event['text']
            if trip.waiting:
                self.log.info(f'Enter 확인을 기다립니다: {trip.waiting}')
        elif kind == 'why':
            trip.why = event['text']
        elif kind == 'end':
            trip.end = event
            trip.why = event['why'] or trip.why

    def conclude(self, trip, now, canceled):
        """자식이 알려 준 것과 마지막 장비 상태로 (코드, 설명)을 정한다. 장비 이상이 취소보다 먼저다."""
        end, why = trip.end, trip.why or '자세한 내용은 로봇 PC 화면을 확인하세요.'
        stopped = {'cancel': ('CANCELED', '물건을 들기 전에 멈췄습니다.'),
                   'eof': ('OPERATOR_STOPPED', '확인 입력이 끝나 멈췄습니다.'),
                   'operator': ('OPERATOR_STOPPED', '로봇 PC에서 작업자가 멈췄습니다.')
                   }.get(end.get('stop'))
        if not trip.began:
            return stopped or ('ROBOT_NOT_READY', (
                '다른 로봇 프로그램이 실행 중입니다.' if end.get('locked')
                else f'로봇 프로그램이 움직이기 전에 끝났습니다. {why}'))
        problem = now.problem()
        if problem and problem[0] in ('DRIVER_LOST', 'SAFETY_STOP', 'GRIP_UNCERTAIN'):
            return problem[0], f'{problem[1]} {trip.why}'.strip()
        if trip.job.operation == 'RECOVER' and trip.homing and end.get('code') == 0:
            return 'OK', '그리퍼 열림, 홈 도착과 정지를 확인했습니다.'
        if trip.placed and trip.left and end.get('code') == 0:
            proof = f'목표 자세 도달, 집게 {trip.width} mm로 열림, 이탈과 HOME 도착을 확인했습니다.'
            if trip.job.operation == 'WRITE' and not canceled:
                return ('OK', f'마카를 돌려놓았습니다. {proof} 쓴 글은 눈으로 확인하세요.') if trip.wrote else (
                    'ACTION_FAILED', f'답을 쓰지 않고 끝났습니다. {proof}')
            if not trip.checked:
                proof += ' 잡은 것은 파지 신호로 확인하지 못했으니 놓인 물건을 눈으로 확인하세요.'
            return ('CANCELED', f'놓은 뒤 취소했습니다. {proof}') if canceled else ('OK', proof)
        if trip.placed:
            return 'VERIFY_FAILED', f'물건을 놓은 뒤 끝까지 물러나지 못했습니다. {why}'
        if stopped:
            return stopped
        if trip.in_place and not trip.grasped:
            return IN_PLACE, why
        if trip.missing:
            return 'NOT_FOUND', f'물건을 찾거나 재지 못했습니다. {why}'
        if not end:
            return 'ACTION_FAILED', '로봇 프로그램이 결과를 알리지 못하고 끝났습니다.'
        return 'ACTION_FAILED' if trip.grasped else 'PLAN_FAILED', why

    def close(self):
        """서버를 끝낼 때 부른다. 도는 로봇 프로그램이 있으면 멈추고 끝날 때까지 기다린다."""
        self.closing = True
        if self.devices:
            self.devices.closed.set()
        if self.child:
            self.child.wait()
        if self.devices:
            self.devices.close()
