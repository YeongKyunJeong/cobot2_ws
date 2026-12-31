"""로봇이 판을 찍으면 카메라 화면의 왼쪽을 잠시 보드 판정으로 바꾼다. 다 보이면 영상으로 돌아간다.

입력은 board_watch.py가 만든 단계별 그림과 설명, 출력은 지금 보일 그림 하나다.
"""
from PyQt5.QtCore import QTimer
from PyQt5.QtGui import QPixmap

STEP_MS, RESULT_MS = 1500, 5000      # 계산 단계 하나와 판정 결과를 보이는 시간


class BoardShow:
    """판정 한 번을 처음부터 끝까지 한 번만 보여 준다."""

    def __init__(self, api, changed):
        """changed는 보일 것이 바뀔 때마다 부를 함수다."""
        self.api, self.changed = api, changed
        self.name, self.found, self.pictures, self.number = '', None, {}, None      # number는 지금 단계. 보이지 않으면 None이다.
        self.timer = QTimer()
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.next)

    def follow(self, found):
        """백엔드가 새 판정을 알리면 그림을 받기 시작한다. 이미 보인 것은 다시 보이지 않는다."""
        if not found or found['id'] == self.name:
            return
        self.stop()
        self.name, self.found, self.pictures = found['id'], found, {}
        for number in range(len(found['steps'])):
            self.api.picture(f"motion/board/{self.name}/{number}",
                             lambda data, error, name=self.name, number=number: self.got(name, number, data, error))

    def got(self, name, number, data, error):
        """그림을 모은다. 모두 오면 첫 단계부터 보인다. 하나라도 받지 못하면 영상을 그대로 둔다."""
        picture = QPixmap()
        if name != self.name or not self.found or error or not picture.loadFromData(data):
            return
        self.pictures[number] = picture
        if len(self.pictures) == len(self.found['steps']):
            self.number = -1
            self.next()

    def next(self):
        """다음 단계로 넘어간다. 결과까지 보였으면 끝낸다."""
        last = len(self.found['steps']) - 1
        if self.number >= last:
            return self.stop()
        self.number += 1
        self.timer.start(RESULT_MS if self.number == last else STEP_MS)
        self.changed()

    def stop(self):
        """보이던 것을 끝내고 영상으로 돌아간다."""
        self.timer.stop()
        shown, self.number, self.found = self.number is not None, None, None
        if shown:
            self.changed()

    def now(self):
        """지금 보일 (그림, 단계 제목, 설명, 색)을 반환한다. 보일 것이 없으면 None이다."""
        if self.number is None:
            return None
        steps = self.found['steps']
        title, text = steps[self.number]
        done = self.number == len(steps) - 1
        return self.pictures[self.number], title if done else f'{self.number + 1}/{len(steps)} {title}', text, self.found['tone'] if done else ''
