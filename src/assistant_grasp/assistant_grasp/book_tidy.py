"""학생 책상에 누운 수매씽을 책장에 다시 꽂는 동작을 만든다. 로봇에는 접근하지 않는다.

책상에 붙은 얇은 책은 손가락을 밑에 넣을 수 없어, 책상 앞쪽 끝 밖으로 조금 나오게 민 뒤 쥔다(양쪽 끝에는 대가 서 있다). 책등과 윗변이
만나는 모서리 쪽 윗변을 쥔다. 책등 가운데를 쥐고 들면 책이 90도 돌아 매달려 책장 앞에서 세울 수 없지만, 여기를 쥐면 무게가 책을 거의
똑바로 세워 준다. 무게가 책등 쪽에 쏠려 있어(12월 29일 실측) 가장 쏠렸다고 본 무게중심이 늘 책상 안쪽에 남게 민다.

1. 책을 두 번에 나눠 TURN도 돌린다.  2. 오른쪽으로 밀고, 앞쪽으로 내민다.  3. 윗변을 쥐어 들고, 처진 채로 책장 안까지 가져가 아래 모서리부터 대고 세워 놓는다.
밀 때마다 책을 다시 재고, next_move가 지금 자세를 보고 다음에 할 것을 고른다.
"""

import os
from dataclasses import replace
from multiprocessing import get_context

import numpy as np
from scipy.spatial.transform import Rotation

from .book_task import come_to, raised, solve, spots
from .choose import BACK, FULL, PAD, choose, load_scene, pose_at, without
from .gripper import fingertip
from .mission import CLOSE, HOME, Mission, Step, safe_slide
from .reach import hand_of, near_turns, room, solve_all
from .route import Route, box_points, slide

TURN = 90.0                         # 책을 돌리는 각도(도). 88~91도일 때 가장 깊이 꽂힌다. 93도면 100mm, 90도면 75mm를 덜 넣는다(12월 30일 계산).
FIT, NEAR = (88, 92), (84, 101)   # 꽂을 수 있는 각도와, 오른쪽으로 밀기 전에는 이만하면 되는 각도. 나머지는 앞으로 내밀 때 맞춘다.
SLIP = 2.5                          # 책을 조금만 돌리면 이만큼(도) 덜 돈다. 짧게 밀면 책장만 눌린다(12월 30일 실기).
HALF = 55                           # 첫 번째로 돌리는 각도(도)
INSIDE = 16                         # 내민 뒤 가장 쏠린 무게중심이 책상 끝에서 안쪽에 남는 거리(mm)
PLACE = 482                         # 책을 쥘 때 책 가운데의 x(mm). 400보다 왼쪽이면 팔이 왼쪽 끝의 대에 닿는다.
PIVOT = 110                         # 옆면 끝을 밀 때 책이 도는 점. 무게중심에서 책 아랫변 쪽으로 이만큼 떨어져 있다(mm).
PIVOT_FOOT = 145                    # 아랫변 끝을 밀 때 도는 점. 책 가운데에서 책등 쪽으로 이만큼(mm). 무게 쏠림이 5~45mm일 때 두 손끝이 모두 닿아 있는 범위의 가운데다.
LAG, LAG_FOOT = .98, 1.0            # 손이 돈 각도 가운데 책이 따라 도는 비율. 긴 변을 밀 때와 짧은 변을 밀 때(12월 30일 실기에서 .99와 1.05). 시뮬에서는
                                    # 짧은 변이 .73이라 덜 돈다. 덜 돌면 한 번 더 밀면 된다.
DEEP = (30, 45, 15, 0)              # 덜 넣는 거리(mm). 앞의 것부터 쓴다. 30이면 철판 안에 11cm가 들어가고, 옆으로 1~2cm 옮겨도 팔에 여유가 있다. 0은 여유가 적다.
TILTS = (50, 55, 45, 40)        # 꽂을 때 손을 앞으로 눕히는 각도(도). 책은 쥔 곳을 축으로 돌아 늘 아래로 매달리므로 손만 눕혀도 된다. 눕히면 깊은 곳까지 팔이 닿는다.
RISE = 25                           # 매달린 책의 아래 모서리를 책장 안에서 이만큼(mm) 띄워 놓고 내린다.
WIDE = (44.0, 38.0, 32.0)           # 윗변으로 다가갈 때 벌리는 폭(mm). 넓은 것부터 해 본다.
SWAY = 10                           # 책을 매달아 옮기는 동안 손이 정한 기울기 범위를 벗어나도 되는 각도(도)
LOOSE = 1.0                         # 윗변을 쥘 때의 여유 배수. 책이 처지는 것은 막지 못해도 된다.
ASIDE = 72                          # 윗변에서 쥐는 곳이 무게중심에서 책등 쪽으로 벗어나도 되는 거리(mm)
SPREAD = 60.0                       # 책을 밀 때 벌리는 폭(mm). 두 곳을 밀어야 책이 돌지 않는다.
SOFT = 10                           # 펴지는 쪽을 밀면 책장이 먼저 눌려 이만큼 덜 움직인다(mm). 12월 30일 실기 5번에서 9~12mm였다. 그만큼 더 민다.
PULLS = [(x, y) for y in (0, 80, 160, 240) for x in (0, 80, -80, 160)]      # 책을 세우면서 옮겨 보는 거리(x, y)(mm)
GAP = 20                            # 책 옆면에서 이만큼 떨어진 곳에 내려간다(mm). 책이 조금 어긋나 있어도 밟지 않는다.
KEEP = 10                           # 가장 쏠렸다고 본 무게중심이 책상 끝에서 이보다 안쪽에 있어야 한다(mm).

STOOD = {}                          # 쥔 방법마다 계산해 둔 세우는 길


def lying_pose(config):
    """설정에 적힌, 학생 책상에 누운 책의 자세."""
    place = config['places']['desk_book']
    return pose_at(place['at'], place['turn'])


def front(config):
    """학생 책상 앞쪽 끝의 y(mm)."""
    desk = config['boxes']['student_desk']
    return desk['center'][1] - desk['size'][1] / 2


def left_in(config, flat):
    """가장 쏠렸다고 본 무게중심이 책상 앞쪽 끝에서 안쪽으로 남은 거리(mm)."""
    return float(spot(flat, 0, config['things']['math_book']['tips'])[1] - front(config))


def turned(flat):
    """책 윗변이 로봇 쪽(+y)에서 왼쪽(-x)으로 돌아간 각도(도)."""
    return float(np.degrees(np.arctan2(-flat[0, 0], flat[1, 0])))


def spot(flat, x, y):
    """책 기준의 한 점(윗변 쪽 x, 책등 쪽 y)이 있는 베이스 좌표."""
    return flat[:3, 3] + flat[:3, 0] * x + flat[:3, 1] * y


def about(point, degrees):
    """책상 위의 한 점 둘레로 도는 4×4 변환."""
    c, s = np.cos(np.radians(degrees)), np.sin(np.radians(degrees))
    turn = np.eye(4)
    turn[:2, :2] = [[c, -s], [s, c]]
    turn[:2, 3] = point[:2] - turn[:2, :2] @ point[:2]
    return turn


def shove(edge, along, moves, scene):
    """책의 옆면 위 한 점 edge에 두 손끝을 대고 moves(4×4 이동들)를 따라 민다. along은 옆면이 바라보는 쪽이다.

    (다가가는 길의 거꾸로, 미는 길, 물러나는 길)을 반환한다.
    """
    if (moves[1][:3, :3] @ edge + moves[1][:3, 3] - edge) @ along >= 0:
        raise ValueError('책에서 멀어지는 쪽으로 밀게 됩니다')
    best, reason = None, ''
    for lean in np.radians([0, 10, 20, 30, -10, -20, -30]):
        for side in (1, -1):
            into = np.array([0, 0, -np.cos(lean)]) - along * np.sin(lean)
            x = np.cross(along, into) * side
            x = x / np.linalg.norm(x)
            hand = np.eye(4)
            hand[:3, :3] = np.c_[x, np.cross(into, x), into]
            tip = edge + along * (PAD[0] / 2 * np.cos(lean) + GAP) + [0, 0, 1]
            tip[2] = max(tip[2], edge[2] + PAD[0] / 2 * abs(np.sin(lean)))
            hand[:3, 3] = tip - into * fingertip(SPREAD)
            try:
                begin = min((a for a in near_turns(solve_all(hand[None])[0, :2], HOME) if np.isfinite(a).all() and room(a) > 0),
                            key=lambda a: np.abs(a - HOME).max(), default=None)
                if begin is None:
                    raise ValueError('팔이 닿지 않습니다')
                route = Route(scene, SPREAD, None, ['student_desk', 'desk'], CLOSE)
                down = safe_slide(begin, [[(0, 0, 60)]], route, '밀기 앞')
                touch = slide(begin, -along * GAP)
                go = np.vstack([touch, solve([move @ hand_of(touch)[-1] for move in moves[1:]], touch[-1])[1:]])
                if not route.free(go).all():
                    raise ValueError(f'{route.nearest(go)}에 닿습니다')
                back = moves[-1][:3, :3] @ along
                up = safe_slide(go[-1], [[back * 10, (0, 0, 60)]], route, '밀고 물러나기')
            except ValueError as error:
                reason = str(error)
                continue
            value = min(room(go).min(), room(down).min(), room(up).min())
            if best is None or value > best[0]:
                best = value, down, go, up
    if best is None:
        raise ValueError(f'책 옆면을 미는 자세가 없습니다: {reason}')
    return best[1:]


def straight(flat, way, distance, scene, half, aside=0, soft=0):
    """책을 way 방향으로 곧게 distance만큼 미는 세 길과 옮겨진 자세. way의 반대쪽 변에서, 가운데보다 aside만큼
    책등 쪽을 민다. 무게가 쏠린 곳을 밀어야 책이 돌지 않는다. soft는 책장이 눌려 책이 덜 움직이는 거리다."""
    moves = []
    for far in np.linspace(0, distance, max(20, int(distance / 6))):
        moves.append(np.eye(4))
        moves[-1][:3, 3] = way * far
    return (*shove(flat[:3, 3] - way * half + flat[:3, 1] * aside, -way, moves, scene), flat + np.r_[np.c_[np.zeros((3, 3)), way * (distance - soft)], np.zeros((1, 4))])


def swing(flat, degrees, scene, foot=False, more=0):
    """책이 degrees도 돌도록 한쪽 끝을 원을 그리며 밀어 돌리는 세 길과 돌아간 자세. foot이면 짧은 변을, 아니면 펴지는 쪽(책등 반대쪽)의 긴 변을 민다.
    짧은 변은 더 돌릴 때는 아랫변, 너무 돌아 되돌릴 때는 윗변이다. 같은 변을 밀면 거꾸로 돌릴 수 없다.

    more는 덜 돌 것으로 보고 손을 더 돌리는 각도다.

    한쪽 끝을 밀면 책은 무게중심 너머의 한 점 둘레로 돈다. 손도 그 점 둘레로 돌면 두 손끝이 계속 닿아 있다. 펴지는 쪽을 밀면 책이
    앞으로(-y), 아랫변을 밀면 로봇 쪽으로 옮겨 가므로 번갈아 써서 책상 끝과 두 책상의 경계(4mm 턱)를 모두 피한다.
    """
    way, lag = np.sign(degrees), LAG_FOOT if foot else LAG
    edge, along, pivot = ((-150 * way, -75), -flat[:3, 0] * way, (0, PIVOT_FOOT)) if foot else ((100 * way, -110), -flat[:3, 1], (-PIVOT * way, 0))
    pivot, hand = spot(flat, *pivot), degrees / lag + way * more
    paths = shove(spot(flat, *edge), along, [about(pivot, angle) for angle in np.linspace(0, hand, max(10, int(abs(hand))))], scene)
    end = about(pivot, degrees) @ flat
    if not foot:                                                     # 짧은 변을 밀 때는 거의 미끄러지지 않았다(12월 30일 실기에서 8mm).
        end[:2, 3] += np.array([-13, 0]) * degrees / 55
    return (*paths, end)


def next_move(config, flat):
    """누운 책의 지금 자세에서 다음에 할 Mission. goal이 'turned'면 하고 나서 책을 다시 재고 또 부른다."""
    now, left = turned(flat), left_in(config, flat)
    if left < KEEP:
        raise ValueError('책이 책상 앞쪽 끝에 너무 가까워 떨어질 수 있습니다. 책을 안쪽으로 옮겨 주세요')
    if not -50 < now < TURN + 23:
        raise ValueError(f'책이 {now:.0f}도 돌아가 있습니다. 바로 놓아 주세요')
    desk = config['boxes']['desk']
    over = max(spot(flat, x, y)[1] for x in (-150, 150) for y in (-110, 110)) - (desk['center'][1] - desk['size'][1] / 2)
    if now < HALF - 15 and over > 0:                                 # 나무 책상이 4mm 높아, 걸친 채 돌리면 책이 턱에 걸린다.
        raise ValueError(f'책이 나무 책상 위로 {over:.0f} mm 걸쳐 있습니다. 학생 쪽으로 {over + 25:.0f} mm쯤 옮겨 주세요')
    scene = without(config, 'desk_book')
    if now < HALF - 15:
        *paths, end = swing(flat, HALF - now, scene)
        return shoving(config, flat, [('돌리기', *paths), end], f'{HALF - now:.0f}도 돌린다')
    if not NEAR[0] <= now <= NEAR[1]:
        near = about(spot(flat, -PIVOT * np.sign(TURN - now), 0), TURN - now) @ flat       # 긴 변을 밀면 정확하지만 책이 앞으로 나온다.
        *paths, end = swing(flat, TURN - now, scene, foot=now > TURN or left_in(config, near) < INSIDE + 20)
        return shoving(config, flat, [('돌리기', *paths), end], f'{TURN - now:.0f}도 더 돌린다')
    if (right := PLACE - flat[0, 3]) > 40:
        *paths, end = straight(flat, -flat[:3, 0], right, scene, 150, config['things']['math_book']['com'][1])
        return shoving(config, flat, [('책 밀기', *paths), end], f'오른쪽으로 {right:.0f}mm 민다')
    if not FIT[0] <= now <= FIT[1]:                                  # 긴 변의 한쪽 끝을 밀면 돌면서 앞으로도 조금 나온다.
        ahead = PIVOT * np.sin(np.radians(abs(TURN - now) + SLIP)) + 8        # 이만큼 앞으로 나온다. 앞쪽이 모자라면 짧은 변을 민다.
        *paths, end = swing(flat, TURN - now, scene, foot=left - ahead < INSIDE, more=SLIP)
        return shoving(config, flat, [('돌리기', *paths), end], f'{TURN - now:.0f}도 맞춘다')
    if left <= INSIDE + 18:                                          # 집을 수 있을 만큼 나왔으면 더 밀지 않고 바로 집는다.
        try:
            return shelve(config, flat, TILTS[:1] if left > INSIDE + 4 else TILTS)      # 더 내밀 수 있으면 오래 찾지 않는다.
        except ValueError:
            if left <= INSIDE + 4:                                   # 더 내밀 수는 없다. 각도가 다르면 짧은 변을 밀어 안쪽으로 들이면서 고친다.
                if abs(TURN - 1 - now) < 1.5:
                    raise
                *paths, end = swing(flat, TURN - 1 - now, scene, foot=True, more=SLIP)
                return shoving(config, flat, [('돌리기', *paths), end], f'{TURN - 1 - now:.0f}도 고쳐 다시 집어 본다')
    if left > INSIDE + 4:
        soft, far = SOFT + config.get('softer', 0), (left - INSIDE) / -flat[1, 1]
        *paths, end = straight(flat, flat[:3, 1], far + soft, scene, 110, soft=soft)
        return shoving(config, flat, [('내밀기', *paths), end], f'책을 책상 앞으로 {far:.0f}mm 내민다(책장이 눌리는 {soft:.0f}mm를 더 민다)')
    return shelve(config, flat)


def shoving(config, flat, parts, note):
    """(이름, 세 길)들을 이어 HOME에서 떠나 HOME으로 오는 Mission을 만든다. parts의 마지막은 책이 있을 자세다."""
    scene, steps, at = without(config, 'desk_book'), [Step('손가락 맞추기', width=SPREAD)], HOME
    *pushes, end = parts
    for name, down, go, up in pushes:
        steps += [Step(f'{name} 앞으로', Route(scene, SPREAD).plan(at, down[-1])), Step(f'{name}에 내려가기', down[::-1], True),
                  Step(name, go, True), Step(f'{name} 뒤 물러나기', up, True)]
        at = up[-1]
    steps.append(Step('돌아가기', Route(scene, SPREAD).plan(at, HOME)))
    if left_in(config, end) < KEEP:
        raise ValueError('밀고 나면 책이 책상 끝에 너무 가깝습니다')
    return Mission('math_book', steps, None, flat, end, [note], 'turned', tuple(config['things']['math_book']['size']))


def shelve(config, out, tilts=TILTS, tries=200, start=HOME):
    """내민 윗변을 쥐어 들고, 처진 채로 책장 안까지 가져가 아래 모서리부터 대고 세워 놓는 Mission."""
    config = {**config, 'hand': {**config['hand'], 'safety': LOOSE}}
    reasons = []
    jobs = [(config, out, shelf, far, tilt, tries, start) for tilt in tilts for far in DEEP for shelf in spots(config)]
    if config.get('seen') is None:
        done = map(try_put, jobs)
    else:                                                            # 실기에서는 조합이 많아도 기다리지 않게 나눠서 한꺼번에 계산한다. 쓰는 것은 앞의 것부터다.
        os.environ.update(OMP_NUM_THREADS='1', OPENBLAS_NUM_THREADS='1')      # 계산끼리 CPU를 다투지 않게 한다.
        pool = get_context('spawn').Pool(4)
        done = pool.imap(try_put, jobs)
    try:
        for mission, why in done:
            if mission is not None:
                return mission
            reasons.append(why)
    finally:
        if config.get('seen') is not None:
            pool.terminate()
    raise ValueError(f'책을 꽂는 방법이 모두 막혔습니다: { {r: reasons.count(r) for r in dict.fromkeys(reasons)} }')


def try_put(job):
    """다른 프로세스에서 put_in을 해 보고 (Mission, 이유)를 반환한다. 안 되면 Mission이 None이다."""
    try:
        return put_in(*job), ''
    except ValueError as error:
        return None, str(error)


def leaned(grasps, aim, tilt):
    """책은 aim에 바로 서 있고 손만 쥔 곳을 축으로 tilt도 앞으로 눕힌, 후보마다의 놓을 자세 (N, 4, 4)."""
    c, s, at = np.cos(np.radians(tilt)), np.sin(np.radians(tilt)), grasps.hand[:, :2, 3]
    turn = np.broadcast_to(np.eye(4), (len(at), 4, 4)).copy()
    turn[:, :2, :2] = [[c, -s], [s, c]]
    turn[:, :2, 3] = at - at @ turn[0, :2, :2].T
    return aim @ turn


def set_upright(option, aim, thing, scene):
    """처진 책의 안쪽 아래 모서리를 축으로 책을 세우는 길을, 다 선 자리에서 거꾸로 만든다. (길, 시작할 때 손이 눕는 각도의 차이(도))를 반환한다.

    곧장 내리면 모서리가 손 바로 밑에서 책상에 걸려 책장이 눌리고 펼쳐진다(12월 30일 실기). 책은 손안에서 천천히만 미끄러지므로
    손도 책과 함께 돌린다. 팔이 닿지 않으면 덜 돌린다.
    """
    (long, wide, _), grip, com = thing['size'], option.grasp[:3, 3], thing['com']
    arm = np.array([grip[0] + long / 2, grip[1] + wide / 2])         # 모서리에서 쥔 곳까지(책 윗변 쪽, 책등 쪽)
    hang = np.arctan2(grip[1] - com[1], grip[0] - com[0])            # 무게대로 매달렸을 때 처지는 각도
    last, reason = hand_of(option.place)[0], ''
    axis, held = aim[:3, 2], (aim @ [*grip, 1])[:3]
    for share in (1, .75, .5):
        hands = []
        for angle in np.linspace(0, hang, 12)[1:]:
            c, s = np.cos(angle), np.sin(angle)
            move = aim[:3, :2] @ (np.array([c * arm[0] + s * arm[1], -s * arm[0] + c * arm[1]]) - arm)
            turn = Rotation.from_rotvec(-axis * angle * share).as_matrix()
            hand = np.eye(4)
            hand[:3, :3], hand[:3, 3] = turn @ last[:3, :3], held + move + turn @ (last[:3, 3] - held)
            hands.append(hand)
        try:
            path = solve(hands, option.place)
            path = np.concatenate([path, slide(path[-1], (0, 0, RISE))[1:]])
            route = Route(scene, option.width, None, [], CLOSE)
            if not route.free(path).all():
                raise ValueError(f'{route.nearest(path)}에 닿습니다')
            return path, float(np.degrees(hang * share))
        except ValueError as error:
            reason = str(error)
    raise ValueError(f'꽂기: {reason}')


def put_in(config, out, shelf, far, tilt, tries, start):
    """책을 shelf 자리에 far만큼 덜, 손을 tilt도 눕혀 꽂는 Mission."""
    thing, scene, reasons = {**config['things']['math_book'], 'turns': 2.5}, without(config, 'desk_book'), []

    def corner(grasps):
        """책등 쪽 윗변을 쥐는 후보. 책은 손안에서 돌아 처지므로, 처진 모양으로 부딪히지 않는지는 옮기는 길에서 본다."""
        return (grasps.arm[:, 0] >= 35) & (grasps.arm[:, 1] >= -10) & (grasps.arm[:, 1] <= ASIDE) & (grasps.hand[:, 0, 2] < -.6) & (grasps.patch > .3)
    aim = shelf.copy()
    aim[:3, 3] += [-far, 0, 3]
    options = choose(thing, out, [lambda grasps: leaned(grasps, aim, tilt)], None, 'desk', scene, config, HOME, tries, rests='both', allow=corner, pivots=True)
    able = []
    for option in options:                                           # 점수가 높아도 세워 넣는 길이 없을 수 있다. 되는 것만 먼저 추린다.
        try:
            put = set_upright(option, aim, thing, scene)
        except ValueError as error:
            reasons.append(str(error))
            continue
        able.append((min(option.score, float(room(put[0]).min()) / FULL['관절']), option, put))
    for _, option, put in sorted(able, key=lambda one: -one[0])[:12]:
        try:
            steps = put_steps(option, out, put, tilt, thing, scene, start)
        except ValueError as error:
            reasons.append(str(error))
            continue
        note = '윗변을 쥐어 처진 채로 책장 안까지 가져가, 아래 모서리부터 대고 세워 놓는다' + (f'({far}mm 덜 넣는다)' if far else '')
        return Mission('math_book', steps, option, out, aim, [note], 'shelf_book', tuple(thing['size']))
    raise ValueError('; '.join(dict.fromkeys(reasons)))


def stand(option, out, thing, scene):
    """윗변을 쥔 채 아랫변을 책상에 대고 책을 세우는 길과 드는 길. 팔이 닿게 아랫변을 조금 끌어도 된다."""
    held, reason = box_points(option.grasp, thing['size']), '팔이 닿지 않습니다'
    bare = Route(scene, option.width, None, ['student_desk'], CLOSE)
    for top in (80, 70, 60):
        for x, y in PULLS:
            hands = []
            for share in np.linspace(0, 1, 28)[1:]:
                pose = raised(out, np.radians(top) * share)
                pose[:3, 3] += [x * share, y * share, -4 * share - 8 * (1 - share) + 2]
                hands.append(pose @ option.grasp)
            try:
                tilt = solve(hands, option.pick)
                if not bare.free(tilt).all():
                    raise ValueError(f'{bare.nearest(tilt)}에 닿습니다')
                lift = safe_slide(tilt[-1], [[(0, 0, 120)], [(0, 0, 100)], [(0, 0, 80)]],
                                  Route(scene, option.width, held, ['student_desk', 'desk'], 1), '들기')
                if not Route(scene, option.width, held).free(lift[-1:])[0]:
                    raise ValueError('들고 나서 주변과 너무 가깝습니다')
                return tilt, lift
            except ValueError as error:
                reason = str(error)
    raise ValueError(f'세우기: {reason}')


class Hanging(Route):
    """매단 책을 옮기는 길. 손을 처음의 똑바른 쪽과 놓을 때의 눕힌 쪽(tilt도) 사이로만 기울인다.

    고무가 책을 꽉 물면 책이 손을 따라 돈다. 길이 멋대로 기울면 책이 50도 넘게 들린 채 책장에 왔다(12월 30일 시뮬, 마찰 0.8).
    """

    def __init__(self, scene, option, held, tilt):
        """option은 쥔 방법, held는 쥔 책의 점들이다."""
        away, limit, grip = option.load
        super().__init__(scene, option.width, held, away=6, load=(away, np.array([np.inf, *limit[1:]]), grip), loose='only')
        self.tilt, self.along, self.spine = tilt, option.grasp[0, :3], option.grasp[1, :3]      # 책의 윗변 쪽과 책등 쪽(손 기준)
        half = np.radians(tilt / 2)
        self.upright = self.along * np.cos(half) - self.spine * np.sin(half)

    def leaning(self, joints):
        """손이 앞으로 누운 각도(도) (N,)."""
        up = hand_of(joints)[:, 2, :3]
        return np.degrees(np.arctan2(-up @ self.spine, up @ self.along))

    def free(self, joints):
        """원래 검사에 손의 기울기를 더한다."""
        joints = np.atleast_2d(joints)
        return (np.abs(self.leaning(joints) - self.tilt / 2) <= self.tilt / 2 + SWAY) & super().free(joints)

    def level(self, joints):
        """너무 기울었으면 두 자세의 가운데 기울기로 손을 바로잡는다."""
        fine = np.abs(self.leaning(joints[None])[0] - self.tilt / 2) <= self.tilt / 2 + SWAY - 4 and self.swing(hand_of(joints[None])[:, :3, :3])[0] <= .8
        if fine:
            return joints
        keep, self.load = self.load, (self.load[0], np.zeros(3) + 1e-9, self.load[2])      # 늘 바로잡게 한다.
        try:
            return super().level(joints)
        finally:
            self.load = keep


def come_wide(option, out, size, scene, start):
    """되도록 넓게 벌려 윗변으로 다가가는 (벌릴 폭을 바꾼 option, 가는 길, 다가가는 길).

    책상 밖으로 나온 책등 쪽은 5mm쯤 처져서, 22mm만 벌리면 아래 손가락이 윗변을 밀어냈다(12월 30일 시뮬).
    """
    reason = ''
    for width in WIDE:
        wide = replace(option, opened=(width, option.opened[1]))
        try:
            return wide, *come_to(wide, out, size, scene, start)
        except ValueError as error:
            reason = str(error)
    raise ValueError(reason)


def put_steps(option, out, putting, tilt, thing, scene, start):
    """윗변을 쥐어 세워 들고, 책장 안에 매단 채 가져가, 모서리부터 대고 세워 놓는 단계들을 만든다. putting은 set_upright의 결과다."""
    size, held = thing['size'], box_points(option.grasp, thing['size'])
    put, turned_with = putting
    leave = safe_slide(option.place, [[(0, 0, 60)], [hand_of(option.place)[0][:3, 2] * -BACK]],
                       Route(scene, option.opened[1], None, [], 1.5), '물러나기')
    option, come, near = come_wide(option, out, size, scene, start)
    key = option.pick.tobytes() + option.grasp.tobytes() + out.tobytes()
    if key not in STOOD:                                             # 세우는 길은 어디에 꽂든 같다. 한 번만 계산한다.
        try:
            STOOD[key] = stand(option, out, thing, scene)
        except ValueError as error:
            STOOD[key] = str(error)
    if isinstance(STOOD[key], str):
        raise ValueError(STOOD[key])
    up, lift = STOOD[key]
    carry = Hanging(scene, option, held, tilt - turned_with).plan(lift[-1], put[-1], 400)
    return [Step('다시 벌리기', width=option.opened[0]), Step('윗변 앞으로', come), Step('윗변에 다가가기', near, True),
            Step('쥐기', width=option.width, grip=True), Step('세우기', up, True), Step('빼기', lift, True), Step('옮기기', carry, True),
            Step('꽂기', put[::-1], True), Step('놓기', width=option.opened[1]), Step('손 빼기', leave, True),
            Step('돌아가기', Route(scene, option.opened[1]).plan(leave[-1], HOME))]


def tidy(config=None, flat=None):
    """누운 책을 정리하는 첫 동작. 계획만 볼 때 쓴다. 실기와 시뮬은 next_move를 되풀이한다."""
    config = config or load_scene()
    return next_move(config, lying_pose(config) if flat is None else flat)
