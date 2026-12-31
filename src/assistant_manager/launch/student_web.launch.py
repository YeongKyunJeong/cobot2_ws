"""학생 웹에 필요한 것(기록 DB, 웹 서버)을 한 번에 켠다. 로봇을 직접 움직이지 않는다.

mode:=real은 실제 로봇의 팀 통신에, mode:=sim은 이 PC의 모의 로봇에 연결한다.
관리자 앱은 웹 서버와 같은 PC에서만 접속된다. 웹만 다른 PC에서 켤 때는 여기에 operator:=true를 준다.
"""
from assistant_manager import start
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, LogInfo, OpaqueFunction


def open_web(context):
    """인자와 준비물을 확인한 뒤 띄울 구성을 반환한다."""
    mode = start.read_choice(context, 'mode', ('real', 'sim'))
    operator = start.read_choice(context, 'operator', ('true', 'false'))
    root = start.find_workspace()
    start.enter(root)
    start.refuse_running(start.WEB)
    if lost := [name for name in ('.env', '.venv/bin/python') if not (root / name).exists()]:
        raise RuntimeError(f'{", ".join(lost)}이(가) 없습니다. src/assistant_hmi/README.md의 "실행"을 먼저 하세요.')
    hmi = root / 'src/assistant_hmi'
    option = ' --book-test' if mode == 'sim' else ''
    actions = [*start.network(mode), LogInfo(msg=f'학생 웹({mode}): http://localhost:8000'),
               start.part(root, 'web', 'bash', '-c',
                          f'docker compose --env-file .env -f {hmi}/docker-compose.yml up -d'
                          f' && exec bash {hmi}/run_server.sh{option}')]
    if operator == 'true':
        actions.append(start.part(root, 'operator', 'bash', hmi / 'run_operator.sh', kind='app'))
    return actions


def generate_launch_description():
    """실행 인자와 학생 웹의 실행 구성을 반환한다."""
    return LaunchDescription([
        DeclareLaunchArgument('mode', default_value='real', description='real은 실제 로봇, sim은 모의 로봇'),
        DeclareLaunchArgument('operator', default_value='false',
                              description='관리자 앱도 켤지 여부. 웹만 다른 PC에서 켤 때 true'),
        OpaqueFunction(function=open_web)])
