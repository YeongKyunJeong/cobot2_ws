"""Gazebo 모의 환경의 책상, 로봇, 물건 모양을 만든다.

입력은 config/sim.yaml의 배치, 출력은 run/sim.sdf다. 겉모양만 있고 무게와 충돌은 없다.
"""
from pathlib import Path

import numpy as np

from .arm import pose, turn
from .sim_robot import BOARD_TOP, SIZES

ROOT = Path(__file__).parents[1]
WORLD = 'study_assistant'
LINK_MESHES = (('1_0',), ('2_0', '2_1', '2_2'), ('3_0',), ('4_0', '4_1'), ('5_0',), ('6_0',))
WOOD, WHITE, DARK = (0.62, 0.45, 0.28), (0.97, 0.97, 0.95), (0.15, 0.15, 0.17)
GREY, SKIN, SHIRT = (0.8, 0.8, 0.83), (0.95, 0.78, 0.65), (0.25, 0.45, 0.8)
BOOK, YELLOW, BLUE = (0.9, 0.35, 0.15), (0.95, 0.75, 0.15), (0.1, 0.2, 0.65)
RG2, KNUCKLE = pose((0, 0, 0.025)), 0.055       # 그리퍼를 붙인 자리, 손가락을 벌리는 막대의 길이
PAD = 0.0185                                    # 손가락 기준점에서 물건에 닿는 면까지의 거리


def angles(rotation):
    """3×3 회전을 모델 파일의 (roll, pitch, yaw)로 바꾼다."""
    return (np.arctan2(rotation[2, 1], rotation[2, 2]), np.arcsin(-np.clip(rotation[2, 0], -1, 1)),
            np.arctan2(rotation[1, 0], rotation[0, 0]))


def text_pose(matrix):
    """4×4 자세를 모델 파일의 글자로 바꾼다."""
    return ' '.join(f'{value:.5f}' for value in (*matrix[:3, 3], *angles(matrix[:3, :3])))


def shape(name, geometry, color, place=(0, 0, 0), rotation=None):
    """색을 입힌 모양 하나를 반환한다. color가 없으면 모델 파일의 색을 쓴다."""
    paint = color and f'{" ".join(map(str, color))} 1'
    material = f'<material><ambient>{paint}</ambient><diffuse>{paint}</diffuse></material>' \
        if color else ''
    return (f'<visual name="{name}"><pose>{text_pose(pose(place, rotation))}</pose>'
            f'<geometry>{geometry}</geometry>{material}</visual>')


def box(name, size, color, place=(0, 0, 0), rotation=None):
    """직육면체를 반환한다."""
    return shape(name, f'<box><size>{" ".join(map(str, size))}</size></box>', color, place, rotation)


def tube(name, radius, length, color, place=(0, 0, 0), rotation=None):
    """원기둥을 반환한다. 길이 방향은 z다."""
    return shape(name, f'<cylinder><radius>{radius}</radius><length>{length}</length></cylinder>',
                 color, place, rotation)


def ball(name, radius, color, place):
    """공을 반환한다."""
    return shape(name, f'<sphere><radius>{radius}</radius></sphere>', color, place)


def mesh(name, path, scale=1, color=None):
    """meshes 폴더의 모델 파일을 반환한다."""
    uri = (ROOT / 'meshes' / path).as_uri()
    return shape(name, f'<mesh><uri>{uri}</uri><scale>{scale} {scale} {scale}</scale></mesh>', color)


def model(name, shapes, place=None, still=False):
    """모양을 묶은 물체를 반환한다. still이 아니면 gazebo.py가 자세를 바꿀 수 있다."""
    kind = '<static>true</static>' if still else ''
    body = '' if still else '<gravity>false</gravity><inertial><mass>0.1</mass></inertial>'
    where = text_pose(np.eye(4) if place is None else place)
    return (f'<model name="{name}">{kind}<pose>{where}</pose>'
            f'<link name="link">{body}{"".join(shapes)}</link></model>')


def ink_model(name, start, end):
    """보드 위의 선 하나를 반환한다."""
    delta = end - start
    place = pose((*(start + end) / 2, BOARD_TOP + 0.0006),
                 turn((0, 0, 1), np.arctan2(delta[1], delta[0])))
    line = box('line', (round(float(np.linalg.norm(delta)) + 0.002, 5), 0.002, 0.0006), BLUE)
    return f'<sdf version="1.9">{model(name, [line], place, still=True)}</sdf>'


def robot_poses(links, width):
    """관절 자세와 손가락 사이 거리에서 로봇 부품의 {이름: 자세}를 반환한다."""
    hand = links[5] @ RG2
    side = np.arccos(np.clip((0.017178 - PAD - width / 2) / KNUCKLE, -1, 1))
    swing = turn((1, 0, 0), side - np.arctan2(0.038177, -0.039592))
    result = {f'arm_{number + 1}': link for number, link in enumerate(links[:6])}
    result.update(hand=hand, d435i=links[5] @ pose((0.09, 0, 0.04)))
    for name, mirror in (('left', np.eye(4)), ('right', pose(rotation=turn((0, 0, 1), np.pi)))):
        outer = pose((0, -0.017178, 0.125797), swing)
        result[f'{name}_outer'] = hand @ mirror @ outer
        result[f'{name}_inner'] = hand @ mirror @ pose((0, -0.007678, 0.142297), swing)
        result[f'{name}_finger'] = hand @ mirror @ pose(
            (outer @ (0, -0.039592, 0.038177, 1))[:3])
    return result


def robot_models():
    """움직이는 로봇 부품을 반환한다."""
    parts = [model(f'arm_{number + 1}', [mesh(name, f'm0609/MF0609_{name}.dae', 0.001)
                                         for name in names])
             for number, names in enumerate(LINK_MESHES)]
    parts += [model('hand', [mesh('body', 'rg2/base_link.stl', color=GREY)]),
              model('d435i', [box('body', (0.029, 0.124, 0.026), DARK)])]
    for side in ('left', 'right'):
        parts += [model(f'{side}_outer', [mesh('body', 'rg2/outer_knuckle.stl', color=GREY)]),
                  model(f'{side}_inner', [mesh('body', 'rg2/inner_knuckle.stl', color=GREY)]),
                  model(f'{side}_finger', [mesh('body', 'rg2/inner_finger.stl', color=DARK)])]
    return parts


def pen(name, body, tip):
    """길이 방향이 y인 샤프나 마카를 반환한다. 펜 끝은 -y다."""
    width, length, _ = SIZES[name]
    along = turn((1, 0, 0), np.pi / 2)
    return model(name, [tube('body', width / 2, length - 0.012, body, (0, 0.006, 0), along),
                        tube('tip', width / 5, 0.012, tip, (0, 0.006 - length / 2, 0), along)])


def item_models():
    """로봇이 옮기는 물건을 반환한다."""
    wide, long, thick = SIZES['math_book']
    page = [box(f'text{side}{row}', (0.13 - 0.02 * (row % 3), 0.004, 0.0004), (0.35, 0.35, 0.4),
                (side * wide / 2, 0.09 - 0.035 * row, 0.0012)) for side in (-1, 1) for row in range(6)]
    return [
        model('math_book', [box('paper', (wide - 0.004, long - 0.004, thick - 0.003), WHITE),
                            box('front', (wide, long, 0.002), BOOK, (0, 0, thick / 2 - 0.001)),
                            box('back', (wide, long, 0.002), BOOK, (0, 0, 0.001 - thick / 2)),
                            box('spine', (0.002, long, thick), BOOK, (-wide / 2, 0, 0)),
                            box('title', (0.11, 0.04, 0.0006), WHITE, (0, 0.06, thick / 2))]),
        model('math_book_open', [box('cover', (wide * 2, long, 0.004), BOOK, (0, 0, -0.007)),
                                 box('paper', (wide * 2 - 0.008, long - 0.008, 0.006), WHITE,
                                     (0, 0, -0.002)),
                                 box('fold', (0.002, long - 0.008, 0.0004), GREY, (0, 0, 0.0012)),
                                 *page]),
        pen('mechanical_pencil', YELLOW, DARK), pen('board_marker', WHITE, BLUE),
        model('eraser', [box('rubber', SIZES['eraser'], WHITE),
                         box('sleeve', (0.028, 0.0224, 0.0124), BLUE, (0.008, 0, 0))])]


def desk_models(sim):
    """움직이지 않는 책상, 보드, 보관대, 학생을 반환한다."""
    def spot(item):
        """물건의 보관 위치를 자세로 반환한다."""
        x, y = sim['places'][item]['storage']
        return pose((x / 1000, y / 1000, 0))

    board = sim['board']
    wide, high = (value * board['scale'] / 1000 for value in board['size'])
    center = pose((board['center'][0] / 1000, board['center'][1] / 1000, 0))
    student = [box('body', (0.34, 0.2, 0.5), SHIRT, (0, 0, 0.02)), ball('head', 0.1, SKIN, (0, 0, 0.4)),
               ball('hair', 0.104, DARK, (0, -0.02, 0.42))]
    for side in (-1, 1):
        student.append(tube(f'arm{side}', 0.035, 0.3, SHIRT, (side * 0.2, 0.12, 0.1),
                            turn((1, 0, 0), np.radians(60))))
    return [
        model('floor', [box('floor', (6, 6, 0.02), (0.72, 0.7, 0.66), (0, 0, -0.96))], still=True),
        model('desk', [box('top', (1.2, 0.8, 0.05), (0.82, 0.76, 0.64), (0.35, 0, -0.025)),
                       box('body', (1.1, 0.6, 0.88), (0.45, 0.47, 0.52), (0.35, 0.05, -0.49))],
              still=True),
        model('arm_0', [mesh('base', 'm0609/MF0609_0_0.dae', 0.001)], still=True),
        model('board', [box('plate', (wide + 0.02, high + 0.02, BOARD_TOP), (0.88, 0.94, 0.96),
                            (0, 0, BOARD_TOP / 2))], center, still=True),
        model('shelf', [box('base', (0.16, 0.22, 0.008), WOOD, (0, 0, 0.004)),
                        box('left', (0.01, 0.22, 0.09), WOOD, (-0.08, 0, 0.045)),
                        box('right', (0.01, 0.22, 0.09), WOOD, (0.08, 0, 0.045)),
                        box('blue_book', (0.022, 0.19, 0.25), (0.2, 0.45, 0.85), (-0.055, 0, 0.135)),
                        box('green_book', (0.022, 0.19, 0.25), (0.25, 0.65, 0.35), (0.055, 0, 0.135))],
              spot('math_book'), still=True),
        model('pencil_cup', [tube('cup', 0.03, 0.09, (0.3, 0.55, 0.75), (0, 0, 0.045))],
              spot('mechanical_pencil'), still=True),
        model('eraser_rest', [box('block', (0.07, 0.05, 0.03), WOOD, (0, 0, 0.015))],
              spot('eraser'), still=True),
        model('marker_rest', [tube('holder', 0.02, 0.05, WOOD, (0, 0, 0.025))],
              spot('board_marker'), still=True),
        model('student', student, pose((sim['places']['math_book']['desk'][0] / 1000, -0.68, 0)),
              still=True)]


def world(sim, extra=''):
    """장면 전체의 모델 파일 내용을 반환한다. extra는 시험용 카메라처럼 더 넣을 내용이다."""
    models = ''.join((*desk_models(sim), *robot_models(), *item_models()))
    plugins = ''.join(f'<plugin filename="gz-sim-{file}-system" name="gz::sim::systems::{name}"/>'
                      for file, name in (('physics', 'Physics'), ('user-commands', 'UserCommands'),
                                         ('scene-broadcaster', 'SceneBroadcaster')))
    return (f'<?xml version="1.0"?><sdf version="1.9"><world name="{WORLD}">'
            '<physics name="slow" type="dart"><max_step_size>0.01</max_step_size>'
            f'<real_time_factor>1</real_time_factor></physics>{plugins}'
            '<scene><ambient>0.6 0.6 0.6 1</ambient><background>0.86 0.88 0.92 1</background>'
            '<shadows>false</shadows><grid>false</grid></scene>'
            '<light type="directional" name="sun"><cast_shadows>false</cast_shadows>'
            '<visualize>false</visualize>'
            '<diffuse>0.8 0.8 0.8 1</diffuse><specular>0.1 0.1 0.1 1</specular>'
            f'<direction>-0.4 0.5 -1</direction></light>{models}{extra}</world></sdf>')


def main():
    """설정으로 장면 파일을 만들고 위치를 출력한다."""
    import yaml
    sim = yaml.safe_load((ROOT / 'config' / 'sim.yaml').read_text(encoding='utf-8'))
    path = ROOT / 'run' / 'sim.sdf'
    path.parent.mkdir(exist_ok=True)
    path.write_text(world(sim), encoding='utf-8')
    print(path)


if __name__ == '__main__':
    main()
