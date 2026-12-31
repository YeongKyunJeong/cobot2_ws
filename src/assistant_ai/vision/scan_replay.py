#!/usr/bin/env python3
"""로봇 없이 채점 과정을 시험할 때, 페이지 촬영 프로그램(scripts/page_scan_wait.py) 대신 켜는 가짜 촬영기.

촬영 요청을 받으면 datasets/page_scan/<쪽>에 이미 있는 가장 최근 사진 묶음을 지금 찍은 것처럼 알린다.
이름에 test/가 붙은 토픽만 쓰므로 실제 로봇은 이 신호를 받지 않는다. 카메라와 로봇에 접근하지 않는다.
사용법: ROS와 install/setup.bash를 source한 뒤 python3 src/assistant_ai/vision/scan_replay.py [--seconds 55]
"""
import argparse
import json
from pathlib import Path

import rclpy
from std_msgs.msg import String

TOPIC = '/assistant/test/robot/page_scan'
PHOTOS = Path(__file__).resolve().parents[3] / 'datasets/page_scan'


class Replay:
    """요청마다 seconds초 뒤에 촬영이 끝났다고 알린다. 그동안 온 요청은 실제 촬영기처럼 거절한다."""

    def __init__(self, node, folder, seconds):
        """folder는 left, right 폴더가 있는 곳이다."""
        self.node, self.folder, self.seconds, self.timer = node, folder, seconds, None
        self.events = node.create_publisher(String, TOPIC, 10)
        self.results = node.create_publisher(String, TOPIC + '_result', 10)
        node.create_subscription(String, TOPIC + '_request', self.on_request, 10)

    def send(self, publisher, **fields):
        """JSON 신호 하나를 보내고 화면에 적는다."""
        publisher.publish(String(data=json.dumps(fields, ensure_ascii=False)))
        print(f'보냄: {str(fields)[:150]}', flush=True)

    def on_request(self, message):
        """촬영 요청 콜백."""
        page = message.data
        scans = sorted((self.folder / page).glob('*/')) if page in ('left', 'right') else []
        if self.timer or not scans:
            return self.send(self.results, page=page, ok=False, message='이미 훑는 중' if self.timer else '사진 묶음이 없음')
        self.send(self.events, event='start', page=page, column=1, part='', scan_id=scans[-1].name, test=False)
        self.timer = self.node.create_timer(self.seconds, lambda: self.finish(page, scans[-1]))

    def finish(self, page, scan):
        """촬영이 끝날 시각에 호출한다. 단마다의 사진 목록과 결과를 보낸다."""
        self.node.destroy_timer(self.timer)
        self.timer = None
        for column in (1, 2):
            photos = [str(path) for path in sorted(scan.glob(f'{page}_{column}*.png'))]
            self.send(self.events, event='end', page=page, column=column, part='', scan_id=scan.name, test=False, photos=photos)
        self.send(self.results, page=page, ok=True, message='다 훑음')


def main():
    """명령행 진입점. Ctrl+C를 누를 때까지 요청을 기다린다."""
    parser = argparse.ArgumentParser(description='저장한 사진으로 페이지 촬영을 흉내 내기')
    parser.add_argument('--seconds', type=float, default=55.0,
                        help='촬영에 걸린 것처럼 기다릴 시간(초). 실제로 60장을 찍는 데 48~55초 걸렸다')
    args = parser.parse_args()
    rclpy.init()
    node = rclpy.create_node('scan_replay')
    Replay(node, PHOTOS, args.seconds)
    print(f'가짜 촬영기 · 로봇을 움직이지 않습니다. 요청을 기다립니다: {TOPIC}_request', flush=True)
    try:
        rclpy.spin(node)
    except (KeyboardInterrupt, rclpy.executors.ExternalShutdownException):
        pass
    finally:
        rclpy.try_shutdown()


if __name__ == '__main__':
    main()
