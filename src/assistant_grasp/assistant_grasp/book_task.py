"""책장의 수매씽을 꺼내 학생 책상에 눕히는 동작을 만든다. 로봇에는 접근하지 않는다. 정리는 book_tidy.py에 있다.

책은 얇고 휘어서 다른 물건처럼 바로 내려놓거나 집을 수 없다.
- 책등을 한 번만 쥔다(fetch). 책상과 나란히 끌어 빼고, 책등이 위로 오게 굴려서 들고, 펴지는 쪽부터 대고 눕힌다.
- 손끝은 책등의 좁은 곳만 쥐므로 들면 책이 쥔 곳을 축으로 돌아 책등에 매달린다(12월 29일 실기에서 약 90도). 그래서 로봇이
  먼저 그 자세로 돌려 놓고(roll), 덜 돌거나 더 돌아 매달려도 부딪히지 않게 계획한다(Route의 loose).
- 펼쳐지는 끝을 먼저 바닥에 대고 책등 쪽으로 끌며 눕혀 책장을 편다(hang_down). 책등은 떨어뜨리지 않고, 벌린 아래 손가락에 얹어
  바닥까지 내려 준 뒤 손가락을 뺀다(set_down).
"""
from dataclasses import replace

import numpy as np
from scipy.spatial.transform import Rotation

from .choose import BACK, choose, pose_at, without
from .gripper import fingertip
from .mission import CLOSE, HOME, Mission, Step, safe_slide
from .reach import body_balls, hand_of, near_turns, room, solve_all
from .route import Route, box_points, slide
from .shelf import closest, openings

RAISE = 6                           # 책을 끌 때 띄우는 높이(mm). 책상은 설정보다 2~6mm 높고 테이프도 붙어 있다.
ABOVE = 8                           # 눕힐 때 바닥에 닿을 변과 책상 사이에 남기는 틈(mm). 2mm면 책이 조금만 밀려도 책상을 찍어 눌렀다.
SAFETY = 1.3                        # 책등을 쥐고 들 때의 여유 배수. 책 무게(가정)를 RG2의 가장 센 힘으로 들어 2배까지는 안 된다.
MIDDLE = 10                         # 책등을 쥘 때 가운데에서 벗어나도 되는 거리(mm). 시뮬에서 25mm만 벗어나도 매달아 옮기는 동안 책이 손안에서 돌았다.
DRAG = 10                           # 놓은 뒤 손가락을 뺄 때 책이 끌려오는 거리의 가운데 값(mm). 이만큼 안쪽에 놓는다. 0~50mm로 매번 다르다.
FLOOR, FINGER = 5, 15               # 책등을 내려 줄 때 손가락과 책상 사이에 남기는 틈, 손가락의 두께(mm)
TWIST = 62                          # 책을 매달아 옮길 때 무게중심이 쥔 곳에서 옆으로 벗어나도 되는 거리(mm). 더 벗어나면 손안에서 돈다.
SLOT = ['slot_left', 'slot_right']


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
    # 책끼리 스치는 것은 괜찮다. 손가락은 옆 책에 닿으면 안 되므로 따로 검사한다.
    for route in (Route(scene, option.width, box_points(option.grasp, thing['size']), ['desk', *SLOT, 'virgil', 'books'], CLOSE),
                  Route(scene, option.width, None, ['desk', *SLOT, 'virgil'], CLOSE)):
        if not route.free(path).all():
            raise ValueError(f'똑바로 세우기: {route.nearest(path)}에 닿습니다')
    return path


def tipped(flat, angle, width=220):
    """눕힌 책 자세에서 앞마구리(책등 반대쪽)를 바닥에 댄 채 책등을 angle(라디안)만큼 든 자세를 반환한다."""
    across = np.cos(angle) * flat[:3, 1] + np.array([0, 0, np.sin(angle)])
    pose = flat.copy()
    pose[:3, :3] = np.c_[flat[:3, 0], across, np.cross(flat[:3, 0], across)]
    pose[:3, 3] = flat[:3, 3] - flat[:3, 1] * width / 2 + across * width / 2 + [0, 0, ABOVE / 2]
    return pose


def drag_and_stand(option, pick, thing, scene, held):
    """책등을 쥔 채 기운 그대로 앞으로 끌어내고, 옆 책들에서 벗어난 곳에서 세운 뒤 책등이 위로 오게 굴려 드는 관절 각도들."""
    reasons = []
    for distance in (165, 190, 140, 120, 100, 80):
        try:
            level = pick[:3, 1] * [1, 1, 0] / np.linalg.norm(pick[:2, 1])      # 잰 기울기를 따라가면 책상을 누르며 끌게 된다.
            drag = slide(option.pick, (0, 0, RAISE))
            drag = np.concatenate([drag, slide(drag[-1], level * distance)[1:]])
            bare = Route(scene, option.width, None, ['desk'], CLOSE)
            if not bare.free(drag).all():
                raise ValueError(f'끌기: {bare.nearest(drag)}에 닿습니다')
            moved = pick.copy()
            moved[:3, 3] += level * distance + [0, 0, RAISE]
            rise = straighten(replace(option, pick=drag[-1]), moved, thing, scene)
            return np.concatenate([drag, rise[1:], roll(rise[-1], option, thing, scene, held)[1:]])
        except ValueError as error:
            reasons.append(str(error))
    raise ValueError(' / '.join(dict.fromkeys(reasons)))


def roll(joints, option, thing, scene, held, pulls=(60, 120, 180, 0, 240)):
    """똑바로 선 책을 책상 바로 위에서 90도 굴려 책등이 위로 오게 한 뒤 드는 관절 각도들.

    세운 채 들면 책이 손안에서 저절로 돌고, 도는 동안에는 붙잡는 힘이 약해져 손가락에서 3cm쯤 빠져나왔다(시뮬). 로봇이 먼저
    돌려 두면 무게중심이 손 바로 아래에 있어 더 돌지 않는다.
    """
    now, (long, wide, _) = hand_of(joints)[0] @ np.linalg.inv(option.grasp), thing['size']
    front = now[:3, 1] * [1, 1, 0] / np.linalg.norm(now[:2, 1])      # 책등이 바라보던 쪽
    base = now[2, 3] - long / 2
    bare, reason = Route(scene, option.width, None, ['desk'], CLOSE), '팔이 닿지 않습니다'
    for far, side in [(far, side) for far in pulls for side in (0, -60, -120)]:      # 손이 위로 올라가며 멀어지므로 로봇 쪽으로 당긴다.
        hands = []
        for share in np.linspace(0, 1, 31)[1:]:
            c, s = np.cos(share * np.pi / 2), np.sin(share * np.pi / 2)
            along, spine = np.array([0, 0, c]) - front * s, front * c + np.array([0, 0, s])
            pose = np.eye(4)
            pose[:3, :3] = np.c_[along, spine, np.cross(along, spine)]
            pose[:2, 3] = now[:2, 3] + front[:2] * far * share + np.array([0, side]) * share ** 2
            pose[2, 3] = base + long / 2 * c + wide / 2 * s + 4 * share
            hands.append(pose @ option.grasp)
        try:
            path = solve(hands, joints)
            if not bare.free(path).all():
                raise ValueError(f'{bare.nearest(path)}에 닿습니다')
            up = safe_slide(path[-1], [[(0, 0, 80)], [(0, 0, 60)], [(0, 0, 45)]],
                            Route(scene, option.width, held, ['desk', *SLOT, 'books'], CLOSE, load=option.load), '들기')
            if not Route(scene, option.width, held, load=option.load, loose=True).free(up[-1:])[0]:
                raise ValueError('들고 나서 주변과 너무 가깝습니다')
            return np.concatenate([path, up[1:]])
        except ValueError as error:
            reason = str(error)
    raise ValueError(f'굴리기: {reason}')


def hang_down(option, flat, thing, scene, held, drifts=None):
    """책등이 위로 오게 매단 자세에서 앞마구리를 대고 눕히는 길을, 놓는 자세부터 거꾸로 만든다. drifts는 세우는 동안 옮겨도 되는 거리(x, y)들이다."""
    last = hand_of(option.place)[0] @ np.linalg.inv(option.grasp)
    angle = np.arcsin(np.clip(last[2, 1], -1, 1))
    # near가 음수면 눕히면서 책등 쪽으로 끌어 책장이 펴지고, 양수면 밀어 넣어 구겨지기 쉽다.
    ways = [flat[:3, 1] * near for near in (-60, -40, -20, 0, 60, 120, 180)] if drifts is None else [np.array([*way, 0.0]) for way in drifts]
    for top, way in [(top, way) for top in (80, 65, 50) for way in ways]:
        poses = [tipped(flat, a) for a in np.linspace(angle, np.radians(top), 16)[1:]]
        for pose, share in zip(poses, np.linspace(0, 1, 16)[1:]):
            pose[:3, 3] += way * share + np.array([0, 0, 8 * share])      # 닿기 전에는 높게, 눕힐수록 낮게 둔다.
        try:
            lay = solve([pose @ option.grasp for pose in poses], option.place)
            if not Route(scene, option.width, None, ['student_desk'], CLOSE).free(lay).all() \
                    or not Route(scene, option.width, held, ['student_desk'], CLOSE).free(lay).all():
                continue
            above = safe_slide(lay[-1], [[(0, 0, 50)], [(0, 0, 20)]],
                               Route(scene, option.width, held, ['student_desk'], CLOSE, load=option.load), '눕히기 앞')
        except ValueError:
            continue
        if Route(scene, option.width, held, load=option.load).free(above[-1:])[0]:
            return np.concatenate([lay, above[1:]])
    raise ValueError('책등을 위로 매단 채로는 팔이 닿지 않습니다')


def carry_level(start, goal, option, scene, held, axis):
    """책의 한 축(0 윗변 쪽, 1 책등 쪽)을 위로 둔 채 옮기는 길. 길을 뻗을 때마다 손을 바로잡는다(Route의 upright).

    그냥 찾은 길은 도중에 손이 기울어, 책이 손안에서 45도쯤 돌고 책장에 꽂히지 않았다(시뮬).
    """
    away, limit, grip = option.load
    load = away, np.minimum(limit, [TWIST, np.inf, np.inf]), grip
    return Route(scene, option.width, held, away=6, load=load, upright=option.grasp[axis, :3]).plan(start, goal)


def set_down(option, aim, thing, scene):
    """벌린 아래 손가락에 책등을 얹은 채 바닥 가까이 내려 주는 (내리는 길, 손가락을 빼는 길).

    손 몸통이 굵어 책과 나란히는 책등을 5cm 아래로 못 내린다. 벌린 틈만큼 손끝을 숙이면 손끝만 바닥에 닿을 듯 내려간다.
    """
    width, spine, reason = option.opened[1], aim[:3, 1], '팔이 닿지 않습니다'
    start = hand_of(option.place)[0]
    under = np.sign(-start[2, 0]) * np.array([width / 2, 0, 0]) + [0, 0, fingertip(width)]      # 아래 손가락 안쪽 면의 끝(손 기준)
    first = start[:3, :3] @ under + start[:3, 3]
    route = Route(scene, width, None, ['student_desk'], CLOSE)
    for lean in (25, 20, 30, 15, 10):                                # 손끝을 더 숙이는 각도
        for inside in (14, 20):                                      # 책등 밑에 남기는 손가락 길이(mm)
            hands, last = [], aim[:3, 3] + spine * (thing['size'][1] / 2 - inside)
            last = np.array([*(last[:2] + aim[:2, 0] * ((first - last) @ aim[:3, 0])), FLOOR + FINGER])
            for share in np.linspace(0, 1, 16)[1:]:
                hand = np.eye(4)
                hand[:3, :3] = Rotation.from_rotvec(np.cross(-spine, [0, 0, -1.0]) * np.radians(lean) * share).as_matrix() @ start[:3, :3]
                hand[:3, 3] = first * (1 - share) + last * share - hand[:3, :3] @ under
                hands.append(hand)
            try:
                down = solve(hands, option.place)
                if not route.free(down).all():
                    raise ValueError(f'{route.nearest(down)}에 닿습니다')
                return down, safe_slide(down[-1], [[spine * 45, spine * 20 + [0, 0, 50]], [spine * 45, (0, 0, 40)], [spine * 45]], route, '손가락 빼기')
            except ValueError as error:
                reason = str(error)
    raise ValueError(f'책등 내려 주기: {reason}')


def fetch(config, pick, tries=60, angles=(14, 20, 28, 36)):
    """책등을 한 번만 쥐고 학생 책상에 눕히는 Mission을 만든다.

    기운 대로 책등을 잡아 바닥에 끌어 빼내고, 아랫변을 축으로 똑바로 세워 든다. 책등이 위로 오게 매단 채 옮겨, 앞마구리부터 대고 눕힌다.
    """
    config = {**config, 'hand': {**config['hand'], 'safety': SAFETY}}
    thing, places, scene = config['things']['math_book'], config['places'], without(config, 'desk_book')
    flat = pose_at(places['desk_book']['at'], places['desk_book']['turn'])
    aim = flat.copy()
    aim[:3, 3] -= flat[:3, 1] * DRAG
    found, reasons = [], []
    for angle in angles:
        try:
            found += [(angle, option) for option in
                      choose(thing, pick, [tipped(aim, np.radians(angle))], 'desk', 'student_desk', scene, config, HOME, tries,
                             rests=True, allow=lambda grasps: (grasps.hand[:, 1, 2] < -.5) & (np.abs(grasps.arm[:, 0]) <= MIDDLE))]
        except ValueError as error:
            reasons.append(f'{angle}도: {error}')
    for angle, option in sorted(found, key=lambda one: (one[0], -one[1].score)):      # 낮은 데서 놓을수록 덜 미끄러진다.
        held = box_points(option.grasp, thing['size'])
        try:
            out = drag_and_stand(option, pick, thing, scene, held)
            down = hang_down(option, aim, thing, scene, held)
            carry = Route(scene, option.width, held, load=option.load, loose=True).plan(out[-1], down[-1])
            away = safe_slide(option.pick, [[hand_of(option.pick)[0][:3, 2] * -BACK]],
                              Route(scene, option.opened[0], None, ['desk'], CLOSE), '책등에 다가가기')
            come = Route(scene, option.opened[0], target=(pick, thing['size'])).plan(HOME, away[-1])
            lower, leave = set_down(option, aim, thing, scene)
            home = Route(scene, option.opened[1], target=(flat, thing['size'])).plan(leave[-1], HOME)
        except ValueError as error:
            reasons.append(str(error))
            continue
        steps = [Step('벌리기', width=option.opened[0]), Step('책등 앞으로', come), Step('다가가기', away[::-1], True),
                 Step('쥐기', width=option.width, grip=True), Step('빼기', out, True), Step('옮기기', carry),
                 Step('내려놓기', down[::-1], True), Step('놓기', width=option.opened[1]),
                 Step('책등 내려 주기', lower, True), Step('물러나기', leave, True),
                 Step('돌아가기', home)]
        return Mission('math_book', steps, option, pick, flat, [f'책등을 잡아 {angle}도에서 놓는다', *reasons], '', tuple(thing['size']))
    lean = np.degrees(np.arccos(np.clip(pick[2, 0], -1, 1)))
    hint = f'책이 {lean:.0f}도 기울어 있습니다. 조금 세워 보세요. ' if lean > 5 else ''
    raise ValueError(f'{hint}방법 {len(found)}개가 모두 막혔습니다: { {r: reasons.count(r) for r in dict.fromkeys(reasons)} }')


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
    seen, thing = config.get('seen'), config['things']['math_book']['size']
    if (home := place.get('home')) is not None:                      # 준비할 때 꺼낸 자리가 가장 확실한 빈칸이다.
        home = pose_at([place['at'][0], home, place['at'][2]], place['turn'])
        if seen is None:
            return [home]
        rows = [pose_at([home[0, 3], y, home[2, 3]], place['turn']) for y in np.arange(right + half + 1, left - half - 1, 2.0)]
        wide = []
        for row in rows:                                             # 책은 책상과 북엔드의 바닥 철판 위에 서므로, 그보다 높은 점만 본다.
            gap, height = closest(seen, row, thing)
            gap = np.abs(gap[height > 18])
            wide.append(np.partition(gap, 5)[5] if len(gap) > 5 else half + 20)
        if max(wide) >= 8:                                           # 똑바로 들어갈 틈이 있으면 원래 자리에 가까운 곳부터
            return sorted((row for row, room in zip(rows, wide) if room >= 8), key=lambda row: abs(row[1, 3] - home[1, 3]))[:1]
        if beside := openings(seen, home, thing):                    # 옆 책이 기울어 막았으면 그 옆에 기대어 세운다.
            return beside
        raise ValueError('책장에서 원래 자리가 막혔고, 옆에 기대어 세울 곳도 없습니다. 옆 책을 바로 세워 주세요')
    wall, way, wide = max(gaps, key=lambda gap: gap[2])
    rows = [wall + way * (half + gap) for gap in (8.5, 5, 12, 18, 25) if 2 * half + gap + 4 <= wide]
    if not rows:
        raise ValueError(f'책장의 틈이 {wide:.0f}mm라 책을 꽂을 수 없습니다. 옆 책을 먼저 옮겨 주세요')
    return [pose_at([place['at'][0], y, place['at'][2]], place['turn']) for y in rows]


def come_to(option, pose, size, scene, start):
    """쥐러 가는 (옆까지 가는 길, 곧게 다가가는 길)을 만든다. 손끝이 책을 건드리면 책이 밀려 떨어지므로 더 멀리서부터 다가간다."""
    reason = ''
    for back in (60, 75, 90, 110, 130, 45, 35):
        try:
            away = safe_slide(option.pick, [[hand_of(option.pick)[0][:3, 2] * -back]],
                              Route(scene, option.opened[0], None, [], CLOSE), '다가가기')
            come = Route(scene, option.opened[0], target=(pose, size)).plan(start, away[-1])
        except ValueError as error:
            reason = str(error)
            continue
        dense = np.concatenate([np.linspace(a, b, 60) for a, b in zip(come[:-1], come[1:], strict=True)])
        balls, radius, _ = body_balls(dense, option.opened[0])
        local = np.abs((balls - pose[:3, 3]) @ pose[:3, :3]) - np.array(size) / 2
        if (np.linalg.norm(np.maximum(local, 0), axis=2) - radius).min() > 4:
            return come, away[::-1]
        reason = '다가가는 손끝이 책에 스칩니다'
    raise ValueError(reason)
