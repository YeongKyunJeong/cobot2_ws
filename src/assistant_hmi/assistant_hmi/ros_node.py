"""실행 옵션에 맞는 통신 설정을 정하고 ROS 2 노드를 연다.

student_topic.py와 ros_manager.py가 함께 쓰고, run_manager.sh는 이 파일을 직접 실행해 같은 설정을 받는다.
"""
import os
import shlex
import sys
from pathlib import Path

import yaml

CONFIG_DIR = Path(__file__).parents[1] / 'config'
# Fast DDS 전용 설정과 예전 탐색 옵션은 Cyclone DDS 실행에 전달하지 않는다.
UNSET_SETTINGS = ('ROS_DISCOVERY_SERVER', 'ROS_SUPER_CLIENT', 'ROS_LOCALHOST_ONLY',
                  'FASTDDS_BUILTIN_TRANSPORTS', 'FASTDDS_DEFAULT_PROFILES_FILE',
                  'FASTRTPS_DEFAULT_PROFILES_FILE')


def choose_options(options):
    """run_server.sh와 run_manager.sh의 옵션을 (작업 관리자와 연결할지, read_config에 줄 옵션)으로 바꾼다.

    옵션이 없으면 실제 로봇의 팀 통신에 연결한다. --mock과 --sim은 가짜 작업 관리자를, --test와 --book-test는
    이 PC에서 모의로 켠 팀의 작업 관리자를 쓴다.
    """
    options = set(options)
    fake, test = options & {'--mock', '--sim'}, options & {'--test', '--book-test'}
    if fake and test:
        raise SystemExit('--mock이나 --sim은 --test, --book-test와 함께 쓸 수 없습니다.')
    if '--manager' in options and '--team' not in options and not test:
        raise SystemExit('이제 옵션 없이 켜면 실제 로봇에 연결합니다. 전의 --manager처럼 시험하려면 --test를 쓰세요.')
    if fake or test:
        if '--team' in options:
            raise SystemExit('--team은 실제 로봇의 통신이라 모의 실행과 함께 쓸 수 없습니다.')
        return not fake, options
    return True, options | {'--team', '--network'}


def read_config(options):
    """--team은 도메인과 기록의 실행 방식, --network는 탐색 범위, --book-test는 로봇 상태를 받을 곳을 바꾼다."""
    config = yaml.safe_load((CONFIG_DIR / 'ros.yaml').read_text(encoding='utf-8'))
    if '--team' in options:
        config['domain_id'] = config['team_domain_id']
    config['network'] = '--network' in options
    config['manager']['record_mode'] = 'REAL' if '--team' in options else 'MOCK'
    if '--book-test' in options:
        if '--team' in options:
            raise SystemExit('--book-test는 모의 로봇을 보는 시험이라 --team과 함께 쓸 수 없습니다.')
        config['manager']['robot_topic'] = config['manager']['test_robot_topic']
    return config


def ros_environment(config=None):
    """HMI와 작업 관리자가 공유하는 Cyclone DDS 환경. None인 항목은 시작 전에 지운다."""
    network = config is not None and config['network']
    values = dict.fromkeys(UNSET_SETTINGS)
    values['RMW_IMPLEMENTATION'] = 'rmw_cyclonedds_cpp'
    values['ROS_AUTOMATIC_DISCOVERY_RANGE'] = 'SUBNET' if network else 'LOCALHOST'
    if config is not None:
        values['ROS_DOMAIN_ID'] = str(config['domain_id'])
    if not network:
        # 로컬 시험에서만 터미널에 남은 외부 피어와 사용자 XML을 무시한다.
        values['ROS_STATIC_PEERS'] = None
        values['CYCLONEDDS_URI'] = None
    return values


def open_node(name, config=None):
    """노드를 만들어 반환한다. config가 없으면 이 PC 안에서 터미널의 ROS_DOMAIN_ID를 쓴다."""
    for key, value in ros_environment(config).items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
    try:
        import rclpy
    except ImportError as error:
        raise SystemExit('ROS 2를 찾을 수 없습니다. /opt/ros/jazzy/setup.bash를 먼저 '
                         '적용하세요.') from error
    context = rclpy.Context()
    # Ctrl+C는 웹 서버가 처리하므로 rclpy가 가로채지 않게 한다.
    rclpy.init(context=context, signal_handler_options=rclpy.SignalHandlerOptions.NO)
    return rclpy.create_node(name, context=context)


def latest_only(depth=1):
    """나중에 켜져도 마지막 값을 받는 통신 설정을 반환한다. 팀 문서의 상태 토픽과 같다."""
    from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
    return QoSProfile(depth=depth, reliability=ReliabilityPolicy.RELIABLE,
                      durability=DurabilityPolicy.TRANSIENT_LOCAL)


if __name__ == '__main__':
    for key, value in ros_environment(read_config(choose_options(sys.argv[1:])[1])).items():
        print(f'unset {key}' if value is None else f'export {key}={shlex.quote(value)}')
