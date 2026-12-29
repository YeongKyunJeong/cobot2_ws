"""사진을 찍은 순간의 로봇 자세와 거리를 CSV 한 줄로 남긴다. 로봇의 값을 읽기만 하고 움직이지 않는다."""
import csv
import time

import numpy as np
import rclpy

COLUMNS = ['time', 'image', 'depth_image',
           'j1_deg', 'j2_deg', 'j3_deg', 'j4_deg', 'j5_deg', 'j6_deg',
           'x_mm', 'y_mm', 'z_mm', 'rx_deg', 'ry_deg', 'rz_deg', 'solution_space', 'tcp_name',
           'center_depth_mm', 'page_distance_mm', 'tilt_left_right_deg', 'tilt_up_down_deg',
           'fx', 'fy', 'cx', 'cy']


class RobotReader:
    """두산 제어기의 읽기 서비스로 현재 관절값(도)과 베이스 기준 TCP 좌표(mm, 도)를 가져온다."""

    def __init__(self, config):
        """open_camera가 rclpy를 시작한 뒤에 만든다. dsr_msgs2가 없으면 로봇 값 없이 동작한다."""
        self.timeout, self.clients = config['robot_timeout_seconds'], []
        self.problem = 'NO ROBOT: run  source install/setup.bash'
        try:
            from dsr_msgs2.srv import GetCurrentPosj, GetCurrentPosx, GetCurrentTcp
        except ImportError:
            print('로봇 메시지를 찾지 못했습니다. source install/setup.bash 후 다시 실행하세요.', flush=True)
            return
        self.problem = 'NO ROBOT: start bringup'
        self.node = rclpy.create_node('shot_log')
        # GetCurrentPosx 요청의 기본값 ref=0은 로봇 베이스 기준이다.
        self.clients = [(self.node.create_client(kind, config['robot_prefix'] + name), kind) for kind, name in (
            (GetCurrentPosj, 'aux_control/get_current_posj'), (GetCurrentPosx, 'aux_control/get_current_posx'),
            (GetCurrentTcp, 'tcp/get_current_tcp'))]

    def ready(self):
        """로봇 서비스가 모두 켜져 있으면 True."""
        return bool(self.clients) and all(client.service_is_ready() for client, _ in self.clients)

    def read(self):
        """[관절 6개, x, y, z, rx, ry, rz, 자세 번호, TCP 이름]을 반환한다. 하나라도 읽지 못하면 None이다."""
        if not self.ready():
            return None
        futures = [client.call_async(kind.Request()) for client, kind in self.clients]
        end = time.monotonic() + self.timeout
        while not all(future.done() for future in futures):
            if time.monotonic() > end:
                return None
            rclpy.spin_once(self.node, timeout_sec=0.02)
        joint, pose, tcp = (future.result() for future in futures)
        if not (joint.success and pose.success and tcp.success and pose.task_pos_info):
            return None
        return [*(round(float(v), 3) for v in [*joint.pos, *pose.task_pos_info[0].data[:6]]),
                int(pose.task_pos_info[0].data[6]), tcp.info]


def center_depth(depth):
    """화면 정중앙 21x21 픽셀의 거리(mm) 중간값을 반환한다. 거리값이 없으면 빈칸이다."""
    y, x = depth.shape[0] // 2, depth.shape[1] // 2
    near = depth[y - 10:y + 11, x - 10:x + 11]
    return int(np.median(near[near > 0])) if near.any() else ''


def add_row(path, stamp, image, depth_image, robot, depth, tilt, matrix):
    """path에 한 줄을 덧붙인다. 새 파일이면 제목 줄을 먼저 쓴다. 읽지 못한 값은 빈칸으로 둔다."""
    page = [round(tilt[2] * 1000, 1), round(tilt[0], 2), round(tilt[1], 2)] if tilt else [''] * 3
    new = not path.exists()
    with path.open('a', newline='', encoding='utf-8') as file:
        writer = csv.writer(file)
        if new:
            writer.writerow(COLUMNS)
        writer.writerow([stamp, image, depth_image, *(robot or [''] * 14), center_depth(depth), *page,
                         *(round(float(matrix[i]), 2) for i in ((0, 0), (1, 1), (0, 2), (1, 2)))])
