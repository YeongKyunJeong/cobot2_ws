"""가짜 로봇의 자세를 이 PC의 Gazebo 화면에 옮겨 그린다.

입력은 SimRobot의 자세, 출력은 Gazebo에 대한 자세 변경 요청이다. ROS를 쓰지 않으므로 실제 로봇의
드라이버에 닿지 않는다. Gazebo 요청은 답을 기다리는 동안 파이썬 전체를 멈추므로, 긴급 정지가 늦어지지
않게 별도 프로세스에서 보낸다. Gazebo가 꺼져 있어도 백엔드는 그대로 동작하며, 켜지면 다시 그린다.
"""
import logging
import multiprocessing
import signal
import threading
import time

import numpy as np

from .sim_scene import WORLD, ink_model, robot_poses

PERIOD = 1 / 30     # 그리는 간격(초)
REFRESH = 60        # 이 횟수마다 모두 다시 보내 새로 켠 Gazebo도 맞춘다.


def quaternion(rotation):
    """3×3 회전을 (x, y, z, w)로 바꾼다."""
    values, vectors = np.linalg.eigh(np.array([
        [rotation[0, 0] - rotation[1, 1] - rotation[2, 2], 0, 0, 0],
        [rotation[1, 0] + rotation[0, 1], rotation[1, 1] - rotation[0, 0] - rotation[2, 2], 0, 0],
        [rotation[2, 0] + rotation[0, 2], rotation[2, 1] + rotation[1, 2],
         rotation[2, 2] - rotation[0, 0] - rotation[1, 1], 0],
        [rotation[2, 1] - rotation[1, 2], rotation[0, 2] - rotation[2, 0],
         rotation[1, 0] - rotation[0, 1], np.trace(rotation)]]))
    return vectors[:, np.argmax(values)]


class Gazebo:
    """자세를 읽어 그리는 프로세스에 넘긴다. 그리는 일이 늦어도 백엔드는 기다리지 않는다."""

    def __init__(self, drawing):
        """그릴 내용을 돌려주는 함수를 보관하고 그리는 프로세스를 켠다."""
        self.drawing, self.ending = drawing, threading.Event()
        # 이미 여러 흐름이 도는 백엔드를 복사하지 않고 새로 시작한다.
        context = multiprocessing.get_context('spawn')
        receiver, self.sender = context.Pipe(duplex=False)
        self.process = context.Process(target=paint, args=(receiver,), daemon=True)
        self.process.start()
        receiver.close()
        self.thread = threading.Thread(target=self._feed, name='gazebo', daemon=True)
        self.thread.start()

    def _feed(self):
        """끝낼 때까지 최신 자세를 넘긴다. 받는 쪽이 멈추면 이 흐름만 기다린다."""
        try:
            while not self.ending.wait(PERIOD):
                self.sender.send(self.drawing())
        except OSError:
            if not self.ending.is_set():
                logging.error('Gazebo에 그리는 프로세스가 꺼졌습니다. 백엔드는 계속 동작합니다.')

    def close(self):
        """그리기를 끝낸다."""
        self.ending.set()
        self.process.terminate()
        self.process.join(5)
        self.thread.join(5)


def paint(receiver):
    """별도 프로세스에서 밀린 자세는 버리고 가장 최근 것만 그린다. 백엔드가 꺼지면 끝난다."""
    signal.signal(signal.SIGINT, signal.SIG_IGN)   # Ctrl+C는 백엔드가 받아 정리한다.
    try:
        painter = Painter()
    except ImportError:
        return logging.error('Gazebo 파이썬 모듈이 없습니다. run_sim.sh로 실행하세요.')
    try:
        while True:
            robot, ink = receiver.recv()
            while receiver.poll():
                robot, ink = receiver.recv()
            painter.draw(robot, ink)
    except EOFError:
        return None


class Painter:
    """Gazebo와 연결을 유지하며 바뀐 것만 그린다."""

    def __init__(self):
        """통신을 준비한다. 연결은 처음 그릴 때 한다."""
        from gz.transport13 import Node
        self.node = Node()
        self.sent, self.lines, self.count, self.online = {}, [], 0, False

    def draw(self, robot, ink):
        """바뀐 자세와 새 판서를 보낸다. 실패하면 다음에 처음부터 다시 연결한다."""
        if not self.online and not self._connect():
            return time.sleep(1)
        self.count += 1
        if self.count % REFRESH == 0:
            self.sent = {}
        self.online = self._move({**robot_poses(robot['links'], robot['width']),
                                  **robot['items']}) and self._write(ink)

    def _ask(self, service, message, answer, wait=1000):
        """Gazebo에 요청하고 (받았는지, 답)을 반환한다."""
        return self.node.request(f'/world/{WORLD}/{service}', message, type(message), answer, wait)

    def _connect(self):
        """Gazebo가 켜졌는지 확인하고, 이전에 쓴 판서가 남아 있으면 지운다."""
        from gz.msgs10.empty_pb2 import Empty
        from gz.msgs10.scene_pb2 import Scene
        found, scene = self._ask('scene/info', Empty(), Scene)
        if found:
            self.sent, self.lines = {}, []
            for old in scene.model:
                if old.name.startswith('ink_'):
                    self._remove(old.name)
            logging.warning('Gazebo에 연결함')
        return found

    def _move(self, poses):
        """바뀐 자세만 한 번에 보낸다. Gazebo가 받았는지 반환한다."""
        from gz.msgs10.boolean_pb2 import Boolean
        from gz.msgs10.pose_v_pb2 import Pose_V
        changed = {name: matrix for name, matrix in poses.items()
                   if name not in self.sent or not np.allclose(matrix, self.sent[name], atol=1e-5)}
        if not changed:
            return True
        message = Pose_V()
        for name, matrix in changed.items():
            item = message.pose.add(name=name)
            item.position.x, item.position.y, item.position.z = map(float, matrix[:3, 3])
            turned = item.orientation
            turned.x, turned.y, turned.z, turned.w = map(float, quaternion(matrix[:3, :3]))
        self.sent.update(changed)
        return self._ask('set_pose_vector', message, Boolean)[0]

    def _write(self, ink):
        """새로 쓴 선을 만들고, 지운 선을 없앤다. Gazebo가 받았는지 반환한다."""
        from gz.msgs10.boolean_pb2 import Boolean
        from gz.msgs10.entity_factory_pb2 import EntityFactory
        if self.lines and self.lines[:1] != [number for number, *_ in ink[:1]]:
            for number in self.lines:
                self._remove(f'ink_{number}')
            self.lines = []
        for number, *line in ink[len(self.lines):]:
            message = EntityFactory(sdf=ink_model(f'ink_{number}', *line))
            if not self._ask('create', message, Boolean)[0]:
                return False
            self.lines.append(number)
        return True

    def _remove(self, name):
        """선 하나를 화면에서 지운다."""
        from gz.msgs10.boolean_pb2 import Boolean
        from gz.msgs10.entity_pb2 import Entity
        self._ask('remove', Entity(name=name, type=Entity.MODEL), Boolean)
