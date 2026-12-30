"""학생 웹의 버튼으로 로봇 드라이버와 카메라를 켜고 끈다.

입력은 켜기와 끄기 요청, 출력은 화면에 보일 상태다. run_device.sh를 별도 프로그램으로 띄우며, 로봇을 움직이는
명령은 보내지 않는다. 켜졌는지는 프로그램이 떴는지가 아니라 ROS에서 실제로 보이는지로 판단한다.
백엔드를 꺼도 켠 장비는 그대로 두고, 다시 켜면 번호 파일을 보고 이어서 관리한다.
"""
import asyncio
import logging
import os
import signal
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).parents[1]
SCRIPT, FOLDER = ROOT / 'run_device.sh', ROOT / 'run'
NAMES = {'robot': '로봇', 'camera': '카메라'}
SLOW = 40.0                                           # 이만큼(초) 지나도 연결되지 않으면 확인할 것을 알린다.
WAITS = ((signal.SIGINT, 12), (signal.SIGTERM, 5), (signal.SIGKILL, 3))      # 끄는 신호와 기다리는 시간
HINTS = {'robot': '오래 걸리고 있어요. 펜던트에 제어권 요청 창이 떴으면 승인해 주세요.',
         'camera': '오래 걸리고 있어요. 카메라의 USB 선을 다시 꽂아 보세요.'}
MOCK = '모의 실행에서는 실제 로봇과 카메라를 켜지 않아요. 백엔드를 --manager로 켜면 쓸 수 있어요.'


class DeviceError(ValueError):
    """지금은 켜거나 끌 수 없을 때 낸다."""


class Devices:
    """로봇과 카메라의 실행을 관리한다. sensors가 없으면(모의 실행) 모든 요청을 거절한다."""

    def __init__(self, sensors, is_busy, on_change, script=SCRIPT, folder=FOLDER):
        """is_busy는 로봇이 일하는 중이면 이유를, 아니면 빈 문자열을 반환하는 함수다."""
        self.sensors, self.is_busy, self.on_change = sensors, is_busy, on_change
        self.script, self.folder = script, folder
        self.children, self.started, self.stopping, self.errors = {}, {}, set(), {}
        self.shown, self.watcher = None, None

    def start(self):
        """백엔드가 켜질 때 부른다. 상태를 1초마다 확인해 바뀌면 화면에 알린다."""
        if self.sensors:
            self.watcher = asyncio.create_task(self._watch())

    async def close(self):
        """확인만 끝낸다. 켠 장비는 끄지 않는다."""
        if self.watcher:
            self.watcher.cancel()
            await asyncio.gather(self.watcher, return_exceptions=True)
            left = [NAMES[name] for name in NAMES if self._process(name)]
            if left:
                logging.warning('%s 연결은 그대로 켜 두었습니다. 백엔드를 다시 켜면 버튼으로 끌 수 있습니다.', ', '.join(left))

    async def _watch(self):
        """상태가 바뀌었을 때만 화면에 알린다."""
        while True:
            view = self.view()
            if view != self.shown:
                self.shown = view
                self.on_change()
            await asyncio.sleep(1)

    def _process(self, name):
        """우리가 켠 프로그램의 번호를 반환한다. 꺼졌으면 None이다."""
        child = self.children.get(name)
        if child:
            return child.pid if child.poll() is None else None
        try:
            number = int((self.folder / f'{name}.pid').read_text())
            return number if (self.folder / f'{name}.start').read_text() == born(number) else None
        except (OSError, ValueError):
            return None

    def view(self):
        """장비마다 {name, state, message}를 반환한다. state는 OFF, STARTING, ON, STOPPING, ERROR다."""
        return {'available': self.sensors is not None, 'message': '' if self.sensors else MOCK,
                'items': {name: self._state(name) for name in NAMES}}

    def _state(self, name):
        """장비 하나의 상태를 정한다."""
        def result(state, message=''):
            """화면에 보낼 모양으로 묶는다."""
            return {'name': NAMES[name], 'state': state, 'message': message}
        if not self.sensors:
            return result('OFF')
        running, sending = self._process(name), self.sensors.connected(name)
        if name in self.stopping:
            return result('STOPPING')
        if running:
            if sending:
                return result('ON')
            waited = time.monotonic() - self.started.setdefault(name, time.monotonic())
            return result('STARTING', HINTS[name] if waited > SLOW else '')
        if sending:
            return result('ON', '다른 터미널에서 켠 장비예요. 켠 곳에서 끌 수 있어요.')
        if self.children.pop(name, None):          # 켜는 중이거나 쓰는 중에 스스로 꺼졌다.
            self.errors[name] = self._last_words(name)
        return result('ERROR', self.errors[name]) if name in self.errors else result('OFF')

    def _last_words(self, name):
        """프로그램이 남긴 마지막 줄을 반환한다."""
        lines = (self.folder / f'{name}.log').read_text(encoding='utf-8', errors='replace').split('\n')
        return next((line.strip()[:200] for line in reversed(lines) if line.strip()), '') or '연결이 끊겼어요'

    async def switch(self, name, on):
        """장비를 켜거나 끈다. 켜기는 시작만 하고 바로 반환하며, 끄기는 꺼질 때까지 기다린다."""
        if not self.sensors:
            raise DeviceError(MOCK)
        state = self._state(name)['state']
        if name in self.stopping:
            raise DeviceError(f'{NAMES[name]} 연결을 끄는 중이에요')
        self.turn_on(name, state) if on else await self.turn_off(name, state)
        self.on_change()

    def turn_on(self, name, state):
        """꺼져 있을 때만 새로 켠다. 이미 켜졌거나 켜는 중이면 아무것도 하지 않는다."""
        if state in ('ON', 'STARTING'):
            return
        self.errors.pop(name, None)
        self.folder.mkdir(exist_ok=True)
        with (self.folder / f'{name}.log').open('w', encoding='utf-8') as log:
            child = subprocess.Popen([str(self.script), name], stdin=subprocess.DEVNULL, stdout=log,
                                     stderr=subprocess.STDOUT, start_new_session=True)
        self.children[name], self.started[name] = child, time.monotonic()
        (self.folder / f'{name}.pid').write_text(str(child.pid))
        (self.folder / f'{name}.start').write_text(born(child.pid))

    async def turn_off(self, name, state):
        """우리가 켠 것만 끈다. 로봇이 일하는 중이면 거절한다."""
        number = self._process(name)
        if number is None:
            self.errors.pop(name, None)
            if state == 'ON':
                raise DeviceError(f'다른 터미널에서 켠 {NAMES[name]} 연결이에요. 켠 곳에서 꺼 주세요')
            return
        if state == 'ON' and (reason := await self.is_busy()):
            raise DeviceError(reason)
        self.stopping.add(name)
        self.on_change()
        try:
            for kind, seconds in WAITS:
                try:
                    os.killpg(number, kind)        # ros2 launch가 띄운 노드까지 함께 끈다.
                except ProcessLookupError:
                    break
                end = time.monotonic() + seconds
                while self._process(name) and time.monotonic() < end:
                    await asyncio.sleep(0.1)
                if not self._process(name):
                    break
            try:
                os.killpg(number, signal.SIGTERM)      # 먼저 꺼진 launch가 남긴 노드가 있으면 끈다.
            except ProcessLookupError:
                pass
            self.children.pop(name, None)
            (self.folder / f'{name}.pid').unlink(missing_ok=True)
        finally:
            self.stopping.discard(name)


def born(number):
    """프로그램이 시작한 때를 반환한다. 번호가 다른 프로그램에 다시 쓰였는지 구분한다."""
    try:
        return Path(f'/proc/{number}/stat').read_text().rsplit(')', 1)[1].split()[19]
    except OSError:
        return 'gone'
