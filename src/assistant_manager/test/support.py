"""ROS 통신 시험에서 함께 쓰는 시험용 노드와 실행 도구. 실제 로봇의 도메인을 쓰지 않는다."""
import os
import signal
import socket
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path

import rclpy
import yaml
from assistant_interfaces.msg import TaskState
from assistant_interfaces.srv import AnswerPrompt, CancelTask, RecoverTask, SubmitTask
from rclpy.executors import SingleThreadedExecutor
from rclpy.parameter import Parameter
from rclpy.qos import DurabilityPolicy, QoSProfile

from assistant_manager.manager_node import TaskManager


def reserve_domain():
    """다른 시험 실행이 쓰지 않는 도메인을 골라 (번호, 선점용 소켓)을 반환한다.

    실제 로봇의 50번을 피해 60~99에서 고르고, 소켓을 연 동안 동시에 실행한 시험과 겹치지 않는다.
    """
    for domain in range(60, 100):
        lock = socket.socket()
        try:
            lock.bind(('127.0.0.1', 17000 + domain))
            return domain, lock
        except OSError:
            lock.close()
    raise RuntimeError('시험에 쓸 ROS 도메인(60~99)이 모두 사용 중입니다.')


DOMAIN, DOMAIN_LOCK = reserve_domain()
LATCHED = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL)
WAIT = 20.0  # 시험이 응답을 기다리는 최대 시간(초)


class Client:
    """HMI나 음성 노드처럼 서비스를 부르고 상태를 받는 시험용 노드."""

    def __init__(self, context, *nodes):
        """통신을 열고 최신 상태를 받을 때까지 기다린다. nodes는 함께 처리할 노드다."""
        self.node = rclpy.create_node('test_client', context=context)
        self.executor = SingleThreadedExecutor(context=context)
        for node in (self.node, *nodes):
            self.executor.add_node(node)
        self.states = []
        self.node.create_subscription(
            TaskState, '/assistant/task/state', self.states.append, LATCHED)
        self.clients = {kind: self.node.create_client(kind, '/assistant/task/' + name)
                        for kind, name in ((SubmitTask, 'submit'), (AnswerPrompt, 'answer'),
                                           (CancelTask, 'cancel'), (RecoverTask, 'recover'))}
        self.until(lambda: self.states)

    def until(self, done):
        """done()이 참이 될 때까지 통신을 처리한다. 제한 시간을 넘기면 시험을 실패시킨다."""
        end = time.monotonic() + WAIT
        while not done():
            assert time.monotonic() < end, self.states[-1:]
            self.executor.spin_once(timeout_sec=0.1)

    def call(self, kind, **fields):
        """서비스를 부르고 응답을 반환한다."""
        assert self.clients[kind].wait_for_service(WAIT)
        future = self.clients[kind].call_async(kind.Request(**fields))
        self.until(future.done)
        return future.result()

    def reach(self, task_id, *phases):
        """작업이 phases 중 하나가 될 때까지 기다려 그 상태를 반환한다."""
        self.until(lambda: self.states[-1].task_id == task_id and self.states[-1].phase in phases)
        return self.states[-1]

    def gone(self, topic):
        """topic의 발행자가 모두 사라질 때까지 기다린다."""
        self.until(lambda: not self.node.get_publishers_info_by_topic(topic))

    def close(self):
        """노드를 정리한다."""
        self.executor.shutdown()
        self.node.destroy_node()


def read_parameters(name, **changes):
    """config 폴더의 설정을 읽어 changes로 바꾼 ROS 파라미터 목록을 반환한다."""
    values = {}

    def flatten(prefix, table):
        """중첩된 설정을 '이름.항목' 형태로 편다."""
        for key, value in table.items():
            if isinstance(value, dict):
                flatten(prefix + key + '.', value)
            else:
                values[prefix + key] = value
    path = Path(__file__).resolve().parents[1] / 'config' / name
    flatten('', yaml.safe_load(path.read_text())['/**']['ros__parameters'])
    return [Parameter(key, value=value) for key, value in {**values, **changes}.items()]


def make_manager(context, **changes):
    """manager.yaml을 읽어 짧은 대기 시간으로 바꾼 작업 관리자를 만든다. changes는 바꿀 설정이다."""
    return TaskManager(
        namespace='assistant', context=context,
        parameter_overrides=read_parameters('manager.yaml', **{
            'use_mock': False, 'use_hybrid': True, 'use_speak': False, 'use_book_test': False,
            'state_period_seconds': 0.05, 'mock.step_seconds': 0.02,
            'server_wait_seconds': 0.5, 'server_lost_seconds': 0.4, **changes}))


@contextmanager
def launched(*arguments):
    """ros2 launch로 노드를 띄우고 블록이 끝나면 종료한다."""
    process = subprocess.Popen(['ros2', 'launch', *arguments], start_new_session=True, cwd='/')
    try:
        yield process
    finally:
        # 노드에도 동시에 신호를 보내면 launch가 끝나지 않을 때가 있어 launch에만 보낸다.
        process.send_signal(signal.SIGINT)
        try:
            process.wait(WAIT)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()
            raise


@contextmanager
def launched_manager(context, *modes):
    """작업 관리자를 modes 인자로 띄우고 시험용 노드를 반환한다.

    끝나면 종료한 노드가 통신에서 사라진 것까지 확인해 다음 시험에 섞이지 않게 한다.
    """
    with launched('assistant_manager', 'manager.launch.py', *modes):
        client = Client(context)
        yield client
    client.gone('/assistant/task/state')
    client.close()


def submit(client, request_id, text='3번 문제 풀이를 써 줘', source='TEXT'):
    """요청을 제출하고 응답을 반환한다."""
    return client.call(SubmitTask, request_id=request_id, source=source, text=text)


def reply(client, state, choice):
    """state의 질문에 답하고 응답 코드를 반환한다."""
    return client.call(AnswerPrompt, task_id=state.task_id, prompt_id=state.prompt_id,
                       choice_id=choice).code


def settle(client, ticks=6):
    """늦은 결과가 반영될 시간을 주려고 상태가 ticks번 더 발행될 때까지 기다린다."""
    count = len(client.states)
    client.until(lambda: len(client.states) >= count + ticks)
