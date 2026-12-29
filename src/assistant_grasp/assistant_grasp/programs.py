"""로봇 드라이버와 카메라 프로그램을 켜고 끄고, 로봇과 랜선으로 이어져 있는지 확인한다. 출력은 화면 대신 기록 파일에 남긴다."""
import os
import signal
import subprocess
import time


def link_problem(host):
    """로봇과 랜선으로 바로 이어져 있으면 빈 문자열, 아니면 이유를 반환한다. host가 없으면 확인하지 않는다."""
    if not host:
        return ''
    route = subprocess.run(['ip', 'route', 'get', host], capture_output=True, text=True).stdout
    if not route or ' via ' in route:
        return 'USB 랜선 어댑터나 랜선이 빠졌습니다'
    if subprocess.run(['ping', '-c', '1', '-W', '1', host], capture_output=True).returncode:
        return '랜선은 있지만 로봇이 응답하지 않습니다'
    return ''


class Program:
    """따로 도는 프로그램 하나. 이 터미널의 Ctrl+C에 함께 꺼지지 않아 로봇에 정지를 요청할 수 있다."""

    def __init__(self, name, command, log):
        """이름, 실행할 명령, 출력을 남길 파일을 정한다. 아직 켜지는 않는다."""
        self.name, self.command, self.log, self.process = name, command, log, None

    def start(self):
        """프로그램을 켠다."""
        self.log.parent.mkdir(parents=True, exist_ok=True)
        with self.log.open('w') as out:
            self.process = subprocess.Popen(self.command, stdout=out, stderr=subprocess.STDOUT,
                                            stdin=subprocess.DEVNULL, start_new_session=True)

    def dead(self):
        """켰는데 스스로 꺼졌으면 True를 반환한다."""
        return self.process is not None and self.process.poll() is not None

    def said(self, text):
        """켠 뒤의 출력에 text가 있으면 True를 반환한다."""
        return self.process is not None and self.log.exists() and text in self.log.read_text(errors='replace')

    def last_lines(self, count=6):
        """기록 파일의 마지막 몇 줄을 반환한다."""
        return self.log.read_text(errors='replace').strip().splitlines()[-count:] if self.log.exists() else []

    def stop(self):
        """이 프로그램이 켠 것만, 그 안에서 켜진 프로그램까지 끈다. Ctrl+C와 같은 신호부터 차례로 보낸다."""
        if self.process is None:
            return
        for number, wait in ((signal.SIGINT, 10), (signal.SIGTERM, 5), (signal.SIGKILL, 5)):
            if not self._send(number):
                break
            end = time.time() + wait
            while time.time() < end and self._send(0):
                self.process.poll()                    # 끝난 프로그램을 거둬야 목록에서 사라진다.
                time.sleep(0.1)
        self.process = None

    def _send(self, number):
        """함께 켜진 프로그램 모두에 신호를 보낸다. 0은 확인만 한다. 남은 것이 없으면 False를 반환한다."""
        try:
            os.killpg(self.process.pid, number)
            return True
        except ProcessLookupError:
            return False
