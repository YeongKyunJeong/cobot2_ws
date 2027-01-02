"""“142쪽 5번 풀어 주세요”에서 예전에 채점한 문제를 DB에서 찾아 작업 관리자에 돌려주는지 시험한다.

문제는 시험용 학생의 것만 만들고 끝나면 지운다. 통신은 시험용 도메인과 모의 로봇만 쓴다.
"""
import time
from contextlib import contextmanager
from threading import Thread

import pytest

from assistant_hmi.ros_node import open_node, read_config
from assistant_hmi.textbook import find_saved_text
from helpers import grades, login, wait
from test_ros_manager import backend, connect_team, running, until

FindProblem = pytest.importorskip('assistant_interfaces.srv').FindProblem
TEXT = '3x+5 (일차방정식이면 ○, 아니면 ×)'


def test_find_saved_text(store, pre):
    """채점할 때의 글을 안내문까지 그대로 찾고, 남의 문제·다른 쪽·모의와 실제·겹친 번호는 주지 않는다."""
    grades(store, pre, 't1', ('5', '3x+S', 'INCORRECT'), ('6', 'x=1', 'BLANK'), page='142')
    grades(store, pre, 't2', ('5', TEXT, 'CORRECT'), page='142', session='b')      # 다시 채점하며 바르게 읽었다.
    grades(store, pre, 't3', ('5', 'x-4=3', 'CORRECT'), page='130')
    grades(store, pre, 't4', ('7', 'x=1', 'CORRECT'), ('7', 'x=2', 'CORRECT'), page='142')
    grades(store, pre, 't5', ('9', '2x=4', 'CORRECT'))                             # 쪽 번호를 읽지 못했다.

    def find(page, number, student='a', mode='MOCK'):
        """시험용 학생의 문제를 찾는다."""
        return find_saved_text(store, pre + student, mode, page, number)
    assert find('142', '5') == (TEXT, 'OK') and find('130', '5') == ('x-4=3', 'OK')
    assert find('142', '6') == ('x=1', 'OK')               # 풀지 않은 문제도 풀이를 볼 수 있다.
    assert find('142', '7') == ('', 'AMBIGUOUS')
    for missing in (find('142', '8'), find('99', '5'), find('142', '9'), find('142', '5', student='b'),
                    find('142', '5', mode='REAL')):
        assert missing == ('', 'NOT_FOUND')


@contextmanager
def other_node(name):
    """백엔드와 따로 도는 시험용 노드를 열고 끝나면 닫는다."""
    from rclpy.executors import SingleThreadedExecutor
    node = open_node(name, read_config([]))
    executor = SingleThreadedExecutor(context=node.context)
    executor.add_node(node)
    thread = Thread(target=executor.spin, daemon=True)
    thread.start()
    try:
        yield node
    finally:
        executor.shutdown()
        thread.join(5)
        node.destroy_node()
        node.context.try_shutdown()


def test_service(env, course, monkeypatch):
    """로그인한 학생의 문제만 답하고, DB가 꺼졌거나 늦어도 제시간에 못 찾았다고 알리며 다시 찾을 수 있다."""
    _, store, pre = env
    grades(store, pre, 't1', ('5', TEXT, 'INCORRECT'), page='142')
    with backend(store, course) as client, other_node('fake_manager') as node:
        port = node.create_client(FindProblem, '/assistant/problem/find')

        def find(page='142', number='5'):
            """서비스를 부르고 (찾음, 글, 코드)를 반환한다."""
            future = port.call_async(FindProblem.Request(page=page, problem_number=number))
            until(future.done)
            reply = future.result()
            return reply.found, reply.problem_text, reply.code
        until(port.service_is_ready)
        assert find() == (False, '', 'NO_STUDENT')
        login(client, pre + 'a')
        assert find() == find(' 142 ', '5') == (True, TEXT, 'OK')
        assert find(number='8') == (False, '', 'NOT_FOUND') and find(page='') == (False, '', 'INVALID_REQUEST')
        store.down = True
        assert find() == (False, '', 'DB_ERROR')
        store.down = False
        manager = client.app.state.service.manager
        with monkeypatch.context() as patch:
            patch.setattr(manager, 'wait', 0.2)
            patch.setattr('assistant_hmi.ros_manager.find_saved_text', lambda *_: time.sleep(1))
            begun = time.monotonic()
            assert find() == (False, '', 'DB_ERROR') and time.monotonic() - begun < 0.9
        assert find() == (True, TEXT, 'OK')
        login(client, pre + 'b')
        assert find() == (False, '', 'NOT_FOUND')
        client.post('/api/logout')
        assert find() == (False, '', 'NO_STUDENT')


def test_with_team_manager(env, course):
    """쪽수를 말한 풀이 요청이 팀의 작업 관리자를 거쳐 DB의 문제로 이어지고, 없으면 먼저 채점할지 묻는다."""
    from ament_index_python.packages import PackageNotFoundError, get_package_share_directory
    try:
        manager_config, robot_config = (get_package_share_directory(f'assistant_{name}') + f'/config/{file}.yaml'
                                        for name, file in (('manager', 'manager'), ('robot', 'robot_server')))
    except PackageNotFoundError:
        pytest.skip('팀의 작업 관리자나 로봇 패키지를 빌드하지 않았다')
    from rclpy.action import ActionServer
    kind = pytest.importorskip('assistant_interfaces.action').InterpretRequest
    _, store, pre = env
    grades(store, pre, 't1', ('5', TEXT, 'INCORRECT'), page='142')
    base = ('-r', '__ns:=/assistant', '--params-file')
    off = [word for name in ('mock', 'hybrid', 'book_test') for word in ('-p', f'use_{name}:=false')]

    def interpret(handle):
        """AI 대신 문장 앞의 쪽수와 5번을 풀어 달라는 뜻으로 답한다."""
        handle.succeed()
        return kind.Result(intent='SOLVE', problem_number='5', page=handle.request.text.split('쪽')[0], code='OK')
    with other_node('fake_interpret') as node:
        ActionServer(node, kind, '/assistant/ai/interpret', interpret)
        with running('ros2', 'run', 'assistant_robot', 'robot_server', '--ros-args', *base, robot_config,
                     '-p', 'robot_mode:=sim', '-p', 'control_mode:=vision'), \
                running('ros2', 'run', 'assistant_manager', 'task_manager', '--ros-args', *base, manager_config,
                        '-p', 'robot_mode:=sim', '-p', 'use_speak:=true', *off), \
                backend(store, course, '--book-test') as client:
            connect_team(client)
            login(client, pre + 'a')
            for page, question in (('142', '142쪽 5번, 3x+5, 맞나요?'), ('99', '99쪽')):
                task = client.post('/api/tasks', json={'request_id': pre + page,
                                                       'text': f'{page}쪽 5번 풀어 주세요'}).json()['task_id']
                view = wait(client, 'WAITING_USER')
                assert view['task_id'] == task and question in view['prompt']['question']
                assert view['problem_text'] == (TEXT if page == '142' else '')
                assert client.post(f'/api/tasks/{task}/cancel').status_code == 202
                wait(client, 'CANCELED', storage='SAVED')
