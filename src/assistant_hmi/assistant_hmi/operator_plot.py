"""시간에 따라 바뀌는 값을 선으로 그린다. 입력은 motion.py가 보낸 그래프 값이다."""
from bisect import bisect_left
from datetime import datetime

import numpy as np
from PyQt5.QtCore import QPointF, QRectF, Qt
from PyQt5.QtGui import QColor, QPainter, QPen, QPolygonF
from PyQt5.QtWidgets import QSizePolicy, QWidget

COLORS = ('#2a78d6', '#1baf7a', '#eda100', '#008300', '#4a3aa7', '#e34948')     # 축마다 늘 같은 색
INK, GRID = '#4a5a78', '#dfe5ef'
LEFT, RIGHT, TOP, BOTTOM = 58, 16, 34, 26
BREAK = 5.0                                # 이 시간(초)보다 오래 비면 선을 잇지 않는다.


def ticks(low, high, count=4):
    """low와 high 사이의 읽기 쉬운 눈금들을 반환한다."""
    raw = max(high - low, 1e-9) / count
    size = 10 ** np.floor(np.log10(raw))
    step = size * next(one for one in (1, 2, 5, 10) if one * size >= raw * 0.999)
    return [float(value) for value in np.arange(np.ceil(low / step), np.floor(high / step) + 1) * step + 0.0]


class Plot(QWidget):
    """축마다 선 하나를 그리고, 마우스를 올리면 그때의 값을 보여 준다."""

    def __init__(self):
        """빈 그래프로 시작한다."""
        super().__init__(objectName='plot')
        self.names, self.unit, self.span, self.mark = (), '', None, None
        self.times, self.values = np.zeros(0), np.zeros((0, 1))
        self.pointer, self.empty = None, '값이 없습니다'
        self.setMouseTracking(True)
        self.setMinimumHeight(170)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def show_values(self, chart, names, unit, span=None, mark=None, empty='값이 없습니다'):
        """그릴 값을 바꾼다. span은 보일 시간 범위, mark는 세로줄로 표시할 시각이다."""
        self.names, self.unit, self.span, self.mark, self.empty = names, unit, span, mark, empty
        self.times = np.array(chart['times'] if chart else [])
        self.values = np.array(chart['values'] if chart else [], float).reshape(len(self.times), len(names) or 1)
        self.update()

    def mouseMoveEvent(self, event):
        """가리킨 곳을 기억한다."""
        self.pointer = event.pos()
        self.update()

    def leaveEvent(self, event):
        """마우스가 나가면 값 표시를 지운다."""
        self.pointer = None
        self.update()

    def paintEvent(self, event):
        """눈금, 선, 축 이름, 가리킨 때의 값을 그린다."""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        font = painter.font()
        font.setPixelSize(12)
        painter.setFont(font)
        area = QRectF(LEFT, TOP, self.width() - LEFT - RIGHT, self.height() - TOP - BOTTOM)
        if not len(self.times):
            painter.setPen(QColor(INK))
            painter.drawText(self.rect(), Qt.AlignCenter, self.empty)
            return
        begin, end = self.span or (self.times[0], self.times[-1])
        end = max(end, begin + 1)
        low, high = min(0, self.values.min()), max(0, self.values.max())
        room = max((high - low) * 0.08, 0.05)
        low, high = low - room * (low < 0), high + room

        def spot(at, value):
            """시각과 값을 화면의 점으로 바꾼다."""
            return QPointF(area.left() + (at - begin) / (end - begin) * area.width(),
                           area.bottom() - (value - low) / (high - low) * area.height())
        for value in ticks(low, high):
            y = spot(begin, value).y()
            painter.setPen(QPen(QColor(INK if value == 0 else GRID), 1))
            painter.drawLine(QPointF(area.left(), y), QPointF(area.right(), y))
            painter.setPen(QColor(INK))
            painter.drawText(QRectF(0, y - 9, LEFT - 8, 18), Qt.AlignRight | Qt.AlignVCenter, f'{value:g}')
        pattern = '%H:%M:%S' if end - begin < 3600 else '%m-%d %H:%M'
        for share in (0, .25, .5, .75, 1):
            x, side = area.left() + share * area.width(), {0: Qt.AlignLeft, 1: Qt.AlignRight}.get(share, Qt.AlignHCenter)
            box = QRectF(x - (0 if share == 0 else 100 if share == 1 else 50), area.bottom() + 5, 100, 18)
            painter.drawText(box, side | Qt.AlignVCenter, datetime.fromtimestamp(begin + share * (end - begin)).strftime(pattern))
        breaks = np.flatnonzero(np.diff(self.times) > max(BREAK, 3 * (end - begin) / 400)) + 1
        painter.save()
        painter.setClipRect(area.adjusted(-1, -1, 1, 1))
        for axis in range(self.values.shape[1]):
            painter.setPen(QPen(QColor(COLORS[axis]), 2))
            for part in np.split(np.arange(len(self.times)), breaks):
                points = [spot(self.times[number], self.values[number, axis]) for number in part]
                painter.drawPolyline(QPolygonF(points)) if len(points) > 1 else painter.drawPoint(points[0])
                painter.setBrush(QColor(COLORS[axis]))
                for number, point in zip(part, points):    # 값이 드물게 온 곳은 받은 때를 점으로 표시한다.
                    if number and self.times[number] - self.times[number - 1] > (end - begin) / 100:
                        painter.drawEllipse(point, 2, 2)
        painter.restore()
        near = None
        if self.pointer and area.contains(QPointF(self.pointer)):
            at = begin + (self.pointer.x() - area.left()) / area.width() * (end - begin)
            near = min(max(bisect_left(self.times, at), 0), len(self.times) - 1)
            if near and at - self.times[near - 1] < self.times[near] - at:
                near -= 1
        for at in (self.mark, None if near is None else self.times[near]):
            if at is not None:
                painter.setPen(QPen(QColor(INK), 1, Qt.DashLine))
                painter.drawLine(QPointF(spot(at, 0).x(), area.top()), QPointF(spot(at, 0).x(), area.bottom()))
        self._legend(painter, near)

    def _legend(self, painter, near):
        """축 이름과 값을 위쪽에 적는다. 가리킨 곳이 있으면 그때, 없으면 마지막 값이다."""
        row = self.values[-1 if near is None else near]
        x = LEFT
        for name, value, color in zip(self.names, row, COLORS):
            painter.setPen(QPen(QColor(color), 3))
            painter.drawLine(QPointF(x, 15), QPointF(x + 14, 15))
            painter.setPen(QColor('#10203f'))
            text = f'{name} {value:.1f}'
            painter.drawText(QPointF(x + 19, 19), text)
            x += 34 + max(painter.fontMetrics().horizontalAdvance(text), 58)
        painter.setPen(QColor(INK))
        painter.drawText(QPointF(x, 19), self.unit if near is None else
                         f"{self.unit} · {datetime.fromtimestamp(self.times[near]).strftime('%m-%d %H:%M:%S')}")
