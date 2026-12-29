"""시험용 가짜 드라이버와 카메라. 실제 로봇과 겹치지 않는 이름만 쓴다.

관절 이동 요청을 받으면 그 자세로 바뀌고, 그 자세의 카메라에서 보이는 체커보드를 그려 발행한다.
"""
import sys

import cv2
import numpy as np
import rclpy
from cv_bridge import CvBridge
from dsr_msgs2 import srv
from rclpy.executors import ExternalShutdownException
from rclpy.node import Node
from sensor_msgs.msg import CameraInfo, Image, JointState

from assistant_grasp.hand_eye import wrist

DRIVER = '/grasp_test/driver/'
TOPICS = {name: f'/grasp_test/{name}' for name in ('color', 'depth', 'info', 'joints')}
LENS = np.array([[924., 0, 640], [0, 924., 360], [0, 0, 1]])
TRUE = np.eye(4)                             # 찾아야 할 진짜 카메라 위치. 설정의 짐작값과 조금 다르다.
TRUE[:3, :3] = np.diag([-1., -1, 1]) @ cv2.Rodrigues(np.radians([1.5, -1, 2.]))[0]
TRUE[:3, 3] = [28, 81, 31]
BOARD = np.eye(4)
BOARD[:3, :3], BOARD[:3, 3] = np.diag([1., -1, -1]), [452, 162, 0]   # 책상에 놓인 보드의 첫 모서리


def draw_board(joints, square=25, corners=(8, 6)):
    """관절 각도(도)에서 보이는 체커보드 사진을 그린다."""
    scale, wide, high = 8, corners[0] + 3, corners[1] + 3
    flat = np.full((high * square * scale, wide * square * scale), 235, np.uint8)
    for row in range(corners[1] + 1):
        for column in range(corners[0] + 1):
            if (row + column) % 2 == 0:
                y, x = (row + 1) * square * scale, (column + 1) * square * scale
                flat[y:y + square * scale, x:x + square * scale] = 20
    view = np.linalg.inv(wrist(joints) @ TRUE) @ BOARD
    # 그림 픽셀 → 보드 위의 mm(첫 안쪽 모서리가 원점) → 사진 픽셀
    to_mm = np.array([[1 / scale, 0, -2 * square], [0, 1 / scale, -2 * square], [0, 0, 1]])
    picture = cv2.warpPerspective(flat, LENS @ view[:3, [0, 1, 3]] @ to_mm, (1280, 720),
                                  flags=cv2.INTER_AREA, borderValue=150)
    return cv2.cvtColor(cv2.GaussianBlur(picture, (3, 3), 0), cv2.COLOR_GRAY2BGR)


def draw_papers(joints):
    """체커보드 대신 글자가 가득한 종이가 놓인 책상 사진을 그린다. 1픽셀이 책상의 0.5mm다."""
    random, flat = np.random.default_rng(3), np.full((1000, 1200), 170, np.uint8)
    for x, y in ((100, 80), (560, 60), (200, 540), (680, 520)):
        cv2.rectangle(flat, (x, y), (x + 420, y + 400), 245, -1)
        for line in range(y + 30, y + 390, 26):
            text = ''.join(random.choice(list('ABCDEFGHKLMNPRSTXYZ23456789+=')) for _ in range(20))
            cv2.putText(flat, text, (x + 12, line), cv2.FONT_HERSHEY_SIMPLEX, .7, int(random.integers(0, 90)), 2)
    view = np.linalg.inv(wrist(joints) @ TRUE)
    to_mm = np.array([[0, -.5, 790], [-.5, 0, 400], [0, 0, 1]])       # 그림 픽셀 → 로봇 기준 책상 위치
    picture = cv2.warpPerspective(flat, LENS @ view[:3, [0, 1, 3]] @ to_mm, (1280, 720),
                                  flags=cv2.INTER_AREA, borderValue=150)
    return cv2.cvtColor(picture, cv2.COLOR_GRAY2BGR)


def draw_depth(joints, random):
    """책상까지의 깊이(mm)를 그린다. 실제 카메라처럼 잡음과 1mm 단위의 반올림을 넣는다."""
    camera = wrist(joints) @ TRUE
    y, x = np.mgrid[:720, :1280]
    rays = np.stack([(x - LENS[0, 2]) / LENS[0, 0], (y - LENS[1, 2]) / LENS[1, 1], np.ones(x.shape)], -1)
    down = rays @ camera[2, :3]
    depth = np.where(down < -.05, -camera[2, 3] / np.minimum(down, -.05), 0)
    return np.where(depth > 0, depth + random.normal(0, 1.5, depth.shape), 0).clip(0, 5000).round().astype(np.uint16)


class FakeRobot(Node):
    """요청을 기억하고 정해진 답을 하는 드라이버. broken이면 두 번째 이동에 실패하고, away면 HOME 밖에서
    시작하며, papers면 체커보드 대신 종이를 보여 준다."""

    def __init__(self, options):
        """서비스와 토픽을 연다."""
        super().__init__('fake_robot')
        self.q = np.array([20 if 'away' in options else 0, 0, 90, 0, 90, 0.])
        self.broken, self.draw = 'broken' in options, draw_papers if 'papers' in options else draw_board
        self.moves, self.bridge, self.random, self.shown = 0, CvBridge(), np.random.default_rng(1), None
        for name, kind, answer in (
                ('system/get_robot_state', srv.GetRobotState, {'robot_state': 1}),
                ('tcp/get_current_tcp', srv.GetCurrentTcp, {'info': 'GripperDA_v1'}),
                ('tool/get_current_tool', srv.GetCurrentTool, {'info': 'ToolWeight'})):
            self.create_service(kind, DRIVER + name, lambda _, reply, a=answer: self.answer(reply, **a))
        for name, kind, field in (('get_joint_torque', srv.GetJointTorque, 'jts'), ('get_external_torque', srv.GetExternalTorque, 'ext_torque'),
                                  ('get_tool_force', srv.GetToolForce, 'tool_force')):
            self.create_service(kind, DRIVER + 'aux_control/' + name, lambda _, reply, f=field: self.answer(reply, **{f: [1., 2., 20., 0., 0., 0.]}))
        for name, kind in (('task_compliance_ctrl', srv.TaskComplianceCtrl), ('set_desired_force', srv.SetDesiredForce),
                           ('release_force', srv.ReleaseForce), ('release_compliance_ctrl', srv.ReleaseComplianceCtrl)):
            self.create_service(kind, DRIVER + 'force/' + name, lambda _, reply, n=name: (print(n, flush=True), self.answer(reply))[1])
        self.create_service(srv.MoveLine, DRIVER + 'motion/move_line', self.line)
        self.mode = 1
        self.create_service(srv.GetRobotMode, DRIVER + 'system/get_robot_mode',
                            lambda _, reply: self.answer(reply, robot_mode=self.mode))
        self.create_service(srv.SetRobotMode, DRIVER + 'system/set_robot_mode', self.set_mode)
        self.create_service(srv.GetCurrentPosj, DRIVER + 'aux_control/get_current_posj',
                            lambda _, reply: self.answer(reply, pos=self.q.tolist()))
        self.create_service(srv.MoveJoint, DRIVER + 'motion/move_joint', self.move)
        self.create_service(srv.MoveStop, DRIVER + 'motion/move_stop', self.stop)
        self.out = {name: self.create_publisher(kind, TOPICS[name], 10) for name, kind in (
            ('color', Image), ('depth', Image), ('info', CameraInfo), ('joints', JointState))}
        self.create_timer(0.05, self.publish)
        print('ready', flush=True)

    def answer(self, reply, **values):
        """값을 채운 성공 응답을 반환한다."""
        reply.success = True
        for name, value in values.items():
            setattr(reply, name, value)
        return reply

    def set_mode(self, request, reply):
        """수동(0)과 자동(1) 모드를 바꾼다."""
        self.mode = request.robot_mode
        print('mode', self.mode, flush=True)
        return self.answer(reply)

    def move(self, request, reply):
        """요청한 자세로 바로 바뀐다."""
        self.moves += 1
        print('move', round(request.vel), flush=True)
        if self.broken and self.moves == 2:
            reply.success = False
            return reply
        self.q = np.array(request.pos)
        return self.answer(reply)

    def line(self, request, reply):
        """손 방향을 그대로 두고 베이스 기준으로 곧게 간다."""
        from assistant_grasp.route import slide
        assert request.mode == 1 and request.ref == 0
        self.q = np.degrees(slide(np.radians(self.q), request.pos[:3])[-1])
        return self.answer(reply)

    def stop(self, _, reply):
        """정지 요청을 알린다."""
        print('stop', flush=True)
        return self.answer(reply)

    def publish(self):
        """현재 자세의 영상과 관절을 보낸다. 실제 드라이버처럼 관절 순서를 섞는다."""
        order = [0, 1, 3, 4, 2, 5]
        if self.shown is None or (self.shown[0] != self.q).any():
            self.shown = self.q.copy(), self.draw(self.q), draw_depth(self.q, self.random)
        self.out['joints'].publish(JointState(name=[f'joint_{i + 1}' for i in order],
                                              position=np.radians(self.q[order]).tolist()))
        self.out['color'].publish(self.bridge.cv2_to_imgmsg(self.shown[1], 'bgr8'))
        self.out['depth'].publish(self.bridge.cv2_to_imgmsg(self.shown[2], '16UC1'))
        self.out['info'].publish(CameraInfo(width=1280, height=720, k=LENS.ravel().tolist(), d=[0.] * 5))


if __name__ == '__main__':
    rclpy.init()
    try:
        rclpy.spin(FakeRobot(sys.argv))
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
