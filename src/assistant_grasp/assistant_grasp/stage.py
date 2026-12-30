"""계획한 동작을 Gazebo의 물리 계산으로 실행해 본다. 실제 로봇과 ROS에는 접근하지 않는다.

팔은 여섯 관절을 속도 명령으로 움직이고, 손가락은 정한 힘으로 물건을 누른다. 물건은 마찰로만 붙어 있어 미끄러지거나
떨어질 수 있다. 책은 너비 방향의 띠들을 스프링으로 이어 휘게 한다(bend.py). 시험마다 물건의 위치, 마찰, 무게,
손끝 길이를 실제로 잰 오차만큼 흔들어 같은 계획이 몇 번 성공하는지 센다.
"""
import importlib
import multiprocessing
import os
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .arm_shape import MESHES, PARTS, hull_file
from .bend import hinge
from .choose import load_scene, wide_side
from .gripper import fingertip
from .reach import TIP, links
from .route import timed

# pgs는 빠른 근사 계산이라, 힘을 두 배로 쥐어도 물건이 손안에서 똑같이 서서히 밀렸다. dantzig는 정확하지만 넓은 면끼리
# 닿으면 힘이 몇 점에 몰린다. 그래서 고무캡의 닿는 자리를 나눠(pads) dantzig를 쓴다. 약하게 쥐면 공식대로 떨어진다.
SOLVER = '<dart><collision_detector>ode</collision_detector><solver><solver_type>dantzig</solver_type></solver></dart>'
STEP = .001
TORQUE = (163, 163, 96, 50, 50, 50)          # 관절이 낼 수 있는 힘(N·m). 부딪히면 이 힘까지만 밀고 뒤처진다.
CLOSING = 100.0                              # 손가락이 여닫히는 속도(mm/s). RG2 사양은 38~127
FINGER_MASS = .15
TIP_MODEL = 233.6                 # 모델 파일에서 그리퍼 뿌리부터 다 닫은 손끝까지. 실물은 고무캡이 있어 조금 길다.
STRIPS = 7                        # 책을 나누는 띠의 수
BEND = (13.46, 159.0)             # bend.fit()으로 사진에서 구한 (처지는 정도, 처진 길이 mm)


@dataclass
class Luck:
    """한 번의 시험에서 계획과 다르게 흔든 값들."""

    shift: np.ndarray = None      # 물건이 실제로 더 가 있는 거리(mm, 바닥 위)
    turn: float = 0.0             # 물건이 더 돌아간 각도(도)
    friction: float = .9          # 고무캡과 물건 사이의 마찰계수
    mass: float = 1.0             # 무게의 배수
    force: float = 1.0            # 잡는 힘의 배수
    tip: float = 0.0              # 손끝이 더 긴 정도(mm)
    lean: float = 0.0             # 옆 책이 수매씽 쪽으로 기운 각도(도)
    slide: float = .35            # 물건과 책상, 틀, 컵 사이의 마찰계수. 부딪치는 둘 가운데 작은 값이 쓰인다.
    com: float = None             # 책의 무게중심이 책등 쪽으로 쏠린 거리(mm). 없으면 설정값


def draw(seed, noise):
    """시험 번호에서 흔들 값을 뽑는다. 0번은 흔들지 않는다."""
    if seed == 0:
        return Luck(np.zeros(2))
    r = np.random.default_rng(seed)
    return Luck(r.normal(0, noise['place'], 2), r.normal(0, noise['turn']), r.uniform(.7, 1.1), r.uniform(.7, 1.4),
                r.uniform(.75, 1.25), r.normal(0, 1.5), slide=r.uniform(.2, .5))


def spell(matrix):
    """4×4 자세(mm)를 SDF의 pose 글자로 바꾼다."""
    r, p = matrix[:3, :3], matrix[:3, 3] / 1000
    pitch = np.arcsin(np.clip(-r[2, 0], -1, 1))
    if abs(r[2, 0]) < 1 - 1e-9:
        roll, yaw = np.arctan2(r[2, 1], r[2, 2]), np.arctan2(r[1, 0], r[0, 0])
    else:
        roll, yaw = 0.0, np.arctan2(-r[0, 1], r[1, 1])
    return ' '.join(f'{value:.7f}' for value in (*p, roll, pitch, yaw))


def box(name, size, pose=np.eye(4), friction=1.0, color='.7 .7 .7', solid=True):
    """상자 모양의 visual과 collision을 SDF로 쓴다. 길이는 mm다."""
    shape = f'<geometry><box><size>{" ".join(str(s / 1000) for s in size)}</size></box></geometry>'
    text = (f'<visual name="{name}_v"><pose>{spell(pose)}</pose>{shape}<material><ambient>{color} 1</ambient>'
            f'<diffuse>{color} 1</diffuse></material></visual>')
    if solid:
        text += (f'<collision name="{name}_c"><pose>{spell(pose)}</pose>{shape}<surface><friction><ode><mu>{friction}</mu>'
                 f'<mu2>{friction}</mu2></ode></friction></surface></collision>')
    return text


def rod(long, wide, friction, color='.9 .3 .5', gap=2):
    """둥근 막대를 gap(mm)마다 놓은 공으로 쓴다. 보이는 모양은 원기둥이다.

    상자를 겹친 각기둥은 손가락이 모서리를 만나면 미는 방향이 틀어져, 쥔 힘만으로 손가락이 펜을 뚫고 지나갔다.
    공은 어느 쪽에서 눌러도 미는 방향이 정확하다.
    """
    paint = f'<material><ambient>{color} 1</ambient><diffuse>{color} 1</diffuse></material>'
    text = (f'<visual name="rod"><pose>0 0 0 0 1.5707963 0</pose><geometry><cylinder><radius>{wide / 2000}</radius>'
            f'<length>{long / 1000}</length></cylinder></geometry>{paint}</visual>')
    reach = (long - wide) / 2
    for number, x in enumerate(np.linspace(-reach, reach, int(np.ceil(2 * reach / gap)) + 1)):
        text += (f'<collision name="b{number}"><pose>{x / 1000:.6f} 0 0 0 0 0</pose><geometry><sphere><radius>{wide / 2000}</radius>'
                 f'</sphere></geometry><surface><friction><ode><mu>{friction}</mu><mu2>{friction}</mu2></ode></friction></surface>'
                 f'</collision>')
    return text


def move(x=0, y=0, z=0):
    """옮기기만 하는 4×4 자세를 만든다."""
    pose = np.eye(4)
    pose[:3, 3] = x, y, z
    return pose


def body(mass, size):
    """상자의 질량과 관성을 SDF로 쓴다. size는 mm다."""
    x, y, z = np.maximum(np.array(size, float), 8) / 1000             # 너무 얇으면 계산이 불안정해 8mm로 본다.
    return (f'<inertial><mass>{mass}</mass><inertia><ixx>{mass * (y * y + z * z) / 12}</ixx><iyy>'
            f'{mass * (x * x + z * z) / 12}</iyy><izz>{mass * (x * x + y * y) / 12}</izz></inertia></inertial>')


def pads(side, round_thing):
    """손끝의 고무캡을 쓴다. 보이는 모양은 20×40mm 판이고, 닿는 곳은 힘이 나뉘는 자리가 정해지도록 잘게 나눈다.

    딱딱한 판끼리 맞닿으면 힘이 몇 점에 몰린 것으로 계산돼, 아무리 세게 쥐어도 물건이 돌거나 밀렸다. 고무는 눌리면서
    닿은 곳 전체로 힘을 나눈다. 둥근 막대는 가운데에서 5mm씩 떨어진 두 줄(고르게 눌릴 때 힘까지의 평균 거리)로,
    평평한 면은 두 줄의 돌기 여덟 개로 받는다. 돌기까지의 평균 거리는 고른 판이 버티는 비틀림과 비슷하다.
    """
    look = box('pad', (15, 20, 40), move(side * 7.5, 0, -20), color='.1 .1 .1', solid=False)
    if round_thing:
        return look + ''.join(box(f'pad{n}', (15, 4, 40), move(side * 7.5, y, -20), 5, '.1 .1 .1') for n, y in enumerate((-5, 5)))
    # 돌기 사이로 다른 물건이 파고들지 않게, 판은 1mm 뒤에 그대로 둔다.
    text = look + box('back', (14, 20, 40), move(side * 8, 0, -20), 5, '.1 .1 .1')
    for n, (y, z) in enumerate((y, z) for y in (-5, 5) for z in (-4, -15, -26, -37)):
        text += (f'<collision name="stud{n}"><pose>{side * .003} {y / 1000} {z / 1000} 0 0 0</pose><geometry><sphere><radius>.003</radius>'
                 '</sphere></geometry><surface><friction><ode><mu>5</mu><mu2>5</mu2></ode></friction></surface></collision>')
    return text


def part(name, hull, look, scale, pose=np.eye(4), color=None):
    """모델 파일로 보이고 볼록 껍질로 부딪히는 부품을 SDF로 쓴다."""
    where = f'<pose>{spell(pose)}</pose>'
    paint = f'<material><ambient>{color} 1</ambient><diffuse>{color} 1</diffuse></material>' if color else ''
    return (f'<collision name="{name}_c">{where}<geometry><mesh><uri>file://{hull}</uri></mesh></geometry></collision>'
            f'<visual name="{name}_v">{where}<geometry><mesh><uri>file://{look}</uri><scale>{scale} {scale} {scale}</scale></mesh>'
            f'</geometry>{paint}</visual>')


def robot(tip, round_thing=False):
    """팔, 그리퍼 몸통, 카메라, 두 손가락을 SDF로 쓴다. 손가락은 닫힐수록 손끝이 앞으로 나온다."""
    frames = links(np.zeros(6))[0]
    limits = [f'<limit><lower>-7</lower><upper>7</upper><effort>{effort}</effort></limit>' for effort in (*TORQUE, 1000000)]
    limit = limits[-1]
    text = f'<model name="robot"><joint name="base_joint" type="fixed"><parent>world</parent><child>base</child></joint>' \
           f'<link name="base">{box("base", (120, 120, 100), move(z=50), color=".9 .9 .9", solid=False)}</link>'
    parent = 'base'
    folder = Path(tempfile.gettempdir()) / 'grasp_hulls'
    turned = np.array([[0, -1, 0, 0], [1, 0, 0, 0], [0, 0, 1, TIP - TIP_MODEL], [0, 0, 0, 1.0]])     # 실물은 모델보다 90도 돌려 붙어 있다.
    look = [''.join(part(f'm{name}', hull_file(name, folder), MESHES / f'm0609/MF0609_{name}.dae', .001) for name in names) for names in PARTS]
    look[5] += (part('palm', hull_file('base_link', folder), MESHES / 'rg2/base_link.stl', 1, turned, '.3 .3 .35')
                + box('camera', (92, 28, 28), move(32, 77, 28), color='.6 .6 .6') + box('bracket', (40, 40, 10), move(20, 50, 10), color='.6 .6 .6'))
    for number, frame in enumerate(frames):
        text += (f'<link name="l{number + 1}"><pose>{spell(frame)}</pose><gravity>0</gravity>{body(1.0, (120, 120, 120))}{look[number]}'
                 f'</link><joint name="j{number + 1}" type="revolute"><parent>{parent}</parent><child>l{number + 1}</child>'
                 f'<axis><xyz>0 0 1</xyz>{limits[number]}</axis></joint>')
        parent = f'l{number + 1}'
    hand = frames[5] @ move(z=TIP + tip)
    text += (f'<link name="drop"><pose>{spell(hand)}</pose><gravity>0</gravity>{body(.3, (60, 60, 60))}</link>'
             f'<joint name="drop_joint" type="prismatic"><parent>l6</parent><child>drop</child><axis><xyz>0 0 1</xyz>{limit}</axis></joint>')
    for name, side in (('right', 1), ('left', -1)):
        text += (f'<link name="{name}"><pose>{spell(hand)}</pose><gravity>0</gravity>{body(FINGER_MASS, (40, 40, 60))}'
                 + pads(side, round_thing)
                 + box('bar', (14, 22, 60), move(side * 14, 0, -70), 1, '.35 .35 .4')
                 + f'</link><joint name="{name}_joint" type="prismatic"><parent>drop</parent><child>{name}</child><axis>'
                   f'<xyz>{side} 0 0</xyz>{limit}</axis></joint>')
    return text + '</model>'


def uneven(com, wide):
    """무게중심이 책등 쪽으로 com(mm)만큼 쏠리게 하는 띠마다의 무게 비율(합 1)."""
    middle = ((np.arange(STRIPS) + .5) / STRIPS - .5) * wide
    for slope in np.linspace(0, .2, 400):
        share = np.maximum(1 + slope * middle, .05)
        share /= share.sum()
        if share @ middle >= com:
            break
    return share


def book(size, pose, mass, friction, com=0.0):
    """책을 앞뒤 두 겹으로 나누고, 겹마다 너비 방향의 띠들을 스프링으로 이어 SDF로 쓴다. 두 겹은 책등에서만 붙어 있다.

    실제 책처럼 휘고, 책등이 아닌 쪽은 벌어진다. 띠는 책의 y축을 따라 놓이고 가장 큰 번호가 책등이다.
    """
    long, wide, thick = size
    strip = wide / STRIPS
    spring = hinge(*BEND, mass, wide, STRIPS) / 2                    # 겹마다 절반씩 버틴다.
    last, share = STRIPS - 1, uneven(com, wide)
    text = (f'<model name="thing"><pose>{spell(pose)}</pose><self_collide>true</self_collide><link name="s{last}">'
            f'<pose>{spell(move(y=(last + .5) * strip - wide / 2))}</pose>{body(mass * share[last], (long, strip, thick))}'
            f'{box("s", (long, strip, thick), friction=friction, color=".2 .5 .6")}</link>')
    for layer, z in (('s', -thick / 4), ('t', thick / 4)):
        for number in range(last - 1, -1, -1):
            y, before = (number + .5) * strip - wide / 2, f's{last}' if number == last - 1 else f'{layer}{number + 1}'
            text += (f'<link name="{layer}{number}"><pose>{spell(move(y=y, z=z))}</pose>{body(mass * share[number] / 2, (long, strip, thick / 2))}'
                     f'{box("s", (long, strip - .5, thick / 2 - .1), friction=friction, color=".95 .95 .97")}</link>'
                     f'<joint name="{layer}h{number}" type="revolute"><pose>{spell(move(y=strip / 2))}</pose><parent>{before}'
                     f'</parent><child>{layer}{number}</child><axis><xyz>1 0 0</xyz><limit><lower>-1.2</lower><upper>1.2</upper>'
                     f'</limit><dynamics><spring_reference>0</spring_reference><spring_stiffness>{spring}</spring_stiffness>'
                     f'<damping>{spring * .03}</damping></dynamics></axis></joint>')
    return text + '</model>'


def cup(spec, friction):
    """속이 빈 컵을 벽 12개와 바닥으로 쓴다."""
    x, y, _ = spec['center']
    height, radius = spec['size'][2], spec['size'][0] / 2
    text = f'<model name="cup"><pose>{x / 1000} {y / 1000} .0015 0 0 0</pose><link name="cup">{body(.25, (74, 74, 94))}'
    text += box('floor', (60, 60, 4), move(z=2), friction, color='.8 .3 .3')
    for number in range(12):
        angle = number * np.pi / 6
        pose = np.eye(4)
        pose[:2, :2] = [[np.cos(angle), -np.sin(angle)], [np.sin(angle), np.cos(angle)]]
        pose[:3, 3] = (radius - 1.5) * np.cos(angle), (radius - 1.5) * np.sin(angle), height / 2 + 2     # 바닥판만 책상에 닿게 한다.
        text += box(f'w{number}', (3, 2 * radius * np.tan(np.pi / 12), height), pose, friction, '.8 .3 .3')
    return text + '</link></model>'


def neighbor(name, spec, lean, friction):
    """밀리고 넘어질 수 있는 옆 책을 쓴다. lean(도)만큼 +y 쪽으로, 그쪽 아래 모서리를 바닥에 댄 채 기운다."""
    size, turn = np.array(spec['size'], float), np.radians(lean)
    c, s = np.cos(turn), np.sin(turn)
    pose = move(*spec['center'])
    pose[:3, :3] = [[1, 0, 0], [0, c, s], [0, -s, c]]
    corner = np.array([0, size[1] / 2, -size[2] / 2])
    pose[:3, 3] = spec['center'] + corner - pose[:3, :3] @ corner + [0, 0, .3]
    return (f'<model name="{name}"><pose>{spell(pose)}</pose><link name="{name}">{body(spec["mass"], size)}'
            f'{box(name, size, friction=friction, color=".6 .6 .65")}</link></model>')


def world(mission, config, luck):
    """시험 한 번의 배치 전체를 SDF 글자로 만든다."""
    text = ('<?xml version="1.0"?><sdf version="1.9"><world name="stage"><gravity>0 0 -9.81</gravity>'
            f'<physics name="p" type="dart"><max_step_size>{STEP}</max_step_size><real_time_factor>0</real_time_factor>'
            f'{SOLVER}</physics>'
            '<plugin filename="gz-sim-physics-system" name="gz::sim::systems::Physics"/>'
            '<plugin filename="gz-sim-scene-broadcaster-system" name="gz::sim::systems::SceneBroadcaster"/>'
            '<light type="directional" name="sun"><direction>-.3 .3 -1</direction></light>'
            '<model name="room"><static>true</static><link name="room">')
    hollow = mission.thing == 'pen'
    colors = {'desk': '.75 .6 .4', 'mat': '.5 .35 .2', 'board': '.95 .95 .95', 'student_desk': '.8 .65 .45'}
    for name, spec in config['boxes'].items():
        if name == 'cup' and hollow or spec.get('thing') or spec.get('mass'):
            continue
        pose = move(*spec['center'])
        yaw = np.radians(spec.get('yaw', 0))
        pose[:2, :2] = [[np.cos(yaw), -np.sin(yaw)], [np.sin(yaw), np.cos(yaw)]]
        text += box(name, spec['size'], pose, luck.slide, color=colors.get(name, '.6 .6 .65'))
    text += '</link></model>'
    for name, spec in config['boxes'].items():
        if spec.get('mass'):
            text += neighbor(name, spec, luck.lean if name == 'virgil' else 0, luck.slide)
    if hollow:
        text += cup(config['boxes']['cup'], luck.slide)
    thing, real = config['things'][mission.thing], mission.pick.copy()
    c, s = np.cos(np.radians(luck.turn)), np.sin(np.radians(luck.turn))
    real[:3, :3] = np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]]) @ real[:3, :3]
    real[:2, 3] += luck.shift
    real[2, 3] += .3
    mass = thing['mass'] * luck.mass
    if mission.thing == 'math_book':
        text += book(thing['size'], real, mass, luck.friction, thing.get('com', [0, 0, 0])[1] if luck.com is None else luck.com)
    else:
        look = box('s', thing['size'], friction=luck.friction, color='.9 .3 .5')
        if thing.get('round'):
            look = rod(*thing['size'][:2], luck.friction)
        text += (f'<model name="thing"><pose>{spell(real)}</pose><link name="s0">{body(mass, thing["size"])}'
                 f'{look}</link></model>')
    return text + robot(luck.tip, thing.get('round')) + '</world></sdf>'


class Player:
    """계획을 시간에 맞춰 명령으로 바꾼다. Gazebo가 계산 한 번마다 before를 부른다."""

    def __init__(self, mission, force, record=None, others=()):
        """동작 순서와 잡는 힘(N)을 받는다. record에는 그림을 그릴 간격(번)을 넣는다."""
        self.mission, self.force, self.count, self.ready = mission, force, 0, False
        self.steps, self.at, self.inside = mission.steps, 0, 0
        self.arm = next(step.path[0] for step in self.steps if step.path is not None)
        self.path, self.width, self.grip, self.done = None, 100.0, False, False
        self.states, self.record, self.frames = {}, record, []
        self.others, self.moved = others, {}                         # 밀릴 수 있는 주변 물건의 처음 자리와 옮겨진 거리
        self.push, self.wait, self.lag = 0.0, 0, 0.0                 # 손가락을 미는 힘, 여닫는 데 걸릴 시간, 팔이 뒤처진 각도(도)

    def find(self, ecm):
        """로봇의 관절과 물건을 찾아 읽기 준비를 한다."""
        from gz.sim8 import Joint, Link, Model, World, world_entity
        here = World(world_entity(ecm))
        model = Model(here.model_by_name(ecm, 'robot'))
        self.joints = [Joint(model.joint_by_name(ecm, name)) for name in
                       (*[f'j{k}' for k in range(1, 7)], 'drop_joint', 'right_joint', 'left_joint')]
        for joint in self.joints:
            joint.enable_position_check(ecm, True)
            joint.enable_velocity_check(ecm, True)
        thing = Model(here.model_by_name(ecm, 'thing'))
        names = [f's{k}' for k in range(STRIPS)] if self.mission.thing == 'math_book' else ['s0']
        self.parts = [Link(thing.link_by_name(ecm, name)) for name in names]
        self.loose = {name: Link(Model(here.model_by_name(ecm, name)).link_by_name(ecm, name)) for name in self.others}
        self.others = {name: self.spot(ecm, link) for name, link in self.loose.items()}
        start = [*self.arm, fingertip(90) / 1000, .045, .045]
        for joint, value in zip(self.joints, start):
            joint.reset_position(ecm, [float(value)])
        self.ready = True

    @staticmethod
    def spot(ecm, link):
        """물건 하나의 위치(mm)."""
        place = link.world_pose(ecm).pos()
        return np.array([place.x(), place.y(), place.z()]) * 1000

    def parts_now(self, ecm):
        """물건 조각들의 자세 (N, 4, 4)를 mm로 읽는다."""
        result = []
        for part in self.parts:
            pose = part.world_pose(ecm)
            matrix = np.eye(4)
            q = pose.rot()
            w, x, y, z = q.w(), q.x(), q.y(), q.z()
            matrix[:3, :3] = [[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                              [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                              [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]]
            matrix[:3, 3] = [pose.pos().x() * 1000, pose.pos().y() * 1000, pose.pos().z() * 1000]
            result.append(matrix)
        return np.array(result)

    def before(self, info, ecm):
        """지금 할 동작에 맞는 관절 속도와 손가락 힘을 보낸다."""
        if not self.ready:
            self.find(ecm)
            return
        self.count += 1
        now = [joint.position(ecm) for joint in self.joints]
        speed = [joint.velocity(ecm) for joint in self.joints]
        if any(not value for value in now) or any(not value for value in speed):
            return
        now, speed = np.array([value[0] for value in now]), np.array([value[0] for value in speed])
        if self.count > 300 and not self.done:                       # 처음 0.3초는 물건이 자리를 잡게 둔다.
            self.advance(ecm, now)
        # 팔은 정한 각도를 따라간다.
        self.lag = max(self.lag, float(np.degrees(np.abs(self.arm - now[:6]).max()))) if self.count > 300 else 0.0
        want = (self.arm - now[:6]) / STEP * .2
        for joint, value in zip(self.joints[:6], np.clip(want, -4, 4)):
            joint.set_velocity(ecm, [float(value)])
        # 두 손가락은 같은 거리만큼 벌어지고(가운데 맞춤), 누르는 힘은 정한 값을 넘지 않는다.
        gap, right, left = (now[7] + now[8]) * 1000, now[7], now[8]
        self.gap = gap
        drop = fingertip(float(np.clip(gap, 0, 100))) / 1000
        self.joints[6].set_velocity(ecm, [float(np.clip((drop - now[6]) / STEP * .2, -.5, .5))])
        limit = self.force if self.grip else 40.0
        # 정한 속도로 여닫다가, 막히면 정한 힘까지 누르는 힘을 올린다.
        slow = np.clip((self.width - gap) * 20, -CLOSING, CLOSING) - (speed[7] + speed[8]) * 1000
        self.push = float(np.clip(self.push + slow * .008, -limit, limit))
        pull = np.clip(self.push + slow * .04, -limit, limit)
        even = (right - left) * 8000 + (speed[7] - speed[8]) * 25
        self.joints[7].set_force(ecm, [float(pull - even)])
        self.joints[8].set_force(ecm, [float(pull + even)])
        if self.record and self.count % self.record == 0:
            self.frames.append((now.copy(), self.parts_now(ecm)))

    def advance(self, ecm, now):
        """동작 하나가 끝났으면 다음으로 넘어간다."""
        step = self.steps[self.at]
        if self.inside == 0:
            if step.path is not None:
                self.path = timed(step.path, smooth=step.smooth, pace=getattr(step, 'pace', None) or .25)
            else:
                self.grip = step.grip
                self.width = -40.0 if step.grip else step.width       # 쥘 때는 물건에 막힐 때까지 닫는다.
                self.wait = 500 + abs(self.gap - step.width) / CLOSING / STEP
        self.inside += 1
        if step.path is not None:
            self.arm = self.path[min(self.inside, len(self.path) - 1)]
            over = self.inside >= len(self.path) + 100
        else:
            over = self.inside >= self.wait
        if over:
            self.states[step.name] = (self.parts_now(ecm), float(self.gap))
            self.at, self.inside = self.at + 1, 0
            self.done = self.at >= len(self.steps)
            self.moved = {name: float(np.linalg.norm(self.spot(ecm, link) - self.others[name])) for name, link in self.loose.items()}


def play(job, window=None, linger=None):
    """시험 한 번을 실행하고 결과를 반환한다. job은 (동작, 설정, 시험 번호, 그림 간격)이다.

    window(Gazebo 창 프로그램)를 주면 실제 시간 속도로 천천히 돌고, 창이 닫히면 멈춘다.
    linger(초)를 주면 동작이 끝나고 그만큼 뒤에 창을 스스로 닫는다.
    """
    mission, config, seed, record = job
    if window is None:
        os.environ.update(GZ_PARTITION=f'grasp_{os.getpid()}', GZ_IP='127.0.0.1')
    importlib.import_module('gz.math7')          # 자세를 읽을 때 필요하다.
    from gz.common5 import set_verbosity
    from gz.sim8 import TestFixture
    set_verbosity(1)
    luck = seed if isinstance(seed, Luck) else draw(seed, config['noise'])
    path = f'/tmp/grasp_stage_{os.getpid()}.sdf'
    with open(path, 'w', encoding='utf-8') as file:
        file.write(world(mission, config, luck))
    player = Player(mission, config['things'][mission.thing]['force'] * luck.force, record,
                    [name for name, spec in config['boxes'].items() if spec.get('mass')])
    fixture = TestFixture(path)
    os.unlink(path)
    fixture.on_pre_update(player.before)
    fixture.finalize()
    server = fixture.server()
    if window is not None:
        show(server, player, window, linger)
    while window is None and not player.done and player.count < 90000:
        before = player.count
        server.run(True, 500, False)
        if player.count == before:
            raise RuntimeError('Gazebo가 배치를 읽지 못했습니다')
    server.run(True, 500, False)
    return {'seed': seed, 'luck': luck, 'states': player.states, 'seconds': player.count * STEP, 'frames': player.frames,
            'finished': player.done, 'lag': player.lag, 'moved': player.moved}


def show(server, player, window, linger=None, step=20):
    """창에 보이도록 실제 시간에 맞춰 step번씩 계산한다. 동작이 끝나도 창을 닫을 때까지 이어 간다."""
    wait = time.monotonic() + 8                                      # 창이 뜰 때까지 멈춘 채 기다린다.
    while time.monotonic() < wait and window.poll() is None:
        time.sleep(.2)
    name, last, ended = '', time.monotonic(), None
    while window.poll() is None:
        server.run(True, step, False)
        now = '끝' if player.done else player.steps[player.at].name
        if now != name:
            print('  ', now, flush=True)
            name = now
        if player.done and linger is not None:
            ended = ended or time.monotonic()
            if time.monotonic() - ended > linger:
                window.terminate()
                window.wait()
        last += step * STEP
        time.sleep(max(0, last - time.monotonic()))
        last = max(last, time.monotonic() - .1)                      # 컴퓨터가 느리면 밀린 만큼 천천히 보여 준다.


def verdict(mission, config, result, near=15.0, turn=10.0):
    """결과가 성공인지와 (까닭, 놓인 곳의 차이 mm, 방향 차이 도)를 반환한다."""
    if not result['finished']:
        return False, '시간 초과', np.nan, np.nan
    if result['lag'] > 1:                                            # 막혀서 팔이 계획보다 1도 넘게 뒤처졌다.
        return False, '팔이나 그리퍼가 부딪혔다', np.nan, np.nan
    states = result['states']
    width = states['빼기'][1]
    thick = mission.choice.width
    final, _ = states['돌아가기']
    middle = final[:, :3, 3].mean(0)
    off = float(np.linalg.norm(middle - mission.place[:3, 3]))
    axis = wide_side(config['things'][mission.thing]['size'])
    angle = float(np.degrees(np.arccos(np.clip(abs(final[len(final) // 2][:3, axis] @ mission.place[:3, axis]), 0, 1))))
    if 'cup' in mission.goal:                                        # 컵에는 기대어 있어도 아래 끝이 안에 있으면 된다.
        ends = [final[0] @ np.r_[side * mission.size[0] / 2, 0, 0, 1] for side in (1, -1)]
        low = min(ends, key=lambda end: end[2])
        inside = np.hypot(*(low[:2] - mission.place[:2, 3])) < 40 and low[2] < 40
        return bool(inside), '성공' if inside else '컵 밖에 놓였다', off, angle
    if width < thick * .5:
        return False, '쥐지 못했거나 놓쳤다', off, angle
    if mission.goal == 'shelf_book':                                 # 틀이 11mm로 낮아 옆 책에 기대어 선다. 아랫변이 틀 안에 있으면 된다.
        foot = [pose @ [-mission.size[0] / 2, 0, 0, 1] for pose in (final[len(final) // 2], mission.place)]
        off = float(np.linalg.norm(foot[0] - foot[1]))
        return (True, '성공', off, angle) if off <= 25 and angle <= 25 else (False, '책장에 제대로 꽂히지 않았다', off, angle)
    if off > near or angle > turn:
        return False, '다른 곳에 놓였다', off, angle
    return True, '성공', off, angle


def trials(mission, config=None, seeds=range(25), workers=12):
    """시험을 여러 번 동시에 돌려 결과 목록을 반환한다."""
    config = config or load_scene()
    os.environ.update(OMP_NUM_THREADS='1', OPENBLAS_NUM_THREADS='1')   # 시험끼리 CPU를 다투지 않게 한다.
    with multiprocessing.get_context('spawn').Pool(min(workers, len(seeds)), maxtasksperchild=1) as pool:
        return pool.map(play, [(mission, config, seed, None) for seed in seeds], chunksize=1)
