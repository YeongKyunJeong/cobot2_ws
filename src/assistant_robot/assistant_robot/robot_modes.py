"""로봇 서버의 실행 환경(robot_mode)과 제어 방식(control_mode)을 노드를 띄우기 전에 검사한다.

입력은 launch 인자, robot_server.yaml, 환경변수다. ROS 통신과 장비를 사용하지 않는다.
"""
import os
from pathlib import Path

import yaml

ROBOT_MODES = ('off', 'sim', 'real')
CONTROL_MODES = ('vision', 'grasp')


def load_settings(folder):
    """launch가 시작할 때 호출한다. 설치된 share 폴더의 robot_server.yaml 값을 dict로 반환한다."""
    path = Path(folder) / 'config' / 'robot_server.yaml'
    return yaml.safe_load(path.read_text(encoding='utf-8'))['/**']['ros__parameters']


def check_control(control_mode):
    """제어 방식이 비었거나 모르는 값이면 ValueError로 알린다. 다른 값으로 바꾸지 않는다."""
    if control_mode not in CONTROL_MODES:
        raise ValueError(f'control_mode를 {" 또는 ".join(CONTROL_MODES)}로 지정하세요. '
                         f'받은 값: "{control_mode}"')


def choose_modes(robot_mode, control_mode, settings, environ=os.environ):
    """launch 인자를 검사해 사용할 제어 방식을 반환한다. off이면 빈 문자열이다.

    sim은 실제 로봇과 섞이지 않게 팀 도메인이 아니고 이 PC 안에서만 통신할 때만 허용한다.
    """
    if robot_mode not in ROBOT_MODES:
        raise ValueError(f'robot_mode는 {", ".join(ROBOT_MODES)} 중 하나여야 합니다. '
                         f'받은 값: "{robot_mode}"')
    if robot_mode == 'off':
        return ''
    control_mode = control_mode or settings['control_mode']
    check_control(control_mode)
    domain = environ.get('ROS_DOMAIN_ID', '') or '0'
    discovery = environ.get('ROS_AUTOMATIC_DISCOVERY_RANGE', '')
    if robot_mode == 'sim' and (
            int(domain) == settings['team_domain'] or discovery != 'LOCALHOST'):
        raise ValueError(
            f'sim은 실제 로봇과 분리해야 합니다. 지금은 ROS_DOMAIN_ID={domain}, '
            f'ROS_AUTOMATIC_DISCOVERY_RANGE={discovery or "(없음)"}입니다. 모든 시험 터미널에서 '
            'export ROS_DOMAIN_ID=77 ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST를 먼저 실행하세요.')
    return control_mode
