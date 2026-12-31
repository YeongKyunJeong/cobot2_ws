"""잡을 곳과 길을 계산하는 과정을 몇 초로 늘려 차례로 보여 준다.

입력은 plan_trace.py가 추린 계산, 출력은 SceneView에 그리는 점과 선이다. 화면에는 늘 지금 단계 하나만 있고,
백엔드가 그 계산을 끝난 것으로 보면 바로 사라진다.
"""
import time

import numpy as np
from PyQt5.QtCore import QLineF, QPointF, Qt
from PyQt5.QtGui import QColor, QPen

GREY, BAD, SKIP, GOOD = '#8c9ab3', '#d8392f', '#2a78d6', '#008300'      # 안 닿음, 부딪힘, 건너뜀, 가능
STATES = (GREY, BAD, SKIP, GOOD)
NAMES = ('팔이 안 닿음', '부딪힘', '건너뜀', '가능')
GRASPS, ROUTE, AGAIN, STRAIGHT = 6.0, 1.8, 1.0, 0.6      # 후보 고르기, 길 찾기, 다른 길 더 찾기, 곧장 가는 길을 보여 주는 시간(초)


def seconds(item):
    """계산 하나를 보여 줄 시간을 반환한다."""
    if item['kind'] == 'grasps':
        return GRASPS
    return STRAIGHT if not item['trees'] else ROUTE if item.get('turn', 1) == 1 else AGAIN


class CalcShow:
    """계산들을 차례로 보여 준다. 새 물건의 계산이 오면 하던 것을 버리고 그것부터 보여 준다."""

    def __init__(self):
        """빈 채로 시작한다."""
        self.items, self.order, self.begin = {}, [], 0

    def follow(self, numbers):
        """백엔드가 지금 하고 있다고 한 계산만 남기고, 아직 받지 않은 번호를 반환한다."""
        now = self.playing()
        if numbers[:1] != self.order[:1]:
            self.begin = time.monotonic()
        elif now and now[2] in numbers:            # 앞의 것이 빠져도 보고 있던 것부터 이어서 보인다.
            before = sum(seconds(self.items[number]) for number in numbers[:numbers.index(now[2])] if number in self.items)
            self.begin = time.monotonic() - before - now[1] * seconds(now[0])
        self.order = list(numbers)
        self.items = {number: item for number, item in self.items.items() if number in numbers}
        return [number for number in numbers if number not in self.items]

    def add(self, number, item):
        """받은 계산을 더한다. 다 보여 준 뒤에 온 것은 지금부터 보인다."""
        if number not in self.order:
            return
        done = sum(map(seconds, self.items.values()))
        self.begin = max(self.begin, time.monotonic() - done)
        self.items[number] = item

    def playing(self):
        """지금 보일 (계산, 0~1의 진행, 번호)를 반환한다. 다 보였으면 None이다."""
        passed = time.monotonic() - self.begin
        for number in self.order:
            if number not in self.items:
                return None
            length = seconds(self.items[number])
            if passed < length:
                return self.items[number], passed / length, number
            passed -= length
        return None


def draw(painter, flat, item, share):
    """계산 하나의 지금 단계를 그리고 설명 문장을 반환한다. flat은 입체의 점을 화면의 점으로 바꾸는 함수다."""
    return (draw_grasps if item['kind'] == 'grasps' else draw_route)(painter, flat, item, share)


def dots(painter, spots, color, size=4):
    """점들을 한 색으로 찍는다."""
    painter.setPen(QPen(QColor(color), size, Qt.SolidLine, Qt.RoundCap))
    painter.drawPoints([QPointF(*spot) for spot in spots]) if len(spots) else None


def segments(painter, pairs, color, wide=1.0):
    """선분들을 한 색으로 긋는다."""
    painter.setPen(QPen(QColor(color), wide))
    painter.drawLines([QLineF(*a, *b) for a, b in pairs]) if len(pairs) else None


def draw_grasps(painter, flat, item, share):
    """후보를 만들고, 까닭마다 거르고, 이동까지 비교해 하나를 고르는 순서로 그린다."""
    counts, spots, states = item['counts'], flat(item['dots']), np.array(item['states'])
    if share < 0.2:
        dots(painter, spots[:int(len(spots) * share / 0.2) + 1], '#10203f')
        return f'잡을 곳 후보 {sum(counts):,}개를 만드는 중'
    if share < 0.5:
        for state, color in enumerate(STATES):
            dots(painter, spots[states == state], color)
        return '후보 거르기 · ' + ' · '.join(f'{name} {count:,}' for name, count in zip(NAMES, counts) if count)
    if share < 0.8:
        arcs = flat(item['arcs']) if item['arcs'] else np.zeros((0, 9, 2))
        shown = int(len(arcs) * (share - 0.5) / 0.3) + 1
        for arc, state in zip(arcs[:shown], item['usable']):
            segments(painter, list(zip(arc, arc[1:])), STATES[state], 2 if state == 3 else 1)
        return f"집는 법과 옮기는 길 {item['pairs']:,}쌍을 비교하는 중"
    if item['best'] is None:
        return '집고 놓을 수 있는 방법을 찾지 못했습니다'
    hand, half = np.array(item['best']['hand']), item['best']['width'] / 2 + 5
    claw = flat((hand @ np.array([[side, 0, depth, 1] for side, depth in (
        (half, 0), (half, -45), (-half, -45), (-half, 0), (0, -45), (0, -110))]).T).T)
    segments(painter, [(claw[0], claw[1]), (claw[1], claw[2]), (claw[2], claw[3]), (claw[4], claw[5])], GOOD, 4)
    return f"고른 방법 · 점수 {item['best']['score']:.2f} · 폭 {item['best']['width']:.0f}mm"


def draw_route(painter, flat, item, share):
    """출발과 도착 쪽에서 가지를 뻗다가 만나 이어진 길을 그린다."""
    if item['trees'] and share < 0.7:
        part = share / 0.7
        segments(painter, flat(item['missed'][:int(len(item['missed']) * part)]) if item['missed'] else [], BAD)
        for tree, color in zip(item['trees'], ('#eda100', SKIP)):
            shown = tree[:int(len(tree) * part) + 1]
            segments(painter, flat(shown) if shown else [], color, 2)
        return f"{'부딪히지 않는 길을' if item.get('turn', 1) == 1 else '더 나은 길이 있는지'} 찾는 중 · 자세 {int(item['checked'] * part):,}개 확인"
    if not item['path']:
        return '이번에는 길을 찾지 못했습니다'
    for other in item.get('others', ()):
        line = flat(other)
        segments(painter, list(zip(line, line[1:])), GREY, 2)
    path = flat(item['path'])
    segments(painter, list(zip(path, path[1:])), GOOD, 4)
    if item.get('others'):
        return f"찾은 길 {len(item['others']) + 1}개 가운데 팔이 가장 적게 도는 길을 골랐습니다"
    return '길을 찾았습니다' if item['trees'] else '막힌 것이 없어 바로 갑니다'
