"""멈춘 작업(BLOCKED)을 관리자가 복구할 수 있는지와, 복구가 어디까지 됐는지를 알려 준다.

입력은 작업 상태와 장비 상태, 출력은 관리자 앱에 보일 조건 목록과 진행이다. 로봇에 명령하지 않는다.
조건은 팀 문서 04-2의 표를 따른다. 여기에 없는 이유로 버튼을 잠그지 않는다.
"""
# 복구 중인 작업의 stage. 팀 문서에 아직 이름이 없어 HMI가 제안한 값이며, 모의에서 먼저 쓴다.
OPENING, HOMING, RECOVERED = 'RECOVER_OPEN', 'RECOVER_HOME', 'RECOVERED'
STEPS = ((OPENING, '그리퍼 열기'), (HOMING, '홈 복귀'))
WARNING = ('그리퍼가 열리면 물체가 떨어질 수 있으며, 이어서 팔이 홈으로 이동합니다. 개방 공간과 복귀 경로를 '
           '확인하세요. 사람의 손이나 몸이 그리퍼 주변과 이동 범위 안에 없는 상태에서 실행하세요.')
SAFETY = {'NORMAL': '정상', 'PROTECTIVE_STOP': '보호 정지됨', 'EMERGENCY_STOP': '비상정지됨'}
UNKNOWN = '미확인'


def is_recovered(state):
    """복구 완료를 확인한 상태인지 반환한다. FAILED만으로는 복구됐다고 보지 않는다."""
    return state['phase'] == 'FAILED' and state.get('stage') == RECOVERED


def conditions(manager):
    """복구를 실행하기 전의 조건을 {name, value, ok} 목록으로 반환한다. 모두 ok여야 실행할 수 있다."""
    robot = manager.equipment['robot']
    heard, state = robot['driver_connected'], robot['state']
    moving = state in ('MOVING', 'WRITING')
    known = heard and state != 'UNKNOWN'
    rows = (
        ('요청 대상', '복구 진행 중' if manager.recovering else '보류 중인 이 작업', not manager.recovering),
        ('작업 관리자', *(('연결 안 됨', False) if not manager.connected else
                      ('연결됨', True) if manager.recovery_ready else ('복구 서비스 미연결', False))),
        ('이전 동작', '움직이는 중' if moving else '끝남' if known else UNKNOWN, known and not moving),
        ('로봇 연결', '연결됨' if heard else UNKNOWN, heard),
        ('그리퍼 연결', '연결됨' if robot['gripper_connected'] else UNKNOWN, robot['gripper_connected']),
        ('안전 정지', SAFETY.get(robot['safety_state'], UNKNOWN) if heard else UNKNOWN,
         heard and robot['safety_state'] == 'NORMAL'),
        ('제어부 동작', UNKNOWN if not heard else '차단됨' if robot['motion_inhibited'] else '가능',
         heard and not robot['motion_inhibited']))
    return [{'name': name, 'value': value, 'ok': bool(ok)} for name, value, ok in rows]


def recovery_view(state, manager):
    """관리자 앱에 보일 복구 상태를 반환한다. 보류나 복구 완료가 아니면 None이다."""
    done = is_recovered(state)
    if state['phase'] != 'BLOCKED' and not done:
        return None
    order, current = [name for name, _ in STEPS], state['stage']
    at = len(STEPS) if done else order.index(current) if current in order else -1
    rows = [] if done else conditions(manager)
    return {'done': done, 'running': manager.recovering and not done, 'warning': WARNING,
            'conditions': rows, 'ready': bool(rows) and all(row['ok'] for row in rows),
            'steps': [{'name': name, 'status': 'DONE' if index < at else
                       'ACTIVE' if index == at else 'WAITING'}
                      for index, (_, name) in enumerate(STEPS)],
            'robot_at': manager.robot_at.isoformat() if manager.robot_at else None}
