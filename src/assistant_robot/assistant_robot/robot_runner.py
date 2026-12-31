"""로봇 서버가 품목 하나를 옮기거나 판서할 때 쓰는 실행부. 모의 실행부와 실기 연결 지점을 담는다.

실행부는 mode, refuses_cancel, unsupported(job), status(), run(job, on_stage, canceled), close()를 제공한다.
run은 서버의 작업 스레드에서 한 번에 하나씩 불리며 동작이 끝날 때까지 돌아오지 않는다.
이 파일은 로봇, 그리퍼, 카메라 모듈을 불러오지 않는다.
"""
import time
from dataclasses import dataclass, replace

FAULTS = ('none', 'not_found', 'dropped', 'verify', 'grip_unknown', 'stop_unknown',
          'protective_stop', 'disconnect', 'refuse_cancel')
OPERATIONS = {'FETCH_ITEM': 'fetch', 'RETURN_ITEM': 'return', 'WRITE': 'write',
              'RECOVER': 'recover'}  # 액션의 동작 이름: 설정 이름. RECOVER는 품목과 제어 방식을 가리지 않는다
IN_PLACE = 'ALREADY_IN_PLACE'  # 결과 코드. 물건이 이미 목적지에 있어 옮기지 않았다
MARKER = 'board_marker'  # 판서하는 동안 들고 있는 것으로 알리는 ID
RECOVERING = ('RECOVER_OPEN', 'RECOVER_HOME')  # 복구의 피드백 단계. 그리퍼 열기, 홈 복귀
WRITING = ('WRITING', 'WRITING_ANSWER')  # 쓰는 중의 피드백 단계. 뒤엣것은 마지막 줄(답)을 쓰기 시작한 때다


@dataclass(frozen=True)
class Job:
    """검사를 통과한 목표 하나. 구역 이름은 액션의 값 그대로다."""

    operation: str
    class_id: str
    object_id: str
    source: str
    destination: str
    task_id: str = ''
    step_id: str = ''
    lines: tuple = ()  # 판서할 수식. WRITE에서만 쓴다


@dataclass(frozen=True)
class Status:
    """장비에서 읽은 현재 상태. 확인하지 못한 값은 UNKNOWN이나 False로 둔다."""

    driver_connected: bool = False
    gripper_connected: bool = False
    safety_state: str = 'UNKNOWN'
    gripper_state: str = 'UNKNOWN'
    held_object_id: str = ''
    motion_inhibited: bool = False
    code: str = 'OK'
    detail: str = ''

    def problem(self, recovering=False):
        """새 동작을 받을 수 없으면 (코드, 이유)를, 받을 수 있으면 None을 반환한다.

        recovering이면 그리퍼를 열러 가는 복구이므로 무엇을 들고 있는지는 보지 않는다.
        """
        checks = (
            (self.driver_connected, 'DRIVER_LOST', '로봇 연결을 확인하지 못했습니다.'),
            (self.gripper_connected, 'DRIVER_LOST', '그리퍼 연결을 확인하지 못했습니다.'),
            (self.safety_state == 'NORMAL', 'SAFETY_STOP',
             f'안전 상태가 {self.safety_state}입니다.'),
            (not self.motion_inhibited, 'MOTION_INHIBITED', '재시작이 차단돼 있습니다.'),
            (recovering or not self.held_object_id and self.gripper_state in ('OPEN', 'CLOSED'),
             'GRIP_UNCERTAIN', '그리퍼가 비어 있는지 확인하지 못했습니다.'),
            (self.code == 'OK', self.code, ''))
        return next(((code, f'{reason} {self.detail}'.strip())
                     for passed, code, reason in checks if not passed), None)


@dataclass(frozen=True)
class Result:
    """동작 하나의 최종 결과. stopped는 정지를 확인했을 때만 True로 둔다. 보유 상태는 Status에서 읽는다."""

    code: str
    detail: str = ''
    stopped: bool = False


class SimRunner:
    """장비 없이 동작 단계와 결과를 흉내 내는 실행부. 물건 위치를 기억한다."""

    def __init__(self, mode, items, settings):
        """mode는 제어 방식 이름, items는 품목별 구역, settings는 sim 설정이다."""
        if settings['fault'] not in FAULTS:
            raise ValueError(f'sim.fault는 {", ".join(FAULTS)} 중 하나여야 합니다.')
        self.mode, self.settings = mode, settings
        self.places = {name: item['home'] for name, item in items.items()}  # {품목: 현재 구역}
        self.jobs = []  # 실제로 시작한 작업
        self.now = Status(True, True, 'NORMAL', 'OPEN', detail=f'모의 로봇 · {mode}')

    @property
    def refuses_cancel(self):
        """취소 거절을 재현하는 중인지 반환한다."""
        return self.settings['fault'] == 'refuse_cancel'

    def unsupported(self, job):
        """이 제어 방식이 못 하는 동작이면 사유를, 할 수 있으면 빈 문자열을 반환한다."""
        kind = OPERATIONS[job.operation]
        if job.operation == 'RECOVER':
            return ''
        return '' if job.class_id in self.settings[self.mode].get(kind, ()) else '지원하지 않는 동작입니다.'

    def status(self):
        """모의 장비 상태를 반환한다."""
        return self.now

    def set(self, **changes):
        """모의 장비 상태의 일부를 바꾼다."""
        self.now = replace(self.now, **changes)

    def run(self, job, on_stage, canceled):
        """단계를 차례로 흉내 내고 Result를 반환한다. 든 뒤에 취소되면 목적지에 내려놓고 끝낸다."""
        result = self.act(job, on_stage, canceled)
        lost = result.code in ('DRIVER_LOST', 'STOP_UNCONFIRMED')
        return replace(result, stopped=not lost)

    def act(self, job, on_stage, canceled):
        """단계와 장비 상태를 바꿔 가며 종료 코드와 설명을 정한다. 판서는 쓰지 않으므로 PREVIEW_ONLY로 끝낸다."""
        self.jobs.append(job)
        writes = job.operation == 'WRITE'
        fault = self.settings['fault']
        if self.settings['fault_class'] not in ('', job.class_id):
            fault = 'none'

        def step(name):
            """단계 하나를 알리고 설정된 시간을 보낸 뒤 취소되지 않았는지 반환한다."""
            on_stage(name)
            time.sleep(self.settings['step_seconds'])
            return not canceled()
        if job.operation == 'RECOVER':
            for name in RECOVERING:
                if not step(name):
                    return Result('CANCELED')
                self.set(held_object_id='', gripper_state='OPEN')
            return Result('OK', '모의 복구입니다.')
        if not writes and not step('OBSERVING'):
            return Result('CANCELED')
        if fault == 'none' and job.class_id == 'eraser' and self.places['eraser'] == job.destination:
            return Result(IN_PLACE, '지우개가 이미 목적지에 있습니다.')  # 실제 로봇도 지우개만 알아본다
        if fault == 'not_found' or not writes and self.places[job.class_id] != job.source:
            return Result('NOT_FOUND', f'{job.source}에서 물건을 찾지 못했습니다.')
        if not step('GRASPING'):
            return Result('CANCELED')
        self.set(held_object_id=job.object_id, gripper_state='HOLDING')
        kept = step('MOVING')
        if fault == 'protective_stop':
            self.set(safety_state='PROTECTIVE_STOP')
            return Result('SAFETY_STOP', '보호 정지가 걸렸습니다.')
        if fault == 'disconnect':
            self.set(driver_connected=False, gripper_connected=False, gripper_state='UNKNOWN')
            return Result('DRIVER_LOST', '로봇 연결이 끊겼습니다.')
        if fault == 'grip_unknown':
            self.set(held_object_id='', gripper_state='UNKNOWN')
            return Result('GRIP_UNCERTAIN', '물건을 들고 있는지 확인하지 못했습니다.')
        for name in WRITING if writes else ():
            kept = kept and step(name)
        kept = step('PLACING') and kept
        if not writes:
            self.places[job.class_id] = job.destination
        self.set(held_object_id='', gripper_state='OPEN')
        if fault == 'stop_unknown':
            return Result('STOP_UNCONFIRMED', '로봇이 멈췄는지 확인하지 못했습니다.')
        if fault != 'dropped':
            kept = step('VERIFYING') and kept
        kept = step('RETREATING') and kept
        if fault == 'dropped':
            return Result('PLAN_FAILED', '옮기는 중 문제가 생겨 물건을 내려놓았습니다.')
        if fault == 'verify':
            return Result('VERIFY_FAILED', '물건이 놓였는지 확인하지 못했습니다.')
        if writes:
            return Result('PREVIEW_ONLY' if kept else 'CANCELED', '모의 판서입니다. 실제로 쓰지 않았습니다.')
        return Result('OK' if kept else 'CANCELED', '모의 동작입니다. 배치 근거도 모의 값입니다.')

    def close(self):
        """서버를 끝낼 때 부른다. 정리할 장비가 없다."""


def make_runner(robot_mode, control_mode, items, settings, node):
    """서버가 시작할 때 한 번 호출한다. 두 설정에 맞는 실행부 하나만 만들어 반환한다.

    settings는 robot_server.yaml에서 robot_mode와 이름이 같은 항목(sim 또는 real)이다.
    """
    if robot_mode == 'sim':
        return SimRunner(control_mode, items, settings)
    from .real_runner import RealRunner  # 모의 시험에서는 실기 코드를 불러오지 않는다
    return RealRunner(control_mode, settings, node)
