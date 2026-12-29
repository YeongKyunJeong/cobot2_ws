"""수매씽을 책장에서 꺼내 학생 책상에 눕히고, 다시 책장에 꽂는 동작을 만든다. 로봇에는 접근하지 않는다.

책은 얇고 휘어서 다른 물건처럼 바로 내려놓거나 집을 수 없다.
- 옮기기: 윗변 가운데를 쥐어 늘어뜨린다. 무게중심이 손가락 바로 아래에 없으면 책이 손가락 사이에서 돈다.
- 놓기: 아랫변부터 책상에 대고 윗변을 내린다. 손가락을 빼면 책이 조금 끌려오므로, 닫은 손끝으로 윗변을 밀어 맞춘다.
- 집기: 책상에 붙은 책 밑에는 손가락이 들어가지 않는다. 책 윗변을 밀어 아랫부분을 책상 밖으로 내민 뒤, 밖으로 나온
  책등을 쥐고, 반대쪽 긴 변을 책상에 댄 채 세워서 든다. 얼마나 밀지도 후보로 두고 집을 때와 꽂을 때의 점수로 고른다.
"""
import numpy as np
from scipy.spatial.transform import Rotation

from .choose import BACK, PAD, choose, load_scene, pose_at, without
from .gripper import fingertip
from .mission import CLOSE, HOME, Mission, Step, safe_slide
from .reach import hand_of, near_turns, room, solve_all
from .route import Route, box_points, slide

ABOVE = 8                           # 눕힐 때 책 아랫변과 책상 사이에 남기는 틈(mm). 2mm면 책이 손안에서 조금만 밀려도 책상을 찍어 눌렀다.
SAFETY = 1.3                        # 책등을 쥐고 들 때의 여유 배수. 책 무게(가정)를 RG2의 가장 센 힘으로 들어 2배까지는 안 된다.
SPREAD = 60.0                       # 책 윗변을 밀 때 벌리는 폭(mm). 두 곳을 밀어야 책이 돌지 않는다.
DRAG = 40                           # 손가락을 빼는 동안 책이 끌려올 수 있는 거리(mm). 이만큼 앞에서부터 밀어 제자리로 보낸다.
SLOT = ['slot_left', 'slot_right']
# 책장에서 빼는 길. 철판과 옆 책 사이에서 살짝 들어 앞으로 곧게 빼거나, 철판 위로 들어 올린다. 앞에서부터 해 본다.
OUTS = [[(0, 0, 8), (-far, 0, 0), (0, 0, up)] for far in (240, 180, 140) for up in (80, 40)] + [
    [(0, 0, 8), (-100, 0, 0), (0, 0, 60)], [(0, 0, 8), (-60, 0, 0), (0, 0, 130)], [(0, 0, 310)]]
OVER = (0, 0, 250)                  # 책을 꽂은 뒤 손이 책등을 따라 위로 빠져나가는 길


def solve(hands, start):
    """손 자세들을 차례로 지나는 관절 각도를 반환한다. 앞 자세와 이어지는 답만 쓴다."""
    path = [np.array(start, float)]
    for hand in hands:
        answers = near_turns(solve_all(hand[None])[0, :2], path[-1])
        good = np.isfinite(answers).all(1) & (room(np.nan_to_num(answers)) > 0)
        far = np.where(good, np.abs(np.nan_to_num(answers) - path[-1]).max(1), np.inf)
        if far.min() > np.radians(40):
            raise ValueError('책을 눕히는 동안 팔이 닿지 않습니다')
        path.append(answers[far.argmin()])
    return np.array(path)


def raised(flat, angle):
    """눕힌 책 자세에서 아랫변을 바닥에 댄 채 윗변을 angle(라디안)만큼 든 자세를 반환한다."""
    along = np.cos(angle) * flat[:3, 0] + np.array([0, 0, np.sin(angle)])
    pose = flat.copy()
    pose[:3, :3] = np.c_[along, flat[:3, 1], np.cross(along, flat[:3, 1])]
    pose[:3, 3] = flat[:3, 3] - flat[:3, 0] * 150 + along * 150 + [0, 0, ABOVE]
    return pose


def peel(option, thing, most, far=115):
    """놓은 책에서 손가락을 빼면서 점점 세우는 길을 만든다. most는 끝까지 세우는 각도(라디안)다.

    책 윗변을 축으로 돌리고, 책 속에 남은 손가락이 짧아진 만큼만 더 기울인다. 아래쪽 손가락이 가팔라져 책이 고무에서
    미끄러져 내려오고, 위쪽 손가락은 책이 따라 올라오지 못하게 막는다.
    """
    start = hand_of(option.place)[0]
    into, axis = start[:3, 2], start[:3, 1]
    inside = (thing['size'][0] / 2 - option.grasp[0, 3]) / max(-option.grasp[0, 2], .3)      # 책 속에 들어간 손가락의 길이
    edge = start[:3, 3] - into * inside
    spare = (option.opened[1] - option.width) / 2 * .8
    down = 1 if np.cross(axis, into)[2] < 0 else -1                  # 손끝이 아래로 내려가는 쪽
    hands = []
    for gone in np.linspace(0, far, 24)[1:]:
        angle = min(most, np.arctan2(spare, max(inside - gone, 1))) * down
        cross = np.array([[0, -axis[2], axis[1]], [axis[2], 0, -axis[0]], [-axis[1], axis[0], 0]])
        turn = np.eye(3) + np.sin(angle) * cross + (1 - np.cos(angle)) * cross @ cross
        hand = start.copy()
        hand[:3, :3] = turn @ start[:3, :3]
        hand[:3, 3] = edge + turn @ (into * (inside - gone))
        hands.append(hand)
    return np.concatenate([option.place[None], solve(hands, option.place)[1:]])


def strip(option, thing, flat, scene):
    """받침 없이 놓은 책에서 손가락을 빼고, 끌려온 책을 밀어 제자리에 맞추는 (물러나는 길, 이어지는 동작들)을 만든다."""
    free, leave = Route(scene, option.opened[1], None, ['student_desk'], 1), None
    for most in np.radians([60, 45, 30, 15, 0]):                     # 가장 많이 세울 수 있는 길로 뺀다.
        try:
            leave = peel(option, thing, most)
        except ValueError:
            continue
        if free.free(leave).all():
            break
        leave = None
    if leave is None:
        raise ValueError('책에서 손가락을 뺄 길이 없습니다')
    dragged = flat.copy()
    dragged[:3, 3] += flat[:3, 0] * DRAG
    down, fix, up = push(dragged, DRAG, scene, thing)
    shut = Route(scene, SPREAD, target=(flat, thing['size'])).plan(leave[-1], down[-1])
    return leave, [Step('손가락 맞추기', width=SPREAD), Step('책 윗변으로', shut), Step('내려가기', down[::-1], True),
                   Step('자리 맞추기', fix, True), Step('밀고 물러나기', up, True)]


def pivoted(shelf, angle):
    """꽂힌 책 자세에서 안쪽 아래 모서리를 바닥에 댄 채 책등을 angle(도)만큼 든 자세. 놓으면 책등이 내려앉는다."""
    c, s = np.cos(np.radians(angle)), np.sin(np.radians(angle))
    turn = np.eye(4)
    turn[:2, :2] = [[c, s], [-s, c]]                                 # 책의 앞표지 축 둘레
    corner = np.array([-150, -110, 0])
    turn[:3, 3] = corner - turn[:3, :3] @ corner
    return shelf @ turn


def draw_out(thing, shelf, distance, scene, config, start):
    """책등을 쥐고 바닥에 끌어 distance만큼 앞으로 뺀다. (동작들, 끝난 관절 각도, 고른 방법, 옮겨진 책 자세)를 반환한다.

    책은 바닥이 받치고 있으므로 손은 끌기만 하면 된다. 안쪽 끝은 철판 사이에 남아 있어 놓아도 넘어지지 않는다. 높은 곳을 끌면 책이 앞으로 넘어가려 한다. 끄는 힘(마찰 × 무게) × 쥔 높이가 무게 × 책 너비의 절반보다 작아야 한다.
    """
    highest = thing['size'][1] / 2 / (config['hand']['slide'] * 1.5)
    moved = shelf.copy()
    moved[:3, 3] += shelf[:3, 1] * distance
    light, reasons = {**thing, 'mass': .1, 'force': 25}, []
    for option in choose(light, shelf, [moved], 'desk', 'desk', scene, config, start, 30,
                         allow=lambda grasps: grasps.arm[:, 0] + thing['size'][0] / 2 <= highest):
        try:
            away = safe_slide(option.pick, [[hand_of(option.pick)[0][:3, 2] * -BACK]],
                              Route(scene, option.opened[0], None, ['desk'], CLOSE), '책등에 다가가기')
            pull = safe_slide(option.pick, [[shelf[:3, 1] * distance]],
                              Route(scene, option.width, None, ['desk'], CLOSE), '앞으로 끌기')
            back = hand_of(option.place)[0][:3, 2] * -BACK           # 책상에 붙은 채로는 다음 길을 못 찾아 조금 올라온다.
            leave = safe_slide(pull[-1], [[back, (0, 0, 60)], [back, (0, 0, 30)], [back]],
                               Route(scene, option.opened[1], None, ['desk'], CLOSE), '책등에서 물러나기')
            come = Route(scene, option.opened[0], target=(shelf, thing['size'])).plan(start, away[-1])
        except ValueError as error:
            reasons.append(str(error))
            continue
        return [Step('벌리기 1', width=option.opened[0]), Step('책등 앞으로', come), Step('책등에 다가가기', away[::-1], True),
                Step('책등 쥐기', width=option.width, grip=True), Step('앞으로 끌기', pull, True),
                Step('책등 놓기', width=option.opened[1]), Step('책등에서 물러나기', leave, True)], leave[-1], moved
    raise ValueError(f'책을 앞으로 끌지 못합니다: { {r: reasons.count(r) for r in dict.fromkeys(reasons)} }')


def straighten(option, pick, thing, scene):
    """옆 책에 기대어 선 책을 윗변을 쥔 채 똑바로 세우는 관절 각도들. 바닥에 닿은 아랫변을 축으로 돌린다.

    기운 각도 그대로 꺼내면 손목도 기운 채라 팔이 닿지 않는다. 이미 똑바로 서 있으면 제자리다.
    """
    up = pick[:3, 0] / np.linalg.norm(pick[:3, 0])
    axis, lean = np.cross(up, [0, 0, 1.0]), np.arccos(np.clip(up[2], -1, 1))
    if lean < np.radians(1.5):
        return np.array([option.pick])
    axis, foot = axis / np.linalg.norm(axis), pick[:3, 3] - up * thing['size'][0] / 2
    hands = []
    for angle in np.linspace(0, lean, max(4, int(np.degrees(lean)) + 1))[1:]:
        x, y, z = axis * np.sin(angle / 2)
        turn = np.eye(4)
        turn[:3, :3] = Rotation.from_quat([x, y, z, np.cos(angle / 2)]).as_matrix()
        turn[:3, 3] = foot - turn[:3, :3] @ foot + [0, 0, 2]          # 바닥을 긁지 않게 조금 띄운다.
        hands.append(turn @ pick @ option.grasp)
    path = np.concatenate([[option.pick], solve(hands, option.pick)])
    route = Route(scene, option.width, box_points(option.grasp, thing['size']), ['desk', *SLOT, 'virgil'], CLOSE)
    if not route.free(path).all():
        raise ValueError(f'똑바로 세우기: {route.nearest(path)}에 닿습니다')
    return path


def prepare(config=None, pick=None, tries=60):
    """책장의 책을 학생 책상에 눕히는 Mission을 만든다. pick은 사진에서 잰 책 자세다.

    그대로 윗변을 잡을 수 있으면 바로 옮기고, 멀어서 안 되면 먼저 앞으로 끌어낸다.
    """
    config = config or load_scene()
    thing, places, reasons = config['things']['math_book'], config['places'], []
    pick = pose_at(places['shelf_book']['at'], places['shelf_book']['turn']) if pick is None else pick
    scene = without(config, 'desk_book')
    for distance in (0, 100, 120, 140):
        try:
            first, start, now = draw_out(thing, pick, distance, scene, config, HOME) if distance else ([], HOME, pick)
            mission = lay_down(config, now, tries, start)
        except ValueError as error:
            reasons.append(f'{distance}mm 끌기: {error}')
            continue
        mission.steps[:0], mission.pick = first, pick
        mission.notes = [f'{distance}mm 앞으로 끈다', *mission.notes, *reasons]
        return mission
    raise ValueError('\n'.join(reasons))


def lay_down(config, pick, tries, start):
    """pick에 서 있는 책의 윗변을 잡아 학생 책상에 눕히는 Mission을 만든다."""
    thing, places = config['things']['math_book'], config['places']
    flat = pose_at(places['desk_book']['at'], places['desk_book']['turn'])
    scene = without(config, 'desk_book')
    options, reasons = [], []
    for angle in np.radians([8, 10, 12, 15, 20]):                    # 놓을 때 윗변을 든 각도. 낮게 놓는 방법부터 해 본다.
        try:
            options += choose(thing, pick, [raised(flat, angle)], 'desk', 'student_desk', scene, config, start, tries // 5,
                              rests=True)
        except ValueError as error:
            reasons.append(f'{np.degrees(angle):.0f}도: {error}')
    for option in options:
        try:
            held = box_points(option.grasp, thing['size'])
            last = hand_of(option.place)[0] @ np.linalg.inv(option.grasp)
            angle = np.arcsin(np.clip(last[2, 0], -1, 1))
            height, lay = 300 * np.sin(angle), None
            # 많이 세울수록 덜 꺾이지만 팔이 높이 닿아야 한다. 아랫변을 로봇 쪽(near)에 먼저 대고 끌면 덜 뻗는다.
            for top, near in [(top, near) for top in (80, 70, 60, 50) for near in (0, 60, 120, 180)]:
                angles = np.linspace(angle, np.radians(top), 16)[1:]
                poses = [raised(flat, a) for a in angles]
                for pose, share in zip(poses, np.linspace(0, 1, 16)[1:]):
                    pose[:3, 3] += flat[:3, 0] * near * share
                try:
                    lay = solve([pose @ option.grasp for pose in poses], option.place)
                    above = safe_slide(lay[-1], [[(0, 0, 50)], [(0, 0, 20)]],
                                       Route(scene, option.width, held, ['student_desk'], CLOSE, load=option.load), '눕히기 앞')
                    if Route(scene, option.width, held, load=option.load).free(above[-1:])[0]:
                        lay = np.concatenate([lay, above[1:]])
                        break
                    lay = None
                except ValueError:
                    lay = None
            if lay is None:
                raise ValueError('책을 세워 든 채로는 팔이 닿지 않습니다')
            bare = Route(scene, option.width, None, ['student_desk'], CLOSE)
            if not bare.free(lay).all():
                raise ValueError(f'눕히기: {bare.nearest(lay)}에 닿습니다')
            # 놓은 책은 아래쪽 손가락에 얹혀 있어, 그냥 빼면 고무에 끌려 나온다. 가장 많이 세울 수 있는 길로 뺀다.
            leave, last_steps = strip(option, thing, flat, scene)
            away = safe_slide(option.pick, [[hand_of(option.pick)[0][:3, 2] * -BACK]],
                              Route(scene, option.opened[0], None, ['desk'], CLOSE), '다가가기')
            rise = straighten(option, pick, thing, scene)
            out = safe_slide(rise[-1], OUTS, Route(scene, option.width, held, ['desk', *SLOT], CLOSE, load=option.load), '꺼내기')
            out = np.concatenate([rise, out[1:]])
            come = Route(scene, option.opened[0], target=(pick, thing['size'])).plan(start, away[-1])
            carry = Route(scene, option.width, held, load=option.load).plan(out[-1], lay[-1])
            home = Route(scene, SPREAD, target=(flat, thing['size'])).plan(last_steps[-1].path[-1], HOME)
        except ValueError as error:
            reasons.append(str(error))
            continue
        steps = [Step('벌리기', width=option.opened[0]), Step('책 앞으로', come), Step('다가가기', away[::-1], True),
                 Step('쥐기', width=option.width, grip=True), Step('빼기', out, True), Step('옮기기', carry),
                 Step('눕히기', lay[::-1], True), Step('놓기', width=option.opened[1]), Step('물러나기', leave, True),
                 *last_steps, Step('돌아가기', home)]
        note = f'아랫변부터 대고, 윗변이 {height:.0f}mm 위에 있을 때 놓는다'
        return Mission('math_book', steps, option, pick, flat, [note, *reasons])
    raise ValueError(f'방법 {len(options)}개가 모두 막혔습니다: { {r: reasons.count(r) for r in dict.fromkeys(reasons)} }')


def push(flat, distance, scene, thing, clear=60):
    """책 윗변을 벌린 두 손끝으로 distance만큼 미는 (다가가는 길, 미는 길, 물러나는 길)을 만든다."""
    along, edge = flat[:3, 0], flat[:3, 3] + flat[:3, 0] * (thing['size'][0] / 2)
    best = None
    for lean in np.radians([0, 10, 20, 30, 40, 50]):                 # 손을 로봇 쪽으로 눕힐수록 덜 뻗어도 된다.
        for side in (1, -1):
            into = np.array([0, 0, -np.cos(lean)]) - along * np.sin(lean)
            x = np.cross(along, into) * side
            x = x / np.linalg.norm(x)
            hand = np.eye(4)
            hand[:3, :3] = np.c_[x, np.cross(into, x), into]
            tip = edge + along * (PAD[0] / 2 * np.cos(lean) + 6) + [0, 0, 1]      # 손끝은 책 두께의 가운데보다 조금 위다.
            tip[2] = max(tip[2], flat[2, 3] + PAD[0] / 2 * np.sin(lean))
            hand[:3, 3] = tip - into * fingertip(SPREAD)              # 벌리면 손끝이 물러나므로 그만큼 더 내린다.
            try:
                begin = min((a for a in near_turns(solve_all(hand[None])[0, :2], HOME) if np.isfinite(a).all() and room(a) > 0),
                            key=lambda a: np.abs(a - HOME).max(), default=None)
                if begin is None:
                    raise ValueError('밀기: 팔이 닿지 않습니다')
                route = Route(scene, SPREAD, None, ['student_desk', 'desk'], CLOSE)
                down = safe_slide(begin, [[(0, 0, clear)]], route, '밀기 앞')
                go = slide(begin, -along * (distance + 6))
                if not route.free(go).all():
                    raise ValueError(f'밀기: {route.nearest(go)}에 닿습니다')
                up = safe_slide(go[-1], [[along * 10, (0, 0, clear)]], route, '밀고 물러나기')
            except ValueError:
                continue
            value = min(room(go).min(), room(down).min(), room(up).min())
            if best is None or value > best[0]:
                best = value, down, go, up
    if best is None:
        raise ValueError('책을 미는 자세가 없습니다')
    return best[1:]


def stand_up(option, thing, moved, scene):
    """쥔 책등을 들어, 반대쪽 긴 변을 책상에 댄 채 책을 세우고 조금 드는 (세우는 길, 드는 길)을 만든다.

    책을 눕힌 채 들면 무게가 손가락을 비틀어 놓친다. 세우면 무게가 책의 면을 따라 걸려 손가락이 버틴다.
    많이 세울수록 손이 높고 멀어져 팔이 닿지 않으므로, 세우면서 로봇 쪽으로 끌어온다.
    """
    long, wide, thick = thing['size']
    corner = np.array([0, -wide / 2, -thick / 2])                    # 책상에 대고 도는 변(책 기준)
    held = box_points(option.grasp, thing['size'])
    bare = Route(scene, option.width, None, ['student_desk'], CLOSE)
    reason = '팔이 닿지 않습니다'
    for top in (80, 70, 60, 50):
        for x, y in ((0, 0), (0, 80), (-80, 80), (0, 160), (-80, 160), (-160, 160), (-80, 240), (-160, 240), (-240, 240)):
            hands = []
            for share in np.linspace(0, 1, 25)[1:]:
                angle = np.radians(top) * share
                c, s = np.cos(angle), np.sin(angle)
                turn = np.eye(4)
                turn[1:3, 1:3] = [[c, -s], [s, c]]
                turn[:3, 3] = corner - turn[:3, :3] @ corner
                pose = moved @ turn
                pose[:3, 3] += [x * share, y * share, 2]             # 책상을 찍어 누르지 않게 조금 띄운다.
                hands.append(pose @ option.grasp)
            try:
                tilt = solve(hands, option.pick)
                if not bare.free(tilt).all():
                    raise ValueError(f'{bare.nearest(tilt)}에 닿습니다')
                lift = safe_slide(tilt[-1], [[(0, 0, 80)], [(0, 0, 50)], [(0, 0, 30)]],
                                  Route(scene, option.width, held, ['student_desk', 'desk'], 1, load=option.load), '들기')
                if not Route(scene, option.width, held, load=option.load).free(lift[-1:])[0]:
                    raise ValueError('들고 나서 주변과 너무 가깝습니다')
                return tilt, lift
            except ValueError as error:
                reason = str(error)
    raise ValueError(f'세우기: {reason}')


def spots(config):
    """책장에서 책을 꽂을 만한 자세들을 반환한다. 두 철판 사이에서 옆 책(버질)의 왼쪽과 오른쪽 틈 가운데 넓은 쪽을 쓴다.

    버질이 어떻게 꽂혀 있는지는 그때마다 다르므로, 실기에서는 사진에서 잰 상자를 config에 넣고 부른다.
    손가락은 철판보다 위로 지나갈 수 있어, 철판에 가까운 자리부터 해 본다.
    """
    place, boxes = config['places']['shelf_book'], config['boxes']
    half = config['things']['math_book']['size'][2] / 2

    def side(name, way):
        """상자의 왼쪽(+1)이나 오른쪽(-1) 끝의 y."""
        return boxes[name]['center'][1] + way * boxes[name]['size'][1] / 2
    right, left = side('slot_right', 1), side('slot_left', -1)
    gaps = [(right, 1, side('virgil', -1) - right), (left, -1, left - side('virgil', 1))] if 'virgil' in boxes else [(right, 1, left - right)]
    wall, way, wide = max(gaps, key=lambda gap: gap[2])
    rows = [wall + way * (half + gap) for gap in (8.5, 5, 12, 18, 25) if 2 * half + gap + 4 <= wide]
    if not rows:
        raise ValueError(f'책장의 틈이 {wide:.0f}mm라 책을 꽂을 수 없습니다. 옆 책을 먼저 옮겨 주세요')
    return [pose_at([place['at'][0], y, place['at'][2]], place['turn']) for y in rows]


def tidy(config=None, flat=None, tries=40):
    """책을 책장에 정리하는 Mission을 만든다. 꽂을 자리를 바꿔 가며 처음으로 되는 방법을 고른다."""
    config, reasons = config or load_scene(), []
    for shelf in spots(config):
        try:
            return tidy_at(config, shelf, flat, tries)
        except ValueError as error:
            reasons.append(f'y={shelf[1, 3]:.0f}에 꽂기: {error}')
    raise ValueError('\n'.join(reasons))


def tidy_at(config, shelf, flat, tries):
    """책을 책상 밖으로 밀어 내밀고, 나온 책등을 쥐어 세운 뒤 책장의 shelf 자세로 꽂는 Mission을 만든다. flat은 사진에서 잰 책 자세다."""
    config = {**config, 'hand': {**config['hand'], 'safety': SAFETY}}
    thing, places = config['things']['math_book'], config['places']
    flat = pose_at(places['desk_book']['at'], places['desk_book']['turn']) if flat is None else flat
    scene, reasons, found = without(config, 'desk_book'), [], []
    edge = scene.center[scene.names.index('student_desk')] - scene.half[scene.names.index('student_desk')]
    already = edge[1] - (flat[1, 3] - thing['size'][0] / 2)          # 이미 책상 밖으로 나온 길이
    for over in (135, 130, 120):                                     # 무게중심은 150이다. 145까지 밀면 시뮬에서 책이 떨어졌다.
        moved = flat.copy()
        moved[:3, 3] -= flat[:3, 0] * (over - already)
        try:
            found += [(option, over, moved) for option in
                      choose(thing, moved, [pivoted(shelf, angle) for angle in (0, 6, 10, 15, 20)], None, 'desk', scene, config, HOME,
                             tries, OVER, rests='both')]
        except ValueError as error:
            reasons.append(f'{over}mm 내밀기: {error}')
    for option, over, moved in sorted(found, key=lambda one: -one[0].score):
        held = box_points(option.grasp, thing['size'])
        try:
            down, go, up = push(flat, over - already, scene, thing)
            away = safe_slide(option.pick, [[hand_of(option.pick)[0][:3, 2] * -BACK]],
                              Route(scene, option.opened[0], None, [], CLOSE), '다가가기')
            tilt, lift = stand_up(option, thing, moved, scene)
            put = safe_slide(option.place, OUTS, Route(scene, option.width, held, ['desk', *SLOT], CLOSE, load=option.load), '꽂기')
            leave = safe_slide(option.place, [[OVER]], Route(scene, option.opened[1], None, ['desk'], CLOSE), '물러나기')
            first = Route(scene, SPREAD).plan(HOME, down[-1])
            come = Route(scene, option.opened[0], target=(moved, thing['size'])).plan(up[-1], away[-1])
            carry = Route(scene, option.width, held, load=option.load).plan(lift[-1], put[-1])
            home = Route(scene, option.opened[1], target=(shelf, thing['size'])).plan(leave[-1], HOME)
        except ValueError as error:
            reasons.append(str(error))
            continue
        steps = [Step('손가락 맞추기', width=SPREAD), Step('책 윗변으로', first), Step('내려가기', down[::-1], True), Step('밀기', go, True),
                 Step('밀고 물러나기', up, True), Step('벌리기', width=option.opened[0]), Step('책등 앞으로', come),
                 Step('다가가기', away[::-1], True), Step('쥐기', width=option.width, grip=True), Step('세우기', tilt, True),
                 Step('빼기', lift, True), Step('옮기기', carry), Step('꽂기', put[::-1], True), Step('놓기', width=option.opened[1]),
                 Step('물러나기', leave, True), Step('돌아가기', home)]
        return Mission('math_book', steps, option, flat, shelf, [f'책상 밖으로 {over}mm 내민다', *reasons], 'shelf_book', tuple(thing['size']))
    raise ValueError(f'방법 {len(found)}개가 모두 막혔습니다: { {r: reasons.count(r) for r in dict.fromkeys(reasons)} }')
