"""물건 하나를 집어 놓기까지의 동작 순서를 만든다. 결과는 실제 로봇과 Gazebo가 같이 쓸 수 있는 관절 각도다.

잡는 방법은 choose, 길은 route가 정한다. 점수가 높은 방법부터 처음부터 끝까지의 길을 찾아 보고, 막히면 다음 방법으로
넘어간다. 로봇에는 접근하지 않는다.
"""
from dataclasses import dataclass, field

import numpy as np

from .choose import BACK, choose, load_scene, place_family, pose_at, without
from .reach import hand_of, near_turns, solve_all
from .route import Route, box_points, slide

HOME = np.radians([0, 0, 90, 0, 90, 0])
CLOSE = 3.0                   # 물건에 닿아 있는 직선 동작에서 다른 것과 두는 최소 거리(mm)


@dataclass
class Step:
    """동작 하나. path면 그 길로 가고, width면 그 폭으로 여닫는다. grip이면 물건을 쥐는 닫기다."""

    name: str
    path: np.ndarray = None
    smooth: bool = False
    width: float = None
    grip: bool = False


@dataclass
class Mission:
    """물건 하나의 동작 순서와, 그 방법을 고른 근거."""

    thing: str
    steps: list
    choice: object
    pick: np.ndarray          # 집기 전에 있다고 본 물건 자세
    place: np.ndarray         # 놓으려는 물건 자세
    notes: list = field(default_factory=list)
    goal: str = ''            # 놓을 자리의 이름
    size: tuple = ()


FLOORS = ('desk', 'student_desk', 'mat', 'board')
ABOVE = 60.0                  # 아크릴판에 다녀올 때 쥔 물건의 밑면과 판 사이(mm)
LIFTS = (((0, 0, 60),), ((0, 0, 12), (-40, 0, 40)), ((0, 0, 12), (0, 40, 40)), ((0, 0, 12), (-30, 40, 30)), ((0, 0, 25),))


def safe_slide(joints, ways, route, name):
    """ways에 적힌 직선 묶음(mm)을 차례로 해 보고, 처음으로 되는 길의 관절 각도들을 반환한다."""
    reason = ''
    for moves in ways:
        path = np.array(joints, float)[None]
        try:
            for move in moves:
                path = np.concatenate([path, slide(path[-1], move)[1:]])
        except ValueError:
            reason = f'{name}: 팔이 닿지 않습니다'
            continue
        if route.free(path).all():
            return path
        reason = f'{name}: {route.nearest(path)}에 닿습니다'
    raise ValueError(reason)


def beside(pose, size, scene):
    """놓인 물건이 이미 CLOSE보다 가까이 있는 바닥들(두 책상, 매트, 판). 곧게 들면 멀어지므로 들 때는 가까워도 된다."""
    gaps = scene.gap(box_points(np.eye(4), size) @ pose[:3, :3].T + pose[:3, 3], np.zeros(1)).min(0)
    return [one for one, gap in zip(scene.names, gaps) if one in FLOORS and gap < CLOSE + 2]


def transfer(name, thing, pick, places, scene, config, floors, lift=LIFTS, lower=LIFTS, touch=((), ()),
             start=HOME, tries=40, end=HOME, seed=0, accept=None):
    """물건을 pick에서 places 중 하나로 옮기는 Mission을 만든다.

    lift는 집은 뒤 빠져나오는 직선 묶음들, lower는 놓기 전 자리에서 거꾸로 물러난 직선 묶음들이고 되는 것을 쓴다. touch는 그때 쥔 물건이
    스쳐도 되는 주변 물건(집을 때, 놓을 때)이다. floors는 (집을 때, 놓을 때)의 바닥이다. accept는 그 방법으로 다음 일까지 할 수 있는지
    보는 함수이고, 안 되면 ValueError를 낸다.
    """
    options, reasons = choose(thing, pick, places, *floors, scene, config, start, tries), []
    for option in options:
        held = box_points(option.grasp, thing['size'])
        back = [hand_of(joints)[0][:3, 2] * -BACK for joints in (option.pick, option.place)]
        near = [[floor, *more, *(one for one in close if one != floor)] for floor, more, close in zip(floors, touch, (beside(pick, thing['size'], scene), []))]
        try:
            if accept is not None:
                accept(option)
            away = safe_slide(option.pick, [[back[0]]], Route(scene, option.opened[0], None, floors[:1], CLOSE), '다가가기')
            up = safe_slide(option.pick, lift, Route(scene, option.width, held, near[0], CLOSE), '빼기')
            down = safe_slide(option.place, lower, Route(scene, option.width, held, near[1], CLOSE), '내려놓기')
            leave = safe_slide(option.place, [[back[1]]], Route(scene, option.opened[1], None, floors[1:], CLOSE), '물러나기')
            target = hand_of(option.place)[0] @ np.linalg.inv(option.grasp)
            come = Route(scene, option.opened[0], target=(pick, thing['size']), seed=seed).plan(start, away[-1])
            carry = Route(scene, option.width, held, seed=seed, load=option.load).plan(up[-1], down[-1])
            home = Route(scene, option.opened[1], target=(target, thing['size']), seed=seed).plan(leave[-1], end)
        except ValueError as error:
            reasons.append(str(error))
            continue
        steps = [Step('벌리기', width=option.opened[0]), Step('물건 앞으로', come), Step('다가가기', away[::-1], True),
                 Step('쥐기', width=option.width, grip=True), Step('빼기', up, True), Step('옮기기', carry),
                 Step('내려놓기', down[::-1], True), Step('놓기', width=option.opened[1]),
                 Step('물러나기', leave, True), Step('돌아가기', home)]
        return Mission(name, steps, option, pick, target, reasons)
    counts = {reason: reasons.count(reason) for reason in dict.fromkeys(reasons)}
    raise ValueError(f'잡는 방법 {len(options)}개의 길이 모두 막혔습니다: {counts}')


def simple(source, target, config=None, pick=None, accept=None):
    """설정에 적힌 두 자리 사이로 물건을 옮긴다. pick이 있으면 사진에서 잰 물건 자세를 대신 쓴다."""
    config = config or load_scene()
    one, two = config['places'][source], config['places'][target]
    name, more = one['thing'], {}
    pick = place_family(one)[0] if pick is None else pick
    if source == 'cup_pen':                                  # 컵에서는 펜이 기운 방향 그대로 뽑는다.
        more = {'lift': [[pick[:3, 0] * far, (0, 0, 130 - far)] for far in (110, 80, 50)], 'touch': (['cup', 'mat'], [])}
    elif target == 'cup_drop':
        more = {'lower': [[(0, 0, 110)]], 'touch': ([], ['cup', 'mat'])}
    lifted = np.array([0, 0, two.get('release', 0.0)])       # 이만큼 위에서 놓는다. 손끝이 바닥에 닿지 않아 더 깊이 쥘 수 있다.
    places = place_family({**two, 'at': two['at'] + lifted})
    mission = transfer(name, config['things'][name], pick, places, without(config), config,
                       (one['floor'], two['floor']), accept=accept, **more)
    mission.place[:3, 3] -= lifted
    mission.goal, mission.size = target, tuple(config['things'][name]['size'])
    return mission


def visit(config=None, pick=None):
    """보드마카 지우개를 쥔 채 아크릴판 위에 다녀와 집은 자리에 내려놓는다. 판을 지우는 동작은 '판 위로'와 '제자리로' 사이에 들어간다."""
    config = config or load_scene()
    name, home = 'board_eraser', config['places']['board_eraser_home']
    thing, board, scene = config['things'][name], config['places']['board_start'], without(config)
    pick = place_family(home)[0] if pick is None else pick
    over = pose_at(np.add(board['at'], [0, 0, ABOVE]), board['turn'])
    floors, reasons = (home['floor'], home['floor']), []
    for option in choose(thing, pick, [pick], *floors, scene, config, HOME, 40):
        held = box_points(option.grasp, thing['size'])
        back = hand_of(option.pick)[0][:3, 2] * -BACK
        try:
            away = safe_slide(option.pick, [[back]], Route(scene, option.opened[0], None, floors[:1], CLOSE), '다가가기')
            up = safe_slide(option.pick, LIFTS, Route(scene, option.width, held, floors[:1], CLOSE), '빼기')
            come = Route(scene, option.opened[0], target=(pick, thing['size'])).plan(HOME, away[-1])
            route = Route(scene, option.width, held, load=option.load)
            ends = near_turns(solve_all(over @ option.grasp)[0], up[-1])
            ends = ends[np.isfinite(ends).all(1)]
            ends = ends[route.free(ends)] if len(ends) else ends
            if not len(ends):
                raise ValueError('판 위로: 팔이 닿지 않습니다')
            go = route.plan(up[-1], min(ends, key=lambda one: np.abs(one - up[-1]).max()))
        except ValueError as error:
            reasons.append(str(error))
            continue
        steps = [Step('벌리기', width=option.opened[0]), Step('물건 앞으로', come), Step('다가가기', away[::-1], True),
                 Step('쥐기', width=option.width, grip=True), Step('빼기', up, True), Step('판 위로', go), Step('제자리로', go[::-1]),
                 Step('내려놓기', up[::-1], True), Step('놓기', width=option.opened[0]), Step('물러나기', away, True),
                 Step('돌아가기', come[::-1])]
        return Mission(name, steps, option, pick, pick.copy(), reasons, 'board_eraser_home', tuple(thing['size']))
    raise ValueError(f'판에 다녀오는 길이 모두 막혔습니다: { {one: reasons.count(one) for one in dict.fromkeys(reasons)} }')
