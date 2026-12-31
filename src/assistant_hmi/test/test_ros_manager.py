"""팀의 작업 관리자를 모의로 켜고 실제 ROS 2 통신으로 요청·확인·취소·재시작을 시험한다.

시험용 도메인을 쓰며, 로봇과 카메라는 쓰지 않는다. 팀 패키지를 빌드하지
않았거나 install/setup.bash를 적용하지 않았으면 건너뛴다.
"""
import math
import os
import signal
import subprocess
import time
from contextlib import contextmanager
from functools import partial
from pathlib import Path
from threading import Thread

import pytest
from fastapi.testclient import TestClient

from assistant_hmi.messages import item_names
from assistant_hmi.mock_manager import STATE_FIELDS
from assistant_hmi.operator_pages import ai_tile
from assistant_hmi.operator_view import operator_view
from assistant_hmi.recovery import conditions
from assistant_hmi.ros_manager import RosTaskManager, to_dict
from assistant_hmi.ros_node import choose_options, latest_only, open_node, read_config, ros_environment
from assistant_hmi.server import create_app, load_yaml
from helpers import KEY, OPERATOR, SOCKET, ask, login, reply, wait

messages = pytest.importorskip('assistant_interfaces.msg')
RUN = Path(__file__).parents[1] / 'run_manager.sh'


@contextmanager
def team_manager(*options):
    """팀의 작업 관리자를 모의로 켜고 블록이 끝나면 끈다."""
    process = subprocess.Popen([RUN, *options], start_new_session=True,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        yield process
    finally:
        process.send_signal(signal.SIGINT)
        try:
            process.wait(15)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()


@contextmanager
def backend(store, course, *options):
    """팀의 작업 관리자와 연결하는 백엔드를 켠다."""
    config = {**load_yaml('server.yaml'), 'save_retry_seconds': 0.02}
    app = create_app(store, config, load_yaml('mock.yaml'), KEY, *course,
                     ros_manager=RosTaskManager(read_config(options)))
    with TestClient(app, base_url='http://localhost') as client:
        yield client


def until(condition):
    """조건이 참이 될 때까지 기다린다."""
    end = time.monotonic() + 15
    while not condition():
        assert time.monotonic() < end, '기대한 상태가 되지 않음'
        time.sleep(0.02)


def connect_team(client):
    """작업 관리자와 연결될 때까지 기다린다."""
    until(lambda: client.app.state.service.manager.connected)


def test_same_fields_as_team_message():
    """가짜 작업 관리자가 만드는 상태와 팀 메시지의 항목 이름이 같다."""
    state = to_dict(messages.TaskState(choices=[messages.Choice(choice_id='1', label='1번')],
                                       grades=[messages.GradeResult(hint='힌트')]))
    assert set(state) == {*STATE_FIELDS, 'stamp'}
    assert state['choices'] == [{'choice_id': '1', 'label': '1번'}]
    assert state['grades'][0]['hint'] == '힌트' and state['stamp'].tzinfo


def test_solve_with_team_manager(env, course):
    """풀이 요청이 팀의 작업 관리자를 거쳐 화면과 DB까지 이어지고, 거절과 음성 요청도 맞게 처리된다."""
    _, store, prefix = env
    with team_manager('--test'), backend(store, course) as client:
        login(client, prefix + 'a')
        connect_team(client)
        with client.websocket_connect(SOCKET) as socket:
            assert socket.receive_json()['phase'] == 'IDLE'
            first = ask(client, request_id=prefix + 'r').json()
            assert ask(client, request_id=prefix + 'r').json() == first        # 두 번 눌러도 작업은 하나다.
            assert ask(client).json()['detail']['code'] == 'BUSY'
            view = wait(client, 'WAITING_USER')
            assert view['prompt']['choices'][0]['choice_id'] == 'confirm' and view['answer'] == ''
            url, prompt = f"/api/tasks/{first['task_id']}/answer", view['prompt']['prompt_id']
            wrong = client.post(url, json={'prompt_id': prompt, 'choice_id': 'x'})
            assert wrong.json()['detail']['code'] == 'INVALID_CHOICE'
            reply(client, 'confirm')
            old = client.post(url, json={'prompt_id': prompt, 'choice_id': 'confirm'})
            assert old.json()['detail']['code'] == 'STALE_PROMPT'
            view = wait(client, 'PREVIEWED', storage='SAVED')
            assert '미리 확인했어요' in view['message']
            assert view['answer'] == 'x=4' and view['page'] == '12' and not view['can_cancel']
            pushed = []
            while not pushed or not pushed[-1]['finished']:
                pushed.append(socket.receive_json())
        row, = client.get('/api/history').json()
        assert (row['task_id'], row['phase'], row['mode']) == (first['task_id'], 'PREVIEWED', 'MOCK')
        task = store.get_task(first['task_id'])
        assert task['source'] == 'TEXT'
        count = len(task['events'])

        ask(client, '4번 문제 풀이를 써 줘')
        reply(client, 'confirm')
        view = wait(client, 'FAILED', storage='SAVED')
        assert '확인하지 못했어요' in view['message'] and view['answer'] == ''

        ask(client, '다 풀었어요')
        until(lambda: client.get('/api/current').json()['intent'] == 'GRADE')
        view = wait(client, 'FAILED', storage='SAVED')
        assert '아직 할 수 없는' in view['message'] and view['grades'] == []

        task = client.post('/api/mock/voice', json={'text': '이 문제 풀어 줘'}).json()['task_id']
        until(lambda: client.get('/api/current').json()['task_id'] == task)
        wait(client, 'WAITING_USER', storage='SAVED')
        assert store.get_task(task)['source'] == 'VOICE'
        assert client.post(f'/api/tasks/{task}/cancel').status_code == 202
        wait(client, 'CANCELED', storage='SAVED')
        # 1초마다 다시 오는 같은 상태는 이력을 늘리지 않는다.
        assert len(store.get_task(first['task_id'])['events']) == count
        assert client.post('/api/mock/scenario', json={'name': 'ASK'}).status_code == 409


def see_cloud(client, node, driver, ask_camera):
    """깊이를 보내면 점들로 받을 수 있는지, 장비 버튼이 남이 켠 연결을 끄지 않는지 확인한다."""
    import numpy as np
    from rclpy.qos import qos_profile_sensor_data
    from sensor_msgs.msg import CameraInfo, Image, JointState
    names = [f'joint_{number}' for number in range(1, 7)]
    depth = node.create_publisher(Image, '/camera/camera/aligned_depth_to_color/image_raw', qos_profile_sensor_data)
    lens = node.create_publisher(CameraInfo, '/camera/camera/color/camera_info', qos_profile_sensor_data)
    image = Image(height=72, width=128, encoding='16UC1', step=256, data=np.full((72, 128), 400, '<u2').tobytes())

    def seen():
        """깊이, 렌즈, 관절을 한 번 보내고 점들이 오는지 반환한다."""
        lens.publish(CameraInfo(k=[91.0, 0.0, 64.0, 0.0, 91.0, 36.0, 0.0, 0.0, 1.0]))
        driver.publish(JointState(name=names, position=[0.0, 0.0, math.pi / 2, 0.0, math.pi / 2, 0.0]))
        # 그리퍼까지 묶은 값은 0일 수 있어 로봇 자세로 쓰지 않는다.
        driver.publish(JointState(name=[*names, 'rg2_finger_joint'], position=[0.0] * 7))
        depth.publish(image)
        view = ask_camera('/api/operator/motion/view?data=gap&cloud=true').json()
        return view.get('cloud') and view['joints'] and round(view['joints'][2]) == 90
    until(seen)
    points = ask_camera('/api/operator/motion/cloud')
    assert points.status_code == 200 and len(points.content) > 90 and len(points.content) % 9 == 0
    until(lambda: client.get('/api/current').json()['devices']['items']['camera']['state'] == 'ON')
    assert '켠 곳에서' in client.post('/api/devices/camera', json={'on': False}).json()['detail']
    assert client.get('/api/current').json()['devices']['items']['robot']['state'] == 'OFF'


def test_items_with_team_manager(env, course):
    """책, 펜과 지우개, 정리를 이어서 요청하면 요청한 물건만 보이고 한 세션으로 중복 없이 저장된다."""
    _, store, prefix = env
    with team_manager('--book-test'), backend(store, course, '--book-test') as client:
        login(client, prefix + 'a')
        connect_team(client)
        until(lambda: client.app.state.service.manager.equipment['robot']['driver_connected'])
        manager = client.app.state.service.manager        # 교재 시험용 실행에는 복구 서비스가 없다.
        assert [row['value'] for row in conditions(manager) if not row['ok']] == ['복구 서비스 미연결']
        with client.websocket_connect(SOCKET + '/operator', headers=OPERATOR) as socket:     # 받은 시각이 든 장비 상태도 보낼 수 있다.
            assert socket.receive_json()['equipment']['robot']['driver_connected']
        # AI 담당의 음성 노드가 보내는 상태는 지금 접속한 학생의 화면에 바로 보인다.
        voice = open_node('test_voice', read_config(()))
        sender = voice.create_publisher(messages.InputState, '/assistant/input/state', latest_only())
        sender.publish(messages.InputState(state='LISTENING', code='OK'))
        until(lambda: client.get('/api/current').json()['voice'] == {'state': 'LISTENING', 'code': 'OK'})
        from action_msgs.msg import GoalStatus, GoalStatusArray
        speaker = voice.create_publisher(GoalStatusArray, '/assistant/ai/speak/_action/status', latest_only())
        for status, state in ((2, 'SPEAKING'), (4, 'LISTENING')):            # 말하는 동안에는 마이크가 꺼진다.
            speaker.publish(GoalStatusArray(status_list=[GoalStatus(status=status)]))
            sender.publish(messages.InputState(state='LISTENING', code='OK'))
            until(lambda: (client.get('/api/current').json()['voice'] or {}).get('state') == state)
        until(lambda: client.get('/api/current').json()['voice'] is None)    # 끊기면 듣는 척하지 않는다.
        # ROS는 통신 설정을 처음 부를 때 정하므로 open_node 다음에 불러온다.
        from rclpy.qos import qos_profile_sensor_data
        from sensor_msgs.msg import CompressedImage
        url, ask_camera = '/api/operator/camera', partial(client.get, headers=OPERATOR)
        assert ask_camera(url).status_code == 503 and client.get(url).status_code == 401
        lens = voice.create_publisher(
            CompressedImage, '/camera/camera/color/image_raw/compressed', qos_profile_sensor_data)

        def filmed():
            """영상을 한 장 보내고 관리자 앱이 받을 수 있는지 반환한다."""
            lens.publish(CompressedImage(format='jpeg', data=b'picture'))
            return ask_camera(url).status_code == 200
        until(filmed)
        assert ask_camera(url).content == b'picture'
        until(lambda: 'camera' not in manager.sensors.links)       # 화면을 닫으면 구독을 끝낸다.
        assert lens.get_subscription_count() == 0
        from sensor_msgs.msg import JointState
        look = partial(ask_camera, '/api/operator/motion/view?data=angle')
        assert look().json()['source'] == 'NONE'             # 드라이버가 없으면 로봇 자세를 지어내지 않는다.
        driver = voice.create_publisher(JointState, '/dsr01/joint_states', qos_profile_sensor_data)

        def posed():
            """섞인 순서로 관절 각도를 보내고 관리자 앱이 받을 수 있는지 반환한다."""
            driver.publish(JointState(name=[f'joint_{number}' for number in (2, 1, 3, 4, 5, 6)],
                                      position=[0.0, math.pi / 2, 0.0, 0.0, 0.0, 0.0]))
            return look().json()['source'] == 'ROS'
        until(posed)
        assert look().json()['joints'] == [90, 0, 0, 0, 0, 0] and look().json()['width'] is None
        until(lambda: not manager.sensors.links)
        see_cloud(client, voice, driver, ask_camera)
        voice.destroy_node()
        voice.context.try_shutdown()
        rows = []
        for text, intent, items in (
                ('수학책 주세요', 'FETCH', ['math_book']), ('펜과 지우개 주세요', 'FETCH', ['pen', 'eraser']),
                ('정리해 주세요', 'CLEANUP', ['math_book', 'pen', 'eraser'])):
            task = ask(client, text).json()['task_id']
            names, end = set(), time.monotonic() + 40
            while (view := client.get('/api/current').json())['task_id'] != task or not view['finished']:
                assert time.monotonic() < end, view
                if view['task_id'] == task:
                    names |= {item['name'] for item in view['items']}
                time.sleep(0.02)
            view = wait(client, 'SUCCEEDED', storage='SAVED')
            assert names <= set(item_names(items))       # 요청하지 않은 물건은 한 번도 보이지 않는다.
            assert view['items'] == [{'name': name, 'status': 'DONE'} for name in item_names(items)]
            rows.append(store.get_task(task))
            assert (rows[-1]['intent'], rows[-1]['completed_ids'], rows[-1]['mode']) == (
                intent, items, 'MOCK')
        assert len({row['session_id'] for row in rows}) == 1
        counts = [len(row['events']) for row in rows]
        time.sleep(1.5)                                   # 같은 상태가 다시 와도 이력은 늘지 않는다.
        assert [len(store.get_task(row['task_id'])['events']) for row in rows] == counts
        ask(client, '정리해 주세요')
        until(lambda: client.get('/api/current').json()['task_id'] != rows[-1]['task_id'])
        assert '정리할 것이 없어요' in wait(client, 'FAILED')['message']


@contextmanager
def running(*command):
    """팀의 프로그램을 켜고 블록이 끝나면 끈다."""
    process = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    try:
        yield
    finally:
        os.killpg(process.pid, signal.SIGINT)
        try:
            process.wait(10)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()


def test_recover_with_team_robot(env, course):
    """팀의 모의 로봇이 물건을 쥔 채 멈추면 관리자 앱의 복구 버튼으로 풀리고, 처음 원인이 이력에 남는다."""
    from ament_index_python.packages import PackageNotFoundError, get_package_share_directory
    try:
        manager_config, robot_config = (get_package_share_directory(f'assistant_{name}') + f'/config/{file}.yaml' for name, file in (
            ('manager', 'manager'), ('robot', 'robot_server')))
    except PackageNotFoundError:
        pytest.skip('팀의 작업 관리자나 로봇 패키지를 빌드하지 않았다')
    node = open_node('fake_interpret', read_config([]))
    from rclpy.action import ActionServer
    from rclpy.executors import SingleThreadedExecutor
    kind = pytest.importorskip('assistant_interfaces.action').InterpretRequest

    def interpret(handle):
        """AI 대신 펜을 가져다 달라는 뜻으로 답한다."""
        handle.succeed()
        return kind.Result(intent='FETCH', class_ids=['pen'], code='OK')
    server = ActionServer(node, kind, '/assistant/ai/interpret', interpret)
    executor = SingleThreadedExecutor(context=node.context)
    executor.add_node(node)
    Thread(target=executor.spin, daemon=True).start()
    _, store, prefix = env
    base = ('-r', '__ns:=/assistant', '--params-file')
    off = [word for name in ('mock', 'hybrid', 'speak', 'book_test') for word in ('-p', f'use_{name}:=false')]
    try:
        with running('ros2', 'run', 'assistant_robot', 'robot_server', '--ros-args', *base, robot_config,
                     '-p', 'robot_mode:=sim', '-p', 'control_mode:=vision', '-p', 'sim.fault:=grip_unknown'), \
                running('ros2', 'run', 'assistant_manager', 'task_manager', '--ros-args', *base, manager_config,
                        '-p', 'robot_mode:=sim', *off), \
                backend(store, course, '--book-test') as client:
            connect_team(client)
            login(client, prefix + 'a')
            manager = client.app.state.service.manager
            until(lambda: manager.equipment['robot']['driver_connected'])
            task = ask(client, '펜 주세요').json()['task_id']
            assert '가까이 가지 말고' in wait(client, 'BLOCKED')['message']
            until(lambda: all(row['ok'] for row in conditions(manager)))
            url = f'/api/operator/tasks/{task}/recover'
            assert client.post(url, headers=OPERATOR).status_code == 202
            assert client.post(url, headers=OPERATOR).status_code == 409        # 복구 중에는 또 보내지 않는다.
            view = wait(client, 'FAILED', storage='SAVED')
            assert '다시 준비됐어요' in view['message'] and not view['desk_busy'] and view['blocked'] is None
            assert operator_view(client.app.state.service)['task']['recovery']['done'] and not manager.recovering
            events = store.get_task(task)['events']
            stages = list(dict.fromkeys(event['stage'] for event in events))
            assert stages[-3:] == ['RECOVER_OPEN', 'RECOVER_HOME', 'RECOVERED']
            assert events[-1]['code'] == 'GRIP_UNCERTAIN'
    finally:
        server.destroy()
        executor.shutdown()
        node.destroy_node()
        node.context.try_shutdown()


def test_restarts_keep_the_owner(env, course):
    """백엔드를 다시 켜면 하던 작업을 이어받고, 작업 관리자가 꺼졌다 켜지면 결과를 모른다고 알린다."""
    _, store, prefix = env
    with team_manager('--test') as process:
        with backend(store, course) as client:
            login(client, prefix + 'a')
            connect_team(client)
            task = ask(client).json()['task_id']
            session = wait(client, 'WAITING_USER', storage='SAVED')['session_id']
        with backend(store, course) as client:
            connect_team(client)
            until(lambda: client.app.state.service.state)
            login(client, prefix + 'b')
            view = client.get('/api/current').json()
            assert view['task_id'] is None and view['desk_busy']       # 다른 학생에게는 보이지 않는다.
            login(client, prefix + 'a')
            view = wait(client, 'WAITING_USER')
            assert (view['task_id'], view['session_id']) == (task, session)
            process.send_signal(signal.SIGINT)
            until(lambda: '연결하고 있어요' in client.get('/api/current').json()['notice'])
            view = client.get('/api/current').json()
            assert view['desk_busy'] and not view['can_cancel']
            assert ask(client).status_code == 503
            process.wait(15)
            with team_manager('--test'):
                connect_team(client)
                view = wait(client, 'FAILED', storage='SAVED')
                assert view['task_id'] == task and '알 수 없어요' in view['message']
                assert not view['desk_busy'] and view['notice'] == ''
                ask(client)
                reply(client, 'confirm')
                assert wait(client, 'PREVIEWED')['task_id'] != task


def test_operator_never_pretends(env, course):
    """로봇 상태를 받기 전에는 모름으로 보이고, 조작과 긴급 정지는 됐다고 하지 않는다."""
    _, store, prefix = env
    with team_manager('--test'), backend(store, course) as client:
        connect_team(client)
        login(client, prefix + 'a')
        task = ask(client).json()['task_id']
        wait(client, 'WAITING_USER')
        with client.websocket_connect('ws://localhost/ws/operator', headers=OPERATOR) as socket:
            view = socket.receive_json()
        assert view['equipment']['robot']['driver_connected'] is False
        assert view['equipment']['ai']['camera_ready'] is None and not view['manual']['available']
        for path, body in (('manual', {'on': True}), ('unlock', None), ('gripper', {'on': True})):
            assert client.post('/api/operator/robot/' + path, json=body,
                               headers=OPERATOR).status_code == 409
        stop = client.post('/api/operator/robot/stop', headers=OPERATOR)
        assert stop.status_code == 409 and '비상정지' in stop.json()['detail']
        assert wait(client, 'CANCELED')['task_id'] == task       # 작업 취소는 함께 요청한다.


@pytest.mark.parametrize('options, domain, discovery', [
    ([], '52', 'LOCALHOST'),
    (['--team'], '50', 'LOCALHOST'),
    (['--network'], '52', 'SUBNET'),
    (['--team', '--network'], '50', 'SUBNET'),
])
def test_cyclone_environment(options, domain, discovery, monkeypatch):
    """도메인과 탐색 범위는 독립적이며 외부 피어 설정은 네트워크 모드에서만 유지한다."""
    monkeypatch.setenv('ROS_DISCOVERY_SERVER', '192.0.2.1:11811')
    monkeypatch.setenv('ROS_STATIC_PEERS', '192.0.2.2')
    monkeypatch.setenv('CYCLONEDDS_URI', 'file:///tmp/team.xml')
    values = ros_environment(read_config(options))
    assert values['RMW_IMPLEMENTATION'] == 'rmw_cyclonedds_cpp'
    assert values['ROS_DOMAIN_ID'] == domain
    assert values['ROS_AUTOMATIC_DISCOVERY_RANGE'] == discovery
    assert values['ROS_DISCOVERY_SERVER'] is None
    assert values['FASTRTPS_DEFAULT_PROFILES_FILE'] is None
    for key in ('ROS_STATIC_PEERS', 'CYCLONEDDS_URI'):
        assert values.get(key, os.environ[key]) == (os.environ[key] if '--network' in options else None)


def test_network_without_discovery_server(env, course, monkeypatch):
    """공유 서버 없이 --network로 연결한다. 시험용 트래픽은 루프백에만 보낸다."""
    _, store, prefix = env
    monkeypatch.delenv('ROS_DISCOVERY_SERVER', raising=False)
    monkeypatch.setenv('ROS_STATIC_PEERS', '127.0.0.1')
    monkeypatch.setenv('CYCLONEDDS_URI', '<CycloneDDS><Domain><General><Interfaces>'
                       '<NetworkInterface name="lo"/></Interfaces></General></Domain></CycloneDDS>')
    with team_manager('--test', '--network'), backend(store, course, '--network') as client:
        login(client, prefix + 'a')
        connect_team(client)
        ask(client)
        reply(client, 'confirm')
        assert wait(client, 'PREVIEWED')['answer'] == 'x=4'


def test_real_is_default():
    """옵션이 없으면 실제 로봇의 통신과 기록을, 모의 옵션은 이 PC 안의 시험용 통신을 쓴다. 섞으면 켜지 않는다."""
    use_team, options = choose_options([])
    config = read_config(options)
    assert use_team and (config['domain_id'], config['network'], config['manager']['record_mode']) == (50, True, 'REAL')
    assert choose_options(['--manager', '--team', '--network']) == (True, {'--manager', '--team', '--network'})
    for option, team in (('--mock', False), ('--sim', False), ('--test', True), ('--book-test', True)):
        use_team, options = choose_options([option])
        config = read_config(options)
        assert use_team == team
        assert (config['domain_id'], config['network'], config['manager']['record_mode']) == (52, False, 'MOCK')
    for wrong in (['--mock', '--test'], ['--mock', '--team'], ['--book-test', '--team'], ['--manager']):
        with pytest.raises(SystemExit):
            choose_options(wrong)


def test_manager_script_is_real_by_default(tmp_path):
    """run_manager.sh는 옵션이 없으면 실제 로봇용을, --test면 모의를 켠다. 실행할 명령만 확인하고 켜지는 않는다."""
    fake = tmp_path / 'ros2'
    fake.write_text('#!/bin/sh\necho "$ROS_DOMAIN_ID $ROS_AUTOMATIC_DISCOVERY_RANGE $@"\n')
    fake.chmod(0o755)
    # setup.bash가 PATH 앞에 ROS를 더하므로 함수로 바꿔 넣는다.
    (tmp_path / 'env').write_text(f'exec() {{ shift; "{fake}" "$@"; exit; }}\npgrep() {{ return 1; }}\n')

    def command(*options):
        """그 옵션으로 켤 때의 도메인과 명령을 반환한다."""
        done = subprocess.run([RUN, *options], env={**os.environ, 'BASH_ENV': str(tmp_path / 'env')},
                              capture_output=True, text=True, timeout=30)
        return done.stdout.strip()
    real = command('grade:=false')
    assert real.startswith('50 SUBNET launch assistant_manager voice_robot.launch.py robot_mode:=real')
    assert real.endswith('grade:=false')
    assert command('--test') == '52 LOCALHOST launch assistant_manager manager.launch.py mock:=true'
    assert command('--book-test').endswith('mock:=true book_test:=true')
    assert command('--test', 'hybrid:=true').endswith('manager.launch.py hybrid:=true')


def test_ai_parts_have_their_own_state(store, course):
    """AI 기능 여섯 개를 따로 받는다. 오지 않은 기능은 꺼짐이고, 카메라 준비는 camera 토픽만 따른다."""
    node = open_node('fake_ai', read_config([]))
    try:
        with backend(store, course) as client:
            manager = client.app.state.service.manager
            assert manager.equipment['ai'] == {'state': 'UNKNOWN', 'camera_ready': None, 'parts': {}}
            out = {part: node.create_publisher(messages.AiState, f'/assistant/ai/state/{part}', latest_only())
                   for part in ('interpret', 'camera', 'grade')}
            out['interpret'].publish(messages.AiState(state='READY', camera_ready=False))
            out['camera'].publish(messages.AiState(state='READY', camera_ready=True))
            out['grade'].publish(messages.AiState(state='ERROR', code='MODEL_MISSING', detail='모델 없음'))
            until(lambda: sum(part['state'] != 'OFFLINE' for part in manager.equipment['ai']['parts'].values()) == 3)
            ai = manager.equipment['ai']
            assert ai['camera_ready'] is True and ai['parts']['solve']['state'] == 'OFFLINE'
            assert ai['parts']['grade'] == {'state': 'ERROR', 'code': 'MODEL_MISSING', 'detail': '모델 없음'}
            assert ai_tile(ai) == ('채점 오류', 'bad')
            until(lambda: manager.equipment['ai']['parts'] == {})     # 3초 동안 오지 않으면 꺼진 것으로 본다.
    finally:
        node.destroy_node()
        node.context.try_shutdown()


class TeamDesk:
    """팀의 작업 판단 코드를 그대로 쓰고, 로봇·카메라·AI가 할 단계의 결과만 시험이 넣는 작업대."""

    def __init__(self, node):
        """상태가 바뀔 때마다 실제와 같은 토픽으로 보낸다."""
        logic = pytest.importorskip('assistant_manager.task_logic')
        flow = pytest.importorskip('assistant_manager.grade_flow')
        self.outcome = pytest.importorskip('assistant_manager.worker').Outcome
        self.node, self.step = node, ''
        self.publisher = node.create_publisher(messages.TaskState, '/assistant/task/state', latest_only(50))
        self.logic = logic.TaskLogic(self, self.publish, grading=flow.GradeFlow(lambda: None, lambda: None))

    def describe(self, kind):
        """단계의 설명을 반환한다."""
        return ''

    def start(self, step_id, kind, state, finish, problem=None):
        """판단 코드가 새 단계를 시작하면 번호만 기억한다."""
        self.step = step_id

    def publish(self, state):
        """현재 상태를 보낸다."""
        state.stamp = self.node.get_clock().now().to_msg()
        self.publisher.publish(state)

    def ask(self, text, **meaning):
        """음성 요청을 내고 해석 결과를 넣는다."""
        assert self.logic.submit(text, 'VOICE', text)[0]
        self.finish(**meaning)

    def finish(self, **data):
        """진행 중인 단계를 성공으로 끝낸다."""
        self.logic.finish(self.step, self.outcome(data=data))

    def answer(self, choice):
        """현재 질문에 답한다."""
        assert self.logic.answer(self.logic.state.task_id, self.logic.state.prompt_id, choice)[0]


def test_solve_turns_into_grading(env, course):
    """풀이를 부탁했다가 다시 채점으로 바꾸면 화면의 단계와 결과, DB의 문제와 답이 새 채점을 따른다."""
    _, store, prefix = env
    node = open_node('team_desk', read_config([]))

    def graded(text, state):
        """3번 문제 하나의 채점 결과를 만든다."""
        return messages.GradeResult(candidate_id='left/03', page='130', problem_number='3', problem_text=text,
                                    student_answer='x=4', grade_state=state, concept_ids=['transpose'], difficulty='HIGH')
    try:
        with backend(store, course) as client:
            login(client, prefix + 'a')
            desk, service = TeamDesk(node), client.app.state.service
            until(lambda: desk.publisher.get_subscription_count())

            def seen(phase, stage):
                """HMI가 그 단계를 받을 때까지 기다리고 (학생 화면, 관리자 단계)를 반환한다."""
                until(lambda: service.state and (service.state['phase'], service.state['stage']) == (phase, stage))
                task = operator_view(service)['task']
                return client.get('/api/current').json(), {row['name']: row['status'] for row in task['steps']}

            desk.ask('왼쪽 페이지 다 풀었어요', intent='GRADE')
            desk.finish()
            desk.finish(observation_id='left/1')
            desk.finish(results=[graded('2x+3=17', 'INCORRECT')])
            wait(client, 'SUCCEEDED', storage='SAVED')

            desk.ask('3번 풀어 주세요', intent='SOLVE', problem_number='3')
            view, _ = seen('WAITING_USER', 'CONFIRM_PROBLEM')
            assert view['intent'] == 'SOLVE' and '2x+3=17' in view['prompt']['question']
            desk.answer('retry')
            view, _ = seen('WAITING_USER', 'SELECT_PROBLEM')
            assert view['prompt']['choices'][-1]['label'] == '다시 채점'
            desk.answer('grade')
            view, steps = seen('WAITING_USER', 'SELECT_PAGE')
            assert (view['intent'], view['problem_text']) == ('GRADE', '')
            assert steps['촬영 자세'] == 'WAITING' and '풀이 검산' not in steps
            desk.answer('left')
            seen('EXECUTING', 'SPEAKING')
            desk.finish()
            view, steps = seen('EXECUTING', 'VIEWING')
            assert steps['페이지 촬영'] == 'ACTIVE' and view['filming'] and '찍고 있어요' in view['message']
            desk.finish(observation_id='left/2')
            view, steps = seen('GRADING', 'GRADE')
            assert steps['채점 · 안내'] == 'ACTIVE'
            desk.finish(results=[graded('2x+3=11', 'CORRECT')])
            view = wait(client, 'SUCCEEDED', storage='SAVED')
            assert [(row['problem_text'], row['grade_state']) for row in view['grades']] == [('2x+3=11', 'CORRECT')]
            row, = store.get_problem_results(prefix + 'a', 'REAL' if view['mode'] == 'REAL' else 'MOCK')
            assert row['correct'] and [old['correct'] for old in row['past']] == [False]
            assert row['text'] == '2x+3=11' and row['difficulty'] == 'HIGH'      # AI가 매긴 난이도도 함께 남는다.
            assert not service.rejected
    finally:
        node.destroy_node()
        node.context.try_shutdown()


def test_hint_shows_its_own_page(env, course):
    """양쪽 페이지를 채점한 뒤 앞 페이지의 힌트를 부탁하면 그 페이지의 결과와 힌트가 보인다."""
    _, store, prefix = env
    node = open_node('team_desk', read_config([]))
    try:
        with backend(store, course) as client:
            login(client, prefix + 'a')
            desk = TeamDesk(node)
            until(lambda: desk.publisher.get_subscription_count())
            for side, page, number in (('left', '130', '3'), ('right', '131', '5')):
                desk.ask(f'{page}쪽 다 풀었어요', intent='GRADE')
                if desk.logic.state.phase == 'WAITING_USER':
                    desk.answer(side)
                desk.finish()
                desk.finish(observation_id=side + '/1')
                desk.finish(results=[messages.GradeResult(
                    candidate_id=f'{side}/{number}', page=page, problem_number=number, problem_text='2x=6',
                    student_answer='x=4', grade_state='INCORRECT', hint='양변을 2로 나눠요', concept_ids=['transpose'])])
                until(lambda page=page: [row['page'] for row in client.get('/api/current').json().get('grades', [])] == [page])
            desk.ask('3번 힌트 주세요', intent='HINT', problem_number='3')
            desk.finish()
            view = wait(client, 'SUCCEEDED', storage='SAVED')
            assert [(row['page'], row['problem_number'], row['hint']) for row in view['grades']] == [
                ('130', '3', '양변을 2로 나눠요')]
    finally:
        node.destroy_node()
        node.context.try_shutdown()
