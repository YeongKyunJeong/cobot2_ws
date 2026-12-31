#!/usr/bin/env python3
"""어느 쪽을 찍으라는 신호를 기다렸다가 그쪽만 훑는다. 음성이나 웹의 "다 풀었어요"가 작업 관리자를 거쳐 이 신호로 온다.

훑는 일은 route_run.py scan이 한다. 책상 전체를 찍어 책을 찾고, 물건을 피해 책 위로 가서 훑은 뒤 HOME으로 온다.

사용법: .venv/bin/python scripts/page_scan_wait.py              신호가 오면 훑으며 찍는다
        .venv/bin/python scripts/page_scan_wait.py --stage hover   신호가 오면 5 cm 더 높은 곳에서 시늉만 한다
        bash scripts/hmi.bash scan                             같은 것. hmi.bash를 그냥 켜면 이것도 함께 켜진다

⚠ 켜 두면 신호가 올 때 Enter 없이 바로 로봇이 움직인다. 비상정지를 누를 사람이 곁에 있을 때만 켠다. 끄려면 Ctrl+C.

받는 신호: REQUEST에 std_msgs/String으로 left(왼쪽), right(오른쪽), both(둘 다) 가운데 하나
보내는 신호: RESULT에 std_msgs/String으로 JSON. 예) {"page": "left", "ok": true, "message": "다 훑음"}
  훑는 동안 온 신호는 쌓아 두지 않고 ok false로 거절한다. 사진 목록은 page_scan.py가 보내는 end 신호에 있다.
토픽 이름은 임시다(2026-12-30). 음성 담당과 정하면 아래 두 줄만 바꾼다.
"""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import threading

REQUEST = '/assistant/robot/page_scan_request'
RESULT = '/assistant/robot/page_scan_result'
SCAN = Path(__file__).resolve().with_name('route_run.py')
STAGES = dict(scan=[], hover=['--hover'])
NAMES = dict(left='왼쪽', right='오른쪽', both='양쪽')


def scan(page, stage):
    """route_run.py scan을 한 번 돌리고 끝날 때까지 기다린다. (성공 여부, 이유)를 반환한다."""
    reason, stopped = '', ''
    with subprocess.Popen([sys.executable, '-u', str(SCAN), 'scan', *STAGES[stage], '--page', page, '--auto', '--go-home'], text=True,
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as run:
        for line in run.stdout:
            print(line, end='', flush=True)
            reason = line.strip() or reason
            if '중단: ' in line and not stopped:      # 멈춘 뒤에도 HOME으로 오며 글이 더 나온다. 처음 멈춘 이유를 알린다.
                stopped = '중단: '+line.strip().split('중단: ', 1)[1]
    reason = stopped or reason
    return (True, '다 훑음') if run.returncode == 0 else (False, reason or f'종료 코드 {run.returncode}')


class Waiter:
    """신호를 받아 한 번에 하나만 훑는다. 훑는 일은 다른 스레드에서 해서, 그동안 온 신호도 바로 거절한다."""

    def __init__(self, node, stage):
        from std_msgs.msg import String
        self.kind, self.stage, self.work = String, stage, None
        self.out = node.create_publisher(String, RESULT, 10)
        self.sub = node.create_subscription(String, REQUEST, self.receive, 10)

    def busy(self):
        return self.work is not None and self.work.is_alive()

    def reply(self, page, ok, message):
        """결과를 음성과 화면 쪽에 알린다."""
        self.out.publish(self.kind(data=json.dumps(dict(page=page, ok=ok, message=message), ensure_ascii=False)))
        print(f'결과: {page} {"성공" if ok else "실패"}, {message}', flush=True)

    def receive(self, message):
        page = message.data.strip().lower()
        if page not in NAMES:
            self.reply(page, False, 'left, right, both 가운데 하나를 보내세요')
        elif self.busy():
            self.reply(page, False, '이미 훑는 중')
        else:
            print(f'신호 받음: {NAMES[page]}', flush=True)
            self.work = threading.Thread(target=self.do, args=(page,))
            self.work.start()

    def do(self, page):
        try:
            ok, message = scan(page, self.stage)
        except OSError as error:
            ok, message = False, str(error)
        self.reply(page, ok, message)
        print('다음 신호를 기다립니다', flush=True)


def main():
    parser = argparse.ArgumentParser(formatter_class=argparse.RawDescriptionHelpFormatter, description=__doc__)
    parser.add_argument('--stage', choices=tuple(STAGES), default='scan')
    args = parser.parse_args()
    import eraser_vision as ev
    if not ev.env_ready():
        parser.error('이 터미널에 로봇 설정이 없음. 먼저 이 줄을 실행하세요: cd ~/cobot2_ws && source scripts/pen_env.bash')
    import rclpy
    from rclpy.signals import SignalHandlerOptions
    rclpy.init(args=[], signal_handler_options=SignalHandlerOptions.NO)
    node = rclpy.create_node('page_scan_wait')
    waiter = Waiter(node, args.stage)
    print(f'신호를 기다립니다: {REQUEST}\n⚠ 신호가 오면 Enter 없이 바로 로봇이 움직입니다. 끄려면 Ctrl+C', flush=True)
    try:
        while True:
            rclpy.spin_once(node, timeout_sec=.2)
    except KeyboardInterrupt:
        # Ctrl+C는 같은 터미널의 route_run.py에도 가서 로봇을 멈춘다. 그것이 끝난 뒤에 닫는다.
        while waiter.busy():
            try:
                waiter.work.join()
            except KeyboardInterrupt:
                pass
        print('끝냄')
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
