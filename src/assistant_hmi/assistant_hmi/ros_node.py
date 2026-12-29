"""ROS 2 노드를 연다. 기본은 이 PC 안에서만 통신하고, --network를 붙였을 때만 다른 PC와도 통신한다.

student_topic.py와 ros_manager.py가 함께 쓰고, run_manager.sh는 이 파일을 직접 실행해 같은 설정을 받는다.
--network는 터미널에 설정된 공유 Discovery 서버(ROS_DISCOVERY_SERVER)로 상대를 찾는다.
"""
import ipaddress
import os
import shlex
import sys
from pathlib import Path

import yaml

CONFIG_DIR = Path(__file__).parents[1] / 'config'
LOCAL_PROFILE = CONFIG_DIR / 'ros_local.xml'
# 통신 상대를 바꿀 수 있는 ROS 환경변수. 여기서 다시 정하지 않은 것은 터미널에 설정돼 있어도 지운다.
NETWORK_SETTINGS = ('ROS_DISCOVERY_SERVER', 'ROS_SUPER_CLIENT', 'ROS_STATIC_PEERS',
                    'ROS_LOCALHOST_ONLY', 'FASTDDS_BUILTIN_TRANSPORTS',
                    'FASTDDS_DEFAULT_PROFILES_FILE', 'FASTRTPS_DEFAULT_PROFILES_FILE',
                    'CYCLONEDDS_URI')


def read_config(options):
    """config/ros.yaml을 읽고 실행 옵션을 반영한다.

    --team은 팀 도메인을 쓴다. --network는 터미널의 공유 Discovery 서버로 다른 PC와도 통신한다.
    """
    config = yaml.safe_load((CONFIG_DIR / 'ros.yaml').read_text(encoding='utf-8'))
    if '--team' in options:
        config['domain_id'] = config['team_domain_id']
    config['server'] = ''
    if '--network' in options:
        config['server'] = os.environ.get('ROS_DISCOVERY_SERVER', '')
        addresses = [item for item in config['server'].split(';') if item]
        if not addresses:
            raise SystemExit('공유 서버의 주소가 없습니다. ds_on처럼 ROS_DISCOVERY_SERVER를 설정하는 '
                             '명령을 먼저 실행하세요.')
        for address in addresses:
            _require_private(address.rsplit(':', 1)[0])
    return config


def _require_private(text):
    """같은 네트워크의 IP 주소인지 확인한다. 잘못 적었으면 이유를 알리고 끝낸다."""
    try:
        address = ipaddress.IPv4Address(text)
    except ValueError as error:
        raise SystemExit(f'공유 서버 주소 {text}은(는) IP 주소가 아닙니다.') from error
    if not address.is_private or address.is_unspecified:
        raise SystemExit(f'공유 서버 주소 {text}은(는) 같은 네트워크의 주소가 아니라 연결하지 않습니다.')


def ros_environment(config=None):
    """노드를 켜기 전에 정할 환경변수를 반환한다. 값이 None이면 지워야 한다.

    config가 없거나 server가 비어 있으면 이 PC 안으로 묶는다.
    """
    values = {**dict.fromkeys(NETWORK_SETTINGS), 'RMW_IMPLEMENTATION': 'rmw_fastrtps_cpp'}
    if config:
        values['ROS_DOMAIN_ID'] = str(config['domain_id'])
    if config and config['server']:
        return {**values, 'ROS_AUTOMATIC_DISCOVERY_RANGE': 'SUBNET',
                'ROS_DISCOVERY_SERVER': config['server']}
    # 이 PC 안에서 통신하는 방법은 Fast DDS 설정 파일이 정한다.
    return {**values, 'ROS_AUTOMATIC_DISCOVERY_RANGE': 'SYSTEM_DEFAULT',
            'FASTRTPS_DEFAULT_PROFILES_FILE': str(LOCAL_PROFILE)}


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
    for key, value in ros_environment(read_config(sys.argv[1:])).items():
        print(f'unset {key}' if value is None else f'export {key}={shlex.quote(value)}')
