"""관리자 앱 안에 로봇, 포인트클라우드, 물건, 계산 과정, 계획한 길을 입체로 그린다.

입력은 motion.py가 보낸 한 순간의 모습, 출력은 화면이다. 끌면 돌아가고 휠로 크기를 바꾼다. 다른 창이나
그래픽 장치 없이 그리도록 모델 파일을 성기게 줄여 직접 칠한다. 길이는 mm다.
"""
import struct
import xml.etree.ElementTree as ElementTree
from functools import cache
from pathlib import Path

import numpy as np
from PyQt5.QtCore import QPointF, QRectF, Qt, QTimer
from PyQt5.QtGui import QColor, QImage, QPainter, QPen, QPolygonF
from PyQt5.QtWidgets import QSizePolicy, QWidget

from .arm import frames
from .cloud import POINT
from .operator_calc import CalcShow, draw
from .sim_scene import LINK_MESHES, robot_poses

MESHES = Path(__file__).parents[1] / 'meshes'
GRAIN = 12.0                               # 이 크기(mm) 안의 꼭짓점들을 하나로 합쳐 면의 수를 줄인다.
CENTER = np.array([350.0, -170, 330])      # 화면 가운데에 두는 곳
VIEW = (-62.0, 24.0, 0.82)                 # 처음 보는 방향(도), 높이(도), 확대
LIGHT = np.array([0.35, -0.5, 0.8]) / np.linalg.norm([0.35, -0.5, 0.8])
BACK, DESK, LINE = '#f4f7fc', '#e3e9f3', '#a9b5c9'
ROUTE, TARGET, THING, GOAL = '#2a78d6', '#d8392f', '#eda100', '#8a5200'
HAND = {'hand': 'base_link', 'outer': 'outer_knuckle', 'inner': 'inner_knuckle', 'finger': 'inner_finger'}


def read_dae(name):
    """M0609 모델 파일에서 세모들의 꼭짓점 (N, 3, 3)을 mm로 읽는다."""
    root = ElementTree.parse(MESHES / f'm0609/MF0609_{name}.dae').getroot()
    tag, found = root.tag.split('}')[0] + '}', {}
    for shape in root.iter(tag + 'geometry'):
        spots = next(one for one in shape.iter(tag + 'float_array') if 'position' in one.get('id'))
        spots = np.array(spots.text.split(), float).reshape(-1, 3)
        part = next(shape.iter(tag + 'triangles'))
        step = max(int(one.get('offset')) for one in part.findall(tag + 'input')) + 1
        numbers = np.array(part.find(tag + 'p').text.split(), int)[::step]
        found[shape.get('id')] = spots[numbers].reshape(-1, 3, 3)
    parts = []
    for node in root.iter(tag + 'node'):
        for one in node.findall(tag + 'instance_geometry'):
            matrix = node.find(tag + 'matrix')
            place = np.eye(4) if matrix is None else np.array(matrix.text.split(), float).reshape(4, 4)
            parts.append(found[one.get('url')[1:]] @ place[:3, :3].T + place[:3, 3])
    return np.concatenate(parts)


def read_stl(name):
    """RG2 모델 파일에서 세모들의 꼭짓점 (N, 3, 3)을 mm로 읽는다."""
    data = (MESHES / f'rg2/{name}.stl').read_bytes()
    row = np.dtype([('normal', '<3f4'), ('spots', '<9f4'), ('extra', '<u2')])
    return np.frombuffer(data[84:], row, struct.unpack('<I', data[80:84])[0])['spots'].reshape(-1, 3, 3) * 1000.0


def coarse(triangles):
    """가까운 꼭짓점을 합쳐, 찌그러진 세모와 겹친 세모를 뺀 나머지를 반환한다."""
    spots = triangles.reshape(-1, 3)
    _, which, count = np.unique((spots // GRAIN).astype(int), axis=0, return_inverse=True, return_counts=True)
    which = which.ravel()
    merged = np.stack([np.bincount(which, spots[:, axis]) for axis in range(3)], 1) / count[:, None]
    corners = which.reshape(-1, 3)
    flat = (corners == np.roll(corners, 1, 1)).any(1)
    corners = corners[~flat]
    _, keep = np.unique(np.sort(corners, 1), axis=0, return_index=True)
    return merged[corners[keep]]


@cache
def robot_parts():
    """로봇 부품마다 (이름, 세모들, 색)을 반환한다. 처음 한 번만 파일을 읽는다."""
    parts = [(f'arm_{number + 1}', coarse(np.concatenate([read_dae(name) for name in names])), (236, 240, 247))
             for number, names in enumerate(LINK_MESHES)]
    parts.append(('hand', coarse(read_stl('base_link')), (92, 104, 128)))
    for side in ('left', 'right'):
        parts += [(f'{side}_{name}', coarse(read_stl(HAND[name])), (92, 104, 128) if name != 'finger' else (45, 55, 80))
                  for name in ('outer', 'inner', 'finger')]
    base = np.linspace(0, 2 * np.pi, 17)
    ring = np.stack([65 * np.cos(base), 65 * np.sin(base)], 1)
    side = [[(*a, 0), (*b, 0), (*b, 100)] for a, b in zip(ring, ring[1:])] + [
        [(*a, 0), (*b, 100), (*a, 100)] for a, b in zip(ring, ring[1:])]
    return [('base', np.array(side, float), (236, 240, 247)), *parts]


def corners(size):
    """가운데가 0인 상자의 꼭짓점 여덟 개를 반환한다."""
    return np.array([[x, y, z] for x in (-.5, .5) for y in (-.5, .5) for z in (-.5, .5)]) * size


EDGES = [(a, b) for a in range(8) for b in range(a + 1, 8) if bin(a ^ b).count('1') == 1]
SIDES = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]


class SceneView(QWidget):
    """로봇의 한 순간을 입체로 보여 준다."""

    def __init__(self):
        """기본 방향에서 시작한다."""
        super().__init__(objectName='scene')
        self.moment, self.view, self.grabbed = None, list(VIEW), None
        self.points, self.colors = np.zeros((0, 3)), np.zeros((0, 3), np.uint8)
        self.drawn, self.calc = (None, None), CalcShow()   # drawn은 마지막으로 그린 (조건, 점들의 그림)
        self.timer = QTimer(self)                          # 계산 과정을 보이는 동안에만 돈다.
        self.timer.setInterval(50)
        self.timer.timeout.connect(self.update)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMinimumSize(420, 300)
        self.setCursor(Qt.OpenHandCursor)
        self.setToolTip('끌면 돌아가고, 휠로 크기를 바꿉니다. 두 번 누르면 처음 방향으로 돌아갑니다.')

    def show_moment(self, moment):
        """그릴 모습을 바꾼다."""
        self.moment = moment
        self.update()

    def show_cloud(self, data):
        """점들을 바꾼다. data는 cloud.pack이 만든 바이트다. 앞의 점은 남기지 않는다."""
        rows = np.frombuffer(data or b'', POINT)
        self.points, self.colors, self.drawn = rows['spot'].astype(float), rows['color'], (None, None)
        self.update()

    def follow_calc(self, numbers):
        """지금 하는 계산만 남기고, 백엔드에서 받아야 할 번호를 반환한다."""
        missing = self.calc.follow(numbers)
        self.timer.start() if numbers else self.timer.stop()
        return missing

    def mousePressEvent(self, event):
        """돌리기를 시작한다."""
        self.grabbed = event.pos()

    def mouseMoveEvent(self, event):
        """끈 만큼 보는 방향을 돌린다."""
        if self.grabbed is not None:
            moved, self.grabbed = event.pos() - self.grabbed, event.pos()
            self.view[0] -= moved.x() * 0.4
            self.view[1] = min(89.0, max(2.0, self.view[1] + moved.y() * 0.4))
            self.update()

    def mouseReleaseEvent(self, event):
        """돌리기를 끝낸다."""
        self.grabbed = None

    def mouseDoubleClickEvent(self, event):
        """처음 방향과 크기로 되돌린다."""
        self.view = list(VIEW)
        self.update()

    def wheelEvent(self, event):
        """크기를 바꾼다."""
        self.view[2] = min(4.0, max(0.5, self.view[2] * 1.0015 ** event.angleDelta().y()))
        self.update()

    def _axes(self):
        """화면의 오른쪽, 위, 보는 사람 쪽 방향을 반환한다."""
        around, up = np.radians(self.view[:2])
        toward = np.array([np.cos(around) * np.cos(up), np.sin(around) * np.cos(up), np.sin(up)])
        right = np.array([-np.sin(around), np.cos(around), 0])
        return right, np.cross(toward, right), toward

    def flat(self, points):
        """입체의 점들을 화면의 점으로 바꾼다. 점이 없으면 빈 배열을 반환한다."""
        if not len(points):
            return np.zeros((0, 2))
        right, up, _ = self._axes()
        zoom = min(self.width() / 1350, self.height() / 980) * self.view[2]
        points = np.asarray(points, float)[..., :3] - CENTER
        return np.stack([self.width() / 2 + points @ right * zoom, self.height() / 2 - points @ up * zoom], -1)

    def paintEvent(self, event):
        """책상, 길, 물건, 로봇 순서로 그린다."""
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(BACK))
        painter.setRenderHint(QPainter.Antialiasing)
        moment = self.moment
        if not moment or moment['joints'] is None and not len(self.points):
            painter.setPen(QColor('#4a5a78'))
            painter.drawText(self.rect(), Qt.AlignCenter, (moment or {}).get('empty', '로봇 자세를 받지 못했습니다'))
            return
        if len(self.points):
            painter.drawImage(0, 0, self._cloud())
        for box in () if len(self.points) else moment['boxes'] or [[385, -3, -10, 1070, 648, 20]]:
            if box[5] > 300 and box[3] > 500:              # 책상은 윗면만 얇게 그린다.
                box = [*box[:2], box[2] + box[5] / 2 - 10, *box[3:5], 20]
            self._box(painter, corners(box[3:]) + box[:3], DESK if box[5] > 0 and box[3] > 150 and box[4] > 150 else None, LINE)
        self._blocks(painter, moment.get('blocks') or ())
        if moment.get('place'):
            self._box(painter, corners(np.array([90, 60, 0])) + [*moment['place'], 2], None, GOAL, Qt.DashLine, 2)
        item = moment['item']
        if item:
            self._box(painter, corners(item['size']) @ np.array(item['goal'])[:3, :3].T + np.array(item['goal'])[:3, 3],
                      None, GOAL, Qt.DashLine, 2)
        if item and not item['held']:
            self._item(painter, item)
        now = self.calc.playing()
        if not now:
            self._route(painter, moment['route'])
        if moment['joints'] is not None:
            self._robot(painter, moment)
        if item and item['held']:
            self._item(painter, item)
        if item and item['grasp'] and not item['held']:
            self._target(painter, np.array(item['grasp']))
        self._names(painter, moment)
        if now:
            self._caption(painter, draw(painter, self.flat, *now[:2]))

    def _caption(self, painter, text):
        """지금 무엇을 계산하는지 왼쪽 위에 적는다."""
        box = QRectF(painter.fontMetrics().boundingRect(self.rect(), Qt.AlignLeft, text)).adjusted(-10, -6, 10, 6)
        box.moveTo(10, 10)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor('#0b1738'))
        painter.drawRoundedRect(box, 4, 4)
        painter.setPen(QColor('#ffffff'))
        painter.drawText(box.adjusted(10, 6, 0, 0), Qt.AlignLeft, text)

    def _cloud(self):
        """점들을 먼 것부터 찍은 그림을 반환한다. 방향과 크기가 그대로면 앞의 그림을 쓴다."""
        wide, high = self.width(), self.height()
        wanted = (wide, high, *self.view)
        if self.drawn[0] != wanted:
            order = np.argsort(self.points @ self._axes()[2])
            spots, paint = self.flat(self.points[order]).astype(int), self.colors[order]
            canvas = np.empty((high, wide, 3), np.uint8)
            canvas[:] = QColor(BACK).getRgb()[:3]
            size = 2 if self.view[2] < 1.6 else 3
            keep = ((spots >= 0) & (spots < (wide - size, high - size))).all(1)
            (x, y), paint = spots[keep].T, paint[keep]
            for right in range(size):
                for down in range(size):
                    canvas[y + down, x + right] = paint
            self.drawn = wanted, QImage(canvas.tobytes(), wide, high, wide * 3, QImage.Format_RGB888).copy()
        return self.drawn[1]

    def _box(self, painter, spots, fill, line, style=Qt.SolidLine, wide=1):
        """상자 하나를 그린다. fill이 없으면 모서리만 그린다."""
        spots = self.flat(spots)
        if fill:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(fill))
            for side in SIDES:
                painter.drawPolygon(QPolygonF([QPointF(*spots[number]) for number in side]))
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor(line), wide, style))
        for a, b in EDGES:
            painter.drawLine(QPointF(*spots[a]), QPointF(*spots[b]))

    def _blocks(self, painter, boxes):
        """피해 갈 물건을 비치는 빨간 상자로 그린다."""
        color = QColor(TARGET)
        color.setAlpha(36)
        for box in boxes:
            self._box(painter, corners(box[3:]) + box[:3], color, TARGET, wide=2)

    def _names(self, painter, moment):
        """피해 갈 물건과 놓을 곳의 이름을 로봇에 가리지 않게 맨 위에 적는다."""
        named = []                     # 물건 하나가 여러 상자로 나뉘므로 가장 높은 곳에만 적는다.
        for box in sorted(moment.get('blocks') or (), key=lambda box: -box[5]):
            if all(np.hypot(box[0] - other[0], box[1] - other[1]) > 120 for other in named):
                named.append(box)
        for box in named:
            self._tag(painter, [*box[:2], box[2] + box[5] / 2], f'피할 물건 · 높이 {box[5]:.0f}mm', TARGET)
        if moment.get('place'):
            self._tag(painter, [*moment['place'], 0], '대신 놓을 곳', GOAL)

    def _tag(self, painter, spot, text, color):
        """입체의 한 점 위에 글을 적는다."""
        at = self.flat([spot])[0]
        box = QRectF(painter.fontMetrics().boundingRect(text)).adjusted(-6, -3, 6, 3)
        box.moveCenter(QPointF(at[0], at[1] - 18))
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(color))
        painter.drawRoundedRect(box, 3, 3)
        painter.setPen(QColor('#ffffff'))
        painter.drawText(box, Qt.AlignCenter, text)

    def _item(self, painter, item):
        """다루는 물건을 그린다."""
        pose, color = np.array(item['pose']), QColor(THING)
        color.setAlpha(60 if len(self.points) and not item['held'] else 150)
        self._box(painter, corners(item['size']) @ pose[:3, :3].T + pose[:3, 3], color, GOAL)

    def _route(self, painter, route):
        """지금 단계에서 손끝이 지나갈 길과 도착할 곳을 그린다."""
        if not route:
            return
        spots = [QPointF(*one) for one in self.flat(route)]
        painter.setPen(QPen(QColor(ROUTE), 3))
        painter.drawPolyline(QPolygonF(spots))
        painter.setBrush(QColor('#ffffff'))
        painter.drawEllipse(spots[-1], 5, 5)

    def _target(self, painter, hand):
        """잡을 곳과 손이 들어가는 방향을 그린다."""
        tail, tip = (QPointF(*one) for one in self.flat([hand[:3, 3] - hand[:3, 2] * 110, hand[:3, 3]]))
        painter.setPen(QPen(QColor(TARGET), 2, Qt.DashLine))
        painter.drawLine(tail, tip)
        painter.setPen(QPen(QColor('#ffffff'), 2))
        painter.setBrush(QColor(TARGET))
        painter.drawEllipse(tip, 6, 6)

    def _robot(self, painter, moment):
        """로봇 부품을 먼 것부터 칠한다."""
        width = 0.096 if moment['width'] is None else min(max(moment['width'], 0), 100) / 1000
        poses, shapes, paints = {'base': np.eye(4), **robot_poses(frames(np.radians(moment['joints'])), width)}, [], []
        for name, triangles, color in robot_parts():
            pose = poses[name]
            shapes.append(triangles @ pose[:3, :3].T + pose[:3, 3] * 1000)
            paints.append(np.tile(color, (len(triangles), 1)))
        shapes, paints, toward = np.concatenate(shapes), np.concatenate(paints), self._axes()[2]
        normals = np.cross(shapes[:, 1] - shapes[:, 0], shapes[:, 2] - shapes[:, 0])
        normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-9)
        front = normals @ toward > 0
        shapes, paints, normals = shapes[front], paints[front], normals[front]
        shades = (paints * (0.55 + 0.45 * np.clip(normals @ LIGHT, 0, 1))[:, None]).astype(int).tolist()
        spots = self.flat(shapes).tolist()
        painter.setRenderHint(QPainter.Antialiasing, False)
        for number in np.argsort(shapes.mean(1) @ toward).tolist():
            color = QColor(*shades[number])
            painter.setPen(color)
            painter.setBrush(color)
            painter.drawPolygon(QPolygonF([QPointF(*spot) for spot in spots[number]]))
        painter.setRenderHint(QPainter.Antialiasing)
