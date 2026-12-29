"""실기에서 일어난 일을 빠짐없이 남긴다. 나중에 왜 그렇게 움직였고 무엇이 틀어졌는지 되짚기 위한 기록이다.

폴더 하나에 events.jsonl(판단, 단계, 그리퍼, 사람의 답)과 robot.jsonl(관절 각도와 토크)을 쓴다.
토크는 드라이버에 계속 물어 받는다. 로봇이 움직이는 동안 드라이버가 답하지 않으면 그 사이는 관절 각도만 남는다.
"""
import json
import threading
import time

import numpy as np

ASKED = {'joint_torque': ('aux_control/get_joint_torque', 'GetJointTorque', 'jts'),
         'external_torque': ('aux_control/get_external_torque', 'GetExternalTorque', 'ext_torque'),
         'tool_force': ('aux_control/get_tool_force', 'GetToolForce', 'tool_force')}


def plain(value):
    """numpy 값을 JSON에 쓸 수 있는 값으로 바꾼다."""
    if isinstance(value, dict):
        return {str(key): plain(one) for key, one in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(one) for one in value]
    if isinstance(value, np.ndarray):
        return plain(value.tolist())
    if isinstance(value, np.generic):
        return plain(value.item())
    return round(value, 5) if isinstance(value, float) else value


class Logbook:
    """기록 파일을 열어 두고 한 줄씩 적는다. 갑자기 꺼져도 적은 데까지는 남는다."""

    def __init__(self, folder):
        """folder에 기록 파일을 만든다."""
        folder.mkdir(parents=True, exist_ok=True)
        self.folder, self.begin, self.lock = folder, time.time(), threading.Lock()
        self.files = {name: (folder / f'{name}.jsonl').open('a', encoding='utf-8') for name in ('events', 'robot')}
        self.running, self.thread, self.stage = False, None, ''

    def write(self, file, **values):
        """시각을 붙여 한 줄을 적는다."""
        line = json.dumps({'t': round(time.time() - self.begin, 3), 'clock': time.strftime('%H:%M:%S'), **plain(values)},
                          ensure_ascii=False)
        with self.lock:
            if not self.files[file].closed:
                self.files[file].write(line + '\n')
                self.files[file].flush()

    def event(self, kind, **values):
        """일어난 일을 적는다."""
        self.write('events', kind=kind, **values)

    def watch(self, config, period=.1):
        """관절과 토크를 따로 도는 노드로 계속 기록하기 시작한다."""
        import rclpy
        from dsr_msgs2 import srv
        from rclpy.executors import SingleThreadedExecutor
        from sensor_msgs.msg import JointState
        node, runner = rclpy.create_node('grasp_logbook'), SingleThreadedExecutor()
        runner.add_node(node)
        clients = {name: node.create_client(getattr(srv, kind), config['driver'] + path)
                   for name, (path, kind, _) in ASKED.items()}
        waiting, last = {}, {'joints': 0.0}

        def joints(message):
            """관절 각도와 속도를 period마다 적는다."""
            if time.time() - last['joints'] < period:
                return
            last['joints'] = time.time()
            order = np.argsort(message.name)
            speed = np.degrees(np.array(message.velocity)[order]) if len(message.velocity) == len(order) else []
            self.write('robot', what='joints', stage=self.stage, names=np.array(message.name)[order],
                       deg=np.degrees(np.array(message.position)[order]), deg_s=speed)

        def ask():
            """답이 온 토크를 적고 새로 묻는다."""
            for name, client in clients.items():
                if name in waiting:
                    future, asked = waiting[name]
                    if future.done():
                        waiting.pop(name)
                        if future.result() is not None and future.result().success:
                            self.write('robot', what=name, stage=self.stage, late=time.time() - asked,
                                       value=list(getattr(future.result(), ASKED[name][2])))
                    elif time.time() - asked > 30:                   # 드라이버가 다시 켜져 답이 영영 오지 않는 경우
                        waiting.pop(name)
                elif client.service_is_ready():
                    waiting[name] = client.call_async(client.srv_type.Request()), time.time()

        node.create_subscription(JointState, config['topics']['joints'], joints, 10)
        node.create_timer(period, ask)
        self.running = True

        def loop():
            """멈추라고 할 때까지 받는다."""
            while self.running and rclpy.ok():
                runner.spin_once(timeout_sec=.1)
            runner.shutdown()
            node.destroy_node()
        self.thread = threading.Thread(target=loop, daemon=True)
        self.thread.start()

    def close(self):
        """기록을 끝내고 파일을 닫는다."""
        self.running = False
        if self.thread:
            self.thread.join(2)
        for file in self.files.values():
            file.close()
