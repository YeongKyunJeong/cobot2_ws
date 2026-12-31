"""모드 1(scripts/route_run.py)이 지금 무엇을 피해 가는지를 그 기록(log/route_run.log)에서 읽는다.

출력은 관리자 앱의 카메라 화면이 쓰는 할 일 이름, 설명, 새로 발견한 물건의 상자, 놓을 곳이다. 프로그램이 이 PC에서
돌고 있는 동안과 끝난 뒤 HOLD초까지만 내보내 지난 물건이 화면에 남지 않게 한다. 길이는 mm다.
"""
import re
import time
from pathlib import Path

LOG = Path(__file__).resolve().parents[3] / 'log/route_run.log'
HOLD, CHECK = 20.0, 1.0           # 끝난 뒤에도 보일 시간, 돌고 있는지 다시 볼 간격(초)
TAIL = 20000                      # 기록의 끝에서 이만큼(바이트)만 읽는다.
TASKS = {'look': '책상 살피기', 'eraser': '지우개 갖다주기', 'eraser_return': '지우개 정리', 'pen': '펜 갖다주기',
         'pen_return': '펜 정리', 'book': '책 꺼내기', 'board': '판 지우기', 'scan': '책 훑으며 찍기', 'write': '판서',
         'resume': '지우개 내려놓기', 'home': 'HOME으로 가기'}
START = re.compile(r'실행: route_run (\w+)')
THING = re.compile(r'새 물건\((-?\d+), (-?\d+)\)\S*: 크기 (\d+) x (\d+), 높이 (\d+) mm')
COUNT = re.compile(r'새 물건 상자 (\d+)개')
SPOT = re.compile(r'대략 위치: X (-?\d+), Y (-?\d+) mm')
LOOKED = 'last_look.png'           # 책상을 다 살피면 나오는 줄
PLACE = re.compile(r'옆의 빈 자리 X (-?\d+), Y (-?\d+) mm')
STOP = re.compile(r'중단: (.+)')


def is_running():
    """이 PC에서 route_run.py가 돌고 있는지 반환한다."""
    for path in Path('/proc').glob('[0-9]*/cmdline'):
        try:
            if any(word.endswith(b'route_run.py') for word in path.read_bytes().split(b'\0')[:3]):
                return True
        except OSError:                            # 보는 사이에 끝난 프로그램
            continue
    return False


def parse(text):
    """기록에서 마지막 실행의 내용을 읽는다. 실행을 찾지 못하면 None이다."""
    starts = list(START.finditer(text))
    if not starts:
        return None
    begin, text = text[:starts[-1].start()].rsplit('\n', 1)[-1].strip(), text[starts[-1].start():]     # begin은 시작한 때다.
    count, place, stop = COUNT.search(text), PLACE.search(text), STOP.search(text)
    blocks = [[x, y, high / 2, wide, deep, high] for x, y, wide, deep, high in (map(int, found) for found in THING.findall(text))]
    note = '책상을 살피는 중' if count is None else f'새 물건 {count[1]}개를 피해 갑니다' if int(count[1]) else '길을 막는 새 물건이 없습니다'
    if place:
        note += ' · 놓을 곳이 막혀 옆의 빈 자리에 놓습니다'
    spot = SPOT.search(text)
    return {'job': [starts[-1][1], begin], 'looked': LOOKED in text and not stop,
            'spot': [int(spot[1]), int(spot[2])] if spot else None, 'title': TASKS.get(starts[-1][1], starts[-1][1]), 'note': stop[1] if stop else note, 'tone': 'warn' if stop else '',
            'blocks': blocks, 'place': [int(place[1]), int(place[2])] if place else None}


class RouteLog:
    """기록을 바뀌었을 때만 다시 읽는다."""

    def __init__(self, path=LOG, running=is_running):
        """기록 파일과, 돌고 있는지 알아보는 함수를 정한다."""
        self.path, self.running = path, running
        self.checked = self.alive = self.changed = 0.0      # 돌고 있는지 본 때, 마지막으로 돌고 있던 때, 읽은 기록의 때
        self.last = None

    def now(self):
        """지금 하는 일을 반환한다. 돌고 있지 않으면 None이다."""
        at = time.monotonic()
        if at - self.checked > CHECK or not self.checked:
            self.checked = at
            if self.running():
                self.alive = at
        if not self.alive or at - self.alive > HOLD:
            return None
        try:
            changed = self.path.stat().st_mtime
            if changed != self.changed:
                with self.path.open('rb') as file:
                    file.seek(max(0, self.path.stat().st_size - TAIL))
                    self.last, self.changed = parse(file.read().decode(errors='ignore')), changed
        except OSError:
            return None
        return self.last
