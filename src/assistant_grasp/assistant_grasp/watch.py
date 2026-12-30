"""로봇이 무엇을 계산하는지 RViz2 창에 그린다. 계산 기록(trace.py)과 로봇의 관절 값을 읽기만 하고, 로봇에 명령하지 않는다.

1. 카메라로 본 점들과 찾은 물건   2. 쥐는 방법 후보들과 뽑힌 하나   3. 부딪히지 않는 길을 찾아 뻗는 나무와 다듬은 길   4. 계획대로 가는 로봇(PLAN)
로봇이 연결돼 있으면 평소에는 지금 로봇(LIVE)을 그리고, 로봇이 움직이기 시작하면 계획을 보여 주던 중이라도 LIVE로 바꾼다.

사용: ./run.sh watch              창을 켜 두고 기다린다. 다른 터미널에서 real_test.sh, sim, full을 실행하면 보인다.
      ./run.sh watch pen [back]   로봇 없이 물건 하나를 계획하며 보여 준다. eraser, board_eraser, pen, book.
계산은 보통 몇 초 안에 끝나 눈으로 따라가기 어렵다. 그래서 실제 계산 기록을 몇 초로 늘려 그린다. 로봇 없이 볼 때의 점들은 가장 최근
실기 기록(records)의 사진에서 가져온다.
"""
import pickle
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np
import rclpy
from geometry_msgs.msg import Point, TransformStamped
from rclpy.qos import DurabilityPolicy, QoSProfile
from scipy.spatial.transform import Rotation
from sensor_msgs.msg import JointState, PointCloud2, PointField
from std_msgs.msg import ColorRGBA
from tf2_msgs.msg import TFMessage
from visualization_msgs.msg import Marker, MarkerArray

from .arm_shape import MESHES, PARTS
from .choose import load_scene
from .gripper import fingertip
from .reach import Scene, hand_of, links
from .record import load_config
from .trace import FOLDER, ON, note, tell

ROOT = Path(__file__).parents[1]
RVIZ = ROOT / 'config' / 'watch.rviz'
FRAME = 'base_link'
COLORS = np.array([[.55, .55, .55, .35], [.95, .2, .15, .8], [.25, .5, 1, .5], [.1, .9, .25, 1]])      # 안 닿음, 부딪힘, 건너뜀, 가능
SHOWN = 2400                        # 한 번에 그리는 후보 수
GRAIN = 4                           # 점구름의 점 간격(mm)
PATHS = 7.0                         # 비교한 이동들을 쌓아 그리는 시간(초)
APART = 25                          # 처음, 가운데, 끝이 모두 이만큼(mm) 안에서 겹치는 이동은 하나만 그린다.
MIDDLE = np.array([400.0, -220, 170])      # 화면 가운데에 두는 곳(mm)
PHOTOS = 12                         # 점구름에 겹쳐 두는 최근 사진 수
TREES = ((1, .6, .1), (.2, .7, 1))  # 출발 쪽, 도착 쪽 나무


def point(spot):
    """mm 좌표를 RViz의 점(m)으로 바꾼다."""
    return Point(x=float(spot[0]) / 1000, y=float(spot[1]) / 1000, z=float(spot[2]) / 1000)


def paint(color):
    """(r, g, b[, 투명도])를 색으로 바꾼다."""
    return ColorRGBA(r=float(color[0]), g=float(color[1]), b=float(color[2]), a=float(color[3]) if len(color) > 3 else 1.0)


class Board:
    """RViz에 그리는 곳. 이름마다 한 겹이고, 같은 이름으로 다시 그리면 바뀐다."""

    def __init__(self, node):
        """그림과 점들을 보낼 준비를 한다. 나중에 켠 창도 마지막 그림을 받는다."""
        keep = QoSProfile(depth=200, durability=DurabilityPolicy.TRANSIENT_LOCAL)
        self.node, self.layers = node, {}
        self.marks, self.points = node.create_publisher(MarkerArray, 'grasp/markers', keep), node.create_publisher(PointCloud2, 'grasp/cloud', QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL))
        self.photos, self.focus, self.aim = [], MIDDLE.copy(), MIDDLE
        self.eye = node.create_publisher(TFMessage, '/tf', 10)
        node.create_timer(.04, self.look)

    def look(self):
        """화면이 보는 곳을 aim까지 부드럽게 옮긴다."""
        self.focus += (self.aim - self.focus) * .08
        move = TransformStamped(child_frame_id='grasp_focus')
        move.header.frame_id, move.header.stamp = FRAME, self.node.get_clock().now().to_msg()
        move.transform.translation.x, move.transform.translation.y, move.transform.translation.z = (float(one) / 1000 for one in self.focus)
        move.transform.rotation.w = 1.0
        self.eye.publish(TFMessage(transforms=[move]))

    def draw(self, layer, marks):
        """겹 하나를 새 그림들로 바꾼다."""
        for number, mark in enumerate(marks):
            mark.ns, mark.id = layer, number
        gone = [Marker(ns=layer, id=number, action=Marker.DELETE) for number in range(len(marks), self.layers.get(layer, 0))]
        for mark in gone:
            mark.header.frame_id = FRAME
        self.layers[layer] = len(marks)
        self.marks.publish(MarkerArray(markers=[*marks, *gone]))

    def clear(self, *layers):
        """겹들을 지운다."""
        for layer in layers:
            self.draw(layer, [])

    def cloud(self, points, colors):
        """카메라가 본 점들을 앞의 사진들과 겹쳐, 책상 둘레만 고르게 솎아 보낸다."""
        low, high = [-150, -680, -30], [950, 330, 480]
        good = np.isfinite(points).all(-1) & (points > low).all(-1) & (points < high).all(-1)
        self.photos = [*self.photos, (points[good], colors[good])][-PHOTOS:]
        points, colors = (np.concatenate(part[::-1]) for part in zip(*self.photos))      # 겹치면 새 사진의 점을 남긴다.
        _, keep = np.unique((points // GRAIN).astype(int), axis=0, return_index=True)
        points, colors, good = points[keep], colors[keep], np.ones(len(keep), bool)
        data = np.zeros(int(good.sum()), [('x', '<f4'), ('y', '<f4'), ('z', '<f4'), ('rgb', '<u4')])
        for axis, name in enumerate('xyz'):
            data[name] = points[good][:, axis] / 1000
        blue, green, red = colors[good].astype(np.uint32).T
        data['rgb'] = red << 16 | green << 8 | blue
        message = PointCloud2(height=1, width=len(data), point_step=16, row_step=16 * len(data), is_dense=True, data=data.tobytes())
        message.header.frame_id, message.header.stamp = FRAME, self.node.get_clock().now().to_msg()
        message.fields = [PointField(name=name, offset=4 * k, datatype=6 if name == 'rgb' else 7, count=1) for k, name in enumerate(('x', 'y', 'z', 'rgb'))]
        self.points.publish(message)


def mark(kind, color=(1, 1, 1), scale=(1, 1, 1), pose=None, points=None, colors=None, text='', mesh=''):
    """그림 하나를 만든다. 크기와 위치는 mm로 받는다."""
    result = Marker(type=kind, color=paint(color), text=text)
    result.header.frame_id = FRAME
    result.scale.x, result.scale.y, result.scale.z = (float(one) if mesh else float(one) / 1000 for one in scale)
    result.pose.orientation.w = 1.0
    if pose is not None:
        result.pose.position = point(pose[:3, 3])
        turn = Rotation.from_matrix(pose[:3, :3]).as_quat()
        result.pose.orientation.x, result.pose.orientation.y, result.pose.orientation.z, result.pose.orientation.w = map(float, turn)
    if points is not None:
        result.points = [point(one) for one in points]
    if colors is not None:
        result.colors = [paint(one) for one in colors]
    if mesh:
        result.mesh_resource, result.mesh_use_embedded_materials = f'file://{mesh}', mesh.suffix == '.dae'
    return result


def at(*spot):
    """돌리지 않은 자세."""
    pose = np.eye(4)
    pose[:3, 3] = spot
    return pose


def robot(joints, width):
    """관절 각도와 벌린 폭에서 로봇과 그리퍼 그림들을 만든다."""
    frames, hand = links(joints)[0], hand_of(joints)[0]
    marks = [mark(Marker.CYLINDER, (.85, .85, .85), (130, 130, 100), at(0, 0, 50))]
    for frame, names in zip(frames, PARTS):
        marks += [mark(Marker.MESH_RESOURCE, (0, 0, 0, 0), (.001,) * 3, frame, mesh=MESHES / f'm0609/MF0609_{name}.dae') for name in names]
    palm, tip = np.eye(4), fingertip(float(np.clip(width, 0, 100)))
    palm[:3, :3], palm[2, 3] = [[0, -1, 0], [1, 0, 0], [0, 0, 1]], 28
    marks.append(mark(Marker.MESH_RESOURCE, (.3, .3, .35), (1, 1, 1), frames[5] @ palm, mesh=MESHES / 'rg2/base_link.stl'))
    for side in (1, -1):
        marks.append(mark(Marker.CUBE, (.75, .8, .2), (15, 20, 40), hand @ at(side * (width / 2 + 7.5), 0, tip - 20)))
        marks.append(mark(Marker.LINE_STRIP, (.35, .35, .4), (18, 0, 0), None,
                          [(hand @ [side * (width / 2 + 10), 0, tip - 42, 1])[:3], (hand @ [side * 22, 0, -105, 1])[:3]]))
    return marks


def outline(center, half, turn):
    """상자 하나를 옅은 선으로 그린다."""
    corners = np.array([[x, y, z] for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)]) * half @ turn.T + center
    pairs = [(a, b) for a in range(8) for b in range(a + 1, 8) if bin(a ^ b).count('1') == 1]
    return mark(Marker.LINE_LIST, (.45, .6, .8, .35), (1.5, 0, 0), points=corners[np.array(pairs).ravel()])


def dots(pose, size, count=2500):
    """물건의 겉면을 고른 점들로 그린다."""
    r, half = np.random.default_rng(0), np.array(size, float) / 2
    area = np.array([half[1] * half[2], half[0] * half[2], half[0] * half[1]])
    axis, spots = r.choice(3, count, p=area / area.sum()), r.uniform(-1, 1, (count, 3)) * half
    spots[np.arange(count), axis] = r.choice([-1, 1], count) * half[axis]
    return mark(Marker.POINTS, (1, .8, .1), (3, 3, 0), points=spots @ pose[:3, :3].T + pose[:3, 3])


def claws(tips, into, sides, widths, which, color, wide=2):
    """후보들을 그리퍼 모양(ㄷ자와 손목 선)으로 그린다."""
    lines = []
    for one in which:
        end, back, across = tips[one], -into[one], sides[one] * (widths[one] / 2 + 5)
        lines += [end + across, end + across + back * 45, end - across, end - across + back * 45, end + across + back * 45, end - across + back * 45,
                  end + back * 45, end + back * 90]
    return mark(Marker.LINE_LIST, color, (wide, 0, 0), points=lines)


def heat(share):
    """0에서 1까지를 빨강, 노랑, 초록 순서의 색으로 바꾼다."""
    return (min(1, 2 - 2 * share), min(1, 2 * share), .15, 1)


class Watcher:
    """기록을 차례로 읽어 그린다. 새 계산이 시작되면 앞의 그림을 서둘러 끝낸다."""

    def __init__(self, board):
        """그릴 곳을 받는다."""
        self.board, self.waiting, self.thing = board, [], None
        self.running, self.playing, self.width = True, False, 96.0
        self.live, self.drawn, self.moved = None, None, 0.0          # 지금 관절 각도, 마지막으로 그린 각도, 마지막으로 움직인 시각
        board.node.create_subscription(JointState, load_config()['topics']['joints'], self.joints, 10)
        board.node.create_timer(.1, self.follow)
        scene = Scene(load_scene()['boxes'])
        board.draw('boxes', [outline(*one) for one in zip(scene.center, scene.half, scene.turn)])

    def joints(self, message):
        """로봇이 보낸 관절 각도를 받아 둔다."""
        found = dict(zip(message.name, message.position))
        now = np.array([found.get(f'joint_{number}', np.nan) for number in range(1, 7)])
        if np.isfinite(now).all():
            if self.live is not None and np.abs(now - self.live).max() > np.radians(.05):
                self.moved = time.time()
            self.live = now

    def moving(self):
        """실제 로봇이 조금 전까지 움직였으면 True다."""
        return time.time() - self.moved < .5

    def follow(self):
        """지금 로봇을 그린다. 멈춰 있을 때 계획을 보여 주는 중이면 비켜 준다."""
        if self.live is None or self.playing and not self.moving():
            return
        if self.drawn is None or np.abs(self.live - self.drawn).max() > np.radians(.1) or not self.board.layers.get('robot'):
            self.drawn = self.live
            self.board.draw('robot', robot(self.live, self.width))
            self.mode('LIVE', (.3, 1, .4))

    def mode(self, text, color):
        """그려진 로봇이 지금 로봇인지 계획인지 알린다."""
        self.board.draw('mode', [mark(Marker.TEXT_VIEW_FACING, color, (0, 0, 34), at(0, 0, 720), text=text)])

    def beat(self):
        """켜져 있다고 1초마다 알린다."""
        while self.running:
            ON.touch()
            time.sleep(1)

    def fetch(self):
        """새로 남은 기록을 모두 읽는다. 읽은 파일은 지운다."""
        for file in sorted(FOLDER.glob('*.pkl')):
            try:
                self.waiting.append(pickle.loads(file.read_bytes()))
            except (OSError, EOFError, pickle.UnpicklingError):
                pass
            file.unlink(missing_ok=True)

    def late(self):
        """새 계획이 시작돼 지금 그림을 끝내야 하면 True다."""
        self.fetch()
        return any(kind == 'grasps' for kind, _ in self.waiting)

    def step(self):
        """기다리는 기록 하나를 그린다. 계획이 이미 끝났으면 뽑히지 않은 길은 건너뛴다."""
        self.fetch()
        if not self.waiting:
            time.sleep(.1)
            return
        kind, values = self.waiting.pop(0)
        if kind == 'route':
            mission = next((one for name, one in self.waiting if name == 'mission'), None)
            if mission is not None and not self.used(values['path'], mission):
                return
        getattr(self, kind)(**values)

    @staticmethod
    def used(path, mission):
        """찾은 길이 마지막 계획에 쓰였으면 True다."""
        return path is not None and any(one is not None and len(one) == len(path) and np.allclose(one, path) for _, one, _ in mission['steps'])

    def cloud(self, points, colors):
        """카메라가 본 점들."""
        self.board.cloud(points, colors)

    def grasps(self, pose, size, boxes, state, tips, into, sides, widths, moves, best):
        """후보가 만들어지고, 걸러지고, 점수로 좁혀져 하나가 남는 과정을 차례로 그린다."""
        self.board.clear('tree', 'nodes', 'path', 'robot', 'held', 'best', 'label', 'candidates', 'hands')
        self.board.draw('boxes', [outline(*one) for one in zip(boxes[1], boxes[2], boxes[3])])
        self.thing = (pose, np.array(size, float))
        self.board.aim = MIDDLE * .5 + pose[:3, 3] * .5              # 책상 전체가 보이게 절반만 따라간다.
        self.board.draw('thing', [dots(pose, size)])
        picks = np.random.default_rng(0).permutation(len(state))
        shown = np.concatenate([picks[state[picks] == value][:SHOWN // 4] for value in range(4)])
        shown = shown[np.argsort((tips[shown] - pose[:3, 3]) @ pose[:3, 0])]
        # 1. 물건의 한쪽 끝에서 다른 끝으로 훑으며 후보를 만든다.
        for share in np.linspace(0, 1, 25)[1:]:
            count = int(len(shown) * share)
            self.board.draw('candidates', [mark(Marker.POINTS, scale=(4, 4, 0), points=tips[shown[:count]], color=(.9, .9, .9, .8))])
            self.board.draw('hands', [claws(tips, into, sides, widths, shown[max(0, count - 12):count], (1, 1, 1, .9))])
            self.label(pose, f'SAMPLE\n{int(len(state) * share)}')
            time.sleep(.07)
        # 2. 까닭마다 걸러낸다. 떨어지는 후보는 그리퍼 모양으로 한 번 보여 주고 지운다.
        for value, name in ((0, 'unreachable'), (1, 'collision'), (2, 'low-score')):
            out, left = shown[state[shown] == value], shown[state[shown] > value]
            if not len(out):
                continue
            colors = np.where((state[shown] == value)[:, None], COLORS[value], [.9, .9, .9, .5])[state[shown] >= value]
            self.board.draw('candidates', [mark(Marker.POINTS, scale=(5, 5, 0), points=tips[shown[state[shown] >= value]], colors=colors)])
            self.board.draw('hands', [claws(tips, into, sides, widths, out[:: max(1, len(out) // 40)], COLORS[value])])
            self.label(pose, f'REJECT:{name}\n-{int((state == value).sum())}')
            time.sleep(1.1)
            self.board.draw('candidates', [mark(Marker.POINTS, scale=(5, 5, 0), points=tips[left], color=(.9, .9, .9, .7))] if len(left) else [])
        if best is None:
            self.board.clear('hands', 'candidates')
            self.label(pose, 'NO-GRASP')
            return
        # 3. 집는 법마다 놓는 자세까지의 이동을 붙여, 한 쌍으로 비교한다.
        self.compare(*moves, lambda some, color: claws(tips, into, sides, widths, some, color))
        # 4. 하나를 고른다.
        hand, width, score, _ = best
        end = hand[:3, 3] + hand[:3, 2] * fingertip(width)
        self.board.clear('candidates', 'hands')
        self.board.draw('best', [claws(end[None], hand[None, :3, 2], hand[None, :3, 0], np.array([width]), [0], (.1, 1, .3), 7),
                                 mark(Marker.ARROW, (1, .1, .6), (6, 14, 20), points=[end - hand[:3, 2] * 190, end - hand[:3, 2] * 95]),
                                 mark(Marker.SPHERE, (1, .1, .6), (14, 14, 14), at(*end))])
        self.label(pose, f'GRASP\nx={end[0]:.0f},y={end[1]:.0f},z={end[2]:.0f}mm\nscore={score:.2f}')
        time.sleep(1.5)

    def compare(self, starts, ends, kinds, which, scores, total, claw):
        """집는 법과 거기서 놓는 자세까지의 이동을 한 쌍으로 PATHS초 동안 쌓아 그리고, 가능한 쌍을 점수로 좁혀 하나를 남긴다.

        which는 이동마다의 집는 후보 번호이고, claw(번호들, 색)는 그 후보의 그리퍼 모양을 만든다.
        """
        share = np.linspace(0, 1, 13)[:, None, None]
        arcs = hand_of((starts * (1 - share) + ends * share).reshape(-1, 6))[:, :3, 3].reshape(13, -1, 3).transpose(1, 0, 2)
        order = np.lexsort((-scores, -kinds))                        # 겹치면 가능하고 점수가 높은 쪽을 남긴다.
        _, keep = np.unique((arcs[order][:, [0, 6, 12]] // APART).reshape(len(order), -1), axis=0, return_index=True)
        keep = np.random.default_rng(0).permutation(order[keep])
        self.board.clear('hands', 'candidates')
        self.board.aim = MIDDLE

        def lines(some, wide, color):
            """이동들을 선으로 만든다. color는 이동마다의 색이다."""
            points = np.stack([arcs[some][:, :-1], arcs[some][:, 1:]], 2).reshape(-1, 3)
            return mark(Marker.LINE_LIST, scale=(wide, 0, 0), points=points, colors=np.repeat(color, 24, 0))
        batches, done = np.array_split(keep, min(40, max(1, len(keep)))), 0
        for number, batch in enumerate(batches):
            self.board.draw(f'arc{number}', [lines(batch, 2, COLORS[kinds[batch]] * [1, 1, 1, .75])])
            self.board.draw('hands', [claw(which[[one]], COLORS[kinds[one]]) for one in batch[:12]])
            done += len(batch)
            self.say(f'GRASP+PATH\n{int(total * done / len(keep))}/{total}')
            time.sleep(PATHS / len(batches))
        self.board.clear('hands', *[f'arc{number}' for number in range(len(batches))])
        good = order[kinds[order] == 3]
        for count in (60, 25, 10, 3, 1):
            if count > 1 and len(good) <= count // 3:
                continue
            some = good[:count]
            colors = np.array([(*heat(one)[:3], .9) for one in scores[some] / max(scores[good[0]], 1e-6)])
            self.board.draw('arc0', [lines(some, 3 if count > 3 else 6, colors)])
            self.board.draw('hands', [claw(which[[one]], tuple(color)) for one, color in zip(some, colors)])
            self.say(f'SCORE\n{len(some)}/{len(good)}-pairs')
            time.sleep(1.0)
        self.board.clear('arc0')

    def label(self, pose, text):
        """물건 위에 글자를 띄운다. RViz가 빈칸을 아주 넓게 그려 줄을 나눠 적는다."""
        self.board.draw('label', [mark(Marker.TEXT_VIEW_FACING, (1, 1, 1), (0, 0, 26), at(*(pose[:3, 3] + [0, 0, 230])), text=text)])

    def route(self, trees, path, found, missed=(), checked=0):
        """양쪽에서 가지가 하나씩 자라다가 만나고, 이어진 길을 그린다."""
        spots = [hand_of(nodes)[:, :3, 3] for nodes, _ in trees]
        total = sum(len(one) for one in spots)
        bad = hand_of(np.array(missed).reshape(-1, 6))[:, :3, 3] if len(missed) else None
        self.board.aim = MIDDLE
        for share in np.linspace(0, 1, min(60, max(total, 2)))[1:] if trees else []:
            lines, heads = [], []
            for ends, (_, parents), color in zip(spots, trees, TREES):
                count = max(1, int(np.ceil(len(ends) * share)))
                heads += [mark(Marker.SPHERE_LIST, (*color, .9), (7, 7, 7), points=ends[:count]), mark(Marker.SPHERE, color, (18, 18, 18), at(*ends[count - 1]))]
                if count > 1:
                    pairs = np.stack([ends[1:count], ends[np.array(parents[1:count], int)]], 1).reshape(-1, 3)
                    lines.append(mark(Marker.LINE_LIST, (*color, .9), (3, 0, 0), points=pairs))
            if missed:                                               # 부딪혀 버린 가지
                lines.append(mark(Marker.LINE_LIST, (.95, .2, .15, .55), (2, 0, 0), points=bad[:2 * max(1, int(len(missed) * share))]))
            self.board.draw('tree', lines)
            self.board.draw('nodes', heads)
            self.say(f'RRT-Connect\n{int(checked * share)}-poses-checked')
            time.sleep(.06)
        if not found:
            self.say('NO-PATH\nnext-grasp')
            time.sleep(.6)
            return
        dense = np.concatenate([np.linspace(a, b, 20) for a, b in zip(path[:-1], path[1:])])
        self.board.draw('path', [mark(Marker.LINE_STRIP, (.1, 1, .3), (9, 0, 0), points=hand_of(dense)[:, :3, 3])])
        self.say('PATH')
        time.sleep(.7 if trees else .2)
        self.board.clear('tree', 'nodes')

    def say(self, text):
        """로봇 위쪽에 글자를 띄운다."""
        self.board.draw('label', [mark(Marker.TEXT_VIEW_FACING, (1, 1, 1), (0, 0, 34), at(400, -150, 620), text=text)])

    def mission(self, thing, steps, grasp, place, size):
        """정한 계획을 처음부터 끝까지 로봇 그림으로 빠르게 보여 준다. 새 계산이 시작되면 그만둔다."""
        self.board.clear('candidates', 'hands', 'tree', 'nodes', 'label')
        self.board.aim = MIDDLE
        self.playing, self.drawn = True, None
        self.mode('PLAN', (1, .8, .2))
        try:
            self.play(steps, grasp, place, size)
        finally:
            self.playing = False

    def play(self, steps, grasp, place, size):
        """계획의 단계들을 차례로 그린다. 실제 로봇이 움직이면 그만두고 비켜 준다."""
        width, held, now = self.width, False, None
        pose = self.thing[0] if self.thing else None
        for name, path, wide in steps:
            if path is None:
                width = self.width = wide
                if grasp is not None and name in ('쥐기', '놓기'):
                    held = name == '쥐기'
                if now is not None:
                    self.board.draw('robot', robot(now, width))
                time.sleep(.3)
                continue
            dense = [np.linspace(a, b, max(2, int(np.degrees(np.abs(b - a).max()) / 2.5) + 1))[1:] for a, b in zip(path[:-1], path[1:])]
            dense = np.concatenate([path[:1], *dense])
            if len(path) < 40:
                self.board.draw('path', [mark(Marker.LINE_STRIP, (.1, 1, .3), (6, 0, 0), points=hand_of(dense)[:, :3, 3])])
            for now in dense[::max(1, len(dense) // 45)]:
                if self.moving():
                    return
                self.board.draw('robot', robot(now, width))
                if held:
                    pose = hand_of(now)[0] @ np.linalg.inv(grasp)
                    self.board.draw('thing', [dots(pose, size)])
                time.sleep(.04)
            if self.late():
                return
        if grasp is None:
            self.board.draw('thing', [dots(place, size)])


def demo(name, back):
    """로봇 없이 물건 하나를 계획한다. 계산 과정은 보는 창으로 간다. 점들은 가장 최근 실기의 책상 스캔에서 가져온다."""
    from .locate import cloud, steady
    from .real import read_shots
    from .record import load_config
    scans = sorted(ROOT.glob('records/*_session/photos/*전체*')) or sorted(ROOT.glob('records/*_session/photos/*'))
    for image, depths, lens, _, camera in read_shots(scans[-1], load_config()) if scans else []:
        note('cloud', points=cloud(steady(depths), lens, camera)[::3, ::3].astype(np.float32), colors=image[::3, ::3])
        time.sleep(.3)
    from .replay import plan
    mission = plan(name, back)
    tell(mission)


def main():
    """RViz2를 띄우고, 끝낼 때까지 기록을 그린다."""
    names = [one for one in sys.argv[1:] if one in ('eraser', 'board_eraser', 'pen', 'book')]
    FOLDER.mkdir(mode=0o700, exist_ok=True)
    for old in [*FOLDER.glob('*.pkl'), *FOLDER.glob('*.part')]:
        old.unlink(missing_ok=True)
    rclpy.init()
    node = rclpy.create_node('grasp_watch')
    watcher = Watcher(Board(node))
    window = subprocess.Popen(['rviz2', '-d', str(RVIZ)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    threading.Thread(target=watcher.beat, daemon=True).start()
    threading.Thread(target=rclpy.spin, args=(node,), daemon=True).start()
    print('계산 과정 창을 띄웠습니다. 창을 닫거나 Ctrl+C를 누르면 끝납니다', flush=True)
    try:
        time.sleep(4 if names else 0)                                # 창이 뜬 뒤에 시작한다.
        if names:
            threading.Thread(target=demo, args=(names[0], int('back' in sys.argv)), daemon=True).start()
        while window.poll() is None:
            watcher.step()
    except KeyboardInterrupt:
        pass
    finally:
        watcher.running = False
        ON.unlink(missing_ok=True)
        if window.poll() is None:
            window.terminate()
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == '__main__':
    main()
