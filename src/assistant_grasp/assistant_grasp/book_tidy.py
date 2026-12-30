"""학생 책상에 누운 수매씽을 책장에 다시 꽂는 동작을 만든다. 로봇에는 접근하지 않는다.

책상에 붙은 얇은 책은 손가락을 밑에 넣을 수 없어, 책상 앞쪽 끝 밖으로 조금 나오게 민 뒤 쥔다(양쪽 끝에는 대가 서 있다). 책등과 윗변이
만나는 모서리 쪽 윗변을 쥔다. 책등 가운데를 쥐고 들면 책이 90도 돌아 매달려 책장 앞에서 세울 수 없지만, 여기를 쥐면 무게가 책을 거의
똑바로 세워 준다. 무게가 책등 쪽에 쏠려 있어(12월 29일 실측) 가장 쏠렸다고 본 무게중심이 늘 책상 안쪽에 남게 민다.

1. 책을 두 번에 나눠 TURN도 돌린다.  2. 오른쪽으로 밀고, 앞쪽으로 내민다.  3. 윗변을 쥐어 세워 들고, 덜 꽂은 뒤 책등을 밀어 넣는다.
밀 때마다 책을 다시 재고, next_move가 지금 자세를 보고 다음에 할 것을 고른다.
"""

from multiprocessing import get_context

import numpy as np

from .book_task import SAFETY, SLOT, carry_level, come_to, raised, solve, spots
from .choose import BACK, PAD, choose, load_scene, pose_at, without
from .gripper import fingertip
from .mission import CLOSE, HOME, Mission, Step, safe_slide
from .reach import hand_of, near_turns, room, solve_all
from .route import Route, box_points, slide

TURN = 93.0                         # 책을 돌리는 각도(도). 작으면 세울 때 팔이 막히고, 크면 책장에 깊이 넣지 못해 손을 빼자마자 넘어진다.
FIT, NEAR = (91.5, 95), (87, 104)   # 꽂을 수 있는 각도와, 오른쪽으로 밀기 전에는 이만하면 되는 각도. 나머지는 앞으로 내밀 때 맞춘다.
SLIP = 2.5                          # 책을 조금만 돌리면 이만큼(도) 덜 돈다. 짧게 밀면 책장만 눌린다(12월 30일 실기).
HALF = 55                           # 첫 번째로 돌리는 각도(도)
INSIDE = 16                         # 내민 뒤 가장 쏠린 무게중심이 책상 끝에서 안쪽에 남는 거리(mm)
PLACE = 482                         # 책을 쥘 때 책 가운데의 x(mm). 400보다 왼쪽이면 팔이 왼쪽 끝의 대에 닿는다.
PIVOT = 110                         # 옆면 끝을 밀 때 책이 도는 점. 무게중심에서 책 아랫변 쪽으로 이만큼 떨어져 있다(mm).
PIVOT_FOOT = 145                    # 아랫변 끝을 밀 때 도는 점. 책 가운데에서 책등 쪽으로 이만큼(mm). 무게 쏠림이 5~45mm일 때 두 손끝이 모두 닿아 있는 범위의 가운데다.
LAG, LAG_FOOT = .98, 1.0            # 손이 돈 각도 가운데 책이 따라 도는 비율. 긴 변을 밀 때와 짧은 변을 밀 때(12월 30일 실기에서 .99와 1.05). 시뮬에서는
                                    # 짧은 변이 .73이라 덜 돈다. 덜 돌면 한 번 더 밀면 된다.
DEEP = (100, 110, 120)              # 덜 넣는 거리(mm). 이보다 덜 넣으면 책장에 거의 걸치지 않아 손을 빼자마자 넘어진다(시뮬).
LEANT = [(far, slant) for slant in (0, -3, 3, -6, 6) for far in (125, 140, 110)]      # 옆 책에 기댈 때 (덜 넣는 거리, 비트는 각도). 앞의 것부터 쓴다. 자리마다 되는 것이 달라 빼지 않는다.
SLANTS = (0, 3, -3, 6, -6, 9, -9)   # 책장에 비스듬히 넣어 보는 각도(도). 책상에서 덜 돌거나 더 돈 만큼을 여기서 맞춘다.
SPREAD = 60.0                       # 책을 밀 때 벌리는 폭(mm). 두 곳을 밀어야 책이 돌지 않는다.
SOFT = 10                           # 펴지는 쪽을 밀면 책장이 먼저 눌려 이만큼 덜 움직인다(mm). 12월 30일 실기 5번에서 9~12mm였다. 그만큼 더 민다.
PULLS = [(x, y) for y in (0, 80, 160, 240) for x in (0, 80, -80, 160)]      # 책을 세우면서 옮겨 보는 거리(x, y)(mm)
GAP = 20                            # 책 옆면에서 이만큼 떨어진 곳에 내려간다(mm). 책이 조금 어긋나 있어도 밟지 않는다.
KEEP = 10                           # 가장 쏠렸다고 본 무게중심이 책상 끝에서 이보다 안쪽에 있어야 한다(mm).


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


def next_move(config, flat, tries=60):
    """누운 책의 지금 자세에서 다음에 할 Mission. goal이 'turned'면 하고 나서 책을 다시 재고 또 부른다."""
    now, left = turned(flat), left_in(config, flat)
    if left < KEEP:
        raise ValueError('책이 책상 앞쪽 끝에 너무 가까워 떨어질 수 있습니다. 책을 안쪽으로 옮겨 주세요')
    if not -50 < now < TURN + 20:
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
            return shelve(config, flat, tries)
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
    return shelve(config, flat, tries)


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


def shelve(config, out, tries=40, start=HOME):
    """내민 윗변을 쥐어 세우고 책장에 꽂는 Mission. 손가락이 옆 책 사이에 깊이 못 들어가면 조금 덜 넣고 책등을 밀어 마저 넣는다."""
    config = {**config, 'hand': {**config['hand'], 'safety': SAFETY}}
    reasons = []
    places = spots(config)
    slants = sorted(SLANTS, key=lambda one: abs(one - (TURN - turned(out))))
    ways = LEANT if abs(places[0][1, 0]) > .02 else [(far, slant) for far in DEEP for slant in slants]
    jobs = [(config, out, shelf, far, slant, tries, start) for far, slant in ways for shelf in places]
    if config.get('seen') is None:
        done = map(try_put, jobs)
    else:                                                            # 실기에서는 조합이 많아도 기다리지 않게 나눠서 한꺼번에 계산한다. 쓰는 것은 앞의 것부터다.
        pool = get_context('spawn').Pool(8)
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


def put_in(config, out, shelf, far, slant, tries, start):
    """책을 shelf 자리에 far만큼 덜, slant도 비스듬히 꽂고 책등을 미는 Mission."""
    thing, scene, reasons = {**config['things']['math_book'], 'turns': 2.5}, without(config, 'desk_book'), []

    def corner(grasps):
        """책등 쪽 윗변을 쥐는 후보. 무게중심에서 옆으로 60mm 넘게 벗어난 곳을 쥐면 들 때 책이 손안에서 돈다."""
        return (grasps.arm[:, 0] >= 35) & (grasps.arm[:, 1] >= -10) & (grasps.arm[:, 1] <= 60) & (grasps.hand[:, 0, 2] < -.6) & (grasps.patch > .3)
    aim = shelf.copy()
    aim[:3, 3] += [-far, 0, 3]
    aim = about(spot(aim, 0, -110), slant) @ aim                     # 먼저 들어가는 쪽은 틈 가운데에 두고 책등 쪽만 옆으로 돌린다.
    back = shelf.copy()
    back[1, 3] += (spot(aim, 0, 110) - spot(shelf, 0, 110))[1]       # 책등이 있는 줄에서 민다.
    leant = abs(shelf[1, 0]) > .02                                   # 옆 책에 기대어 놓은 책은 밀면 넘어진다(시뮬 4번 중 3번). 놓고 끝낸다.
    pressing = None if leant else press(back, far, scene)
    options = choose(thing, out, [aim], None, 'desk', scene, config, HOME, tries, rests='both', allow=corner)
    for option in sorted(options, key=lambda one: -one.score)[:12]:
        try:
            steps = put_steps(option, out, far, thing, scene, start, pressing)
        except ValueError as error:
            reasons.append(str(error))
            continue
        lean = float(np.degrees(np.arcsin(-shelf[1, 0])))
        note = (f'윗변을 쥐어 {far}mm 덜 넣고 놓는다' if leant else f'윗변을 쥐어 {far}mm 덜 넣고 책등을 민다') + (f'(책을 {slant:+d}도 비스듬히)' if slant else '')
        note += f', 옆 책에 {abs(lean):.0f}도 기대어 세운다' if abs(lean) > 1 else ''
        return Mission('math_book', steps, option, out, shelf, [note], 'shelf_book', tuple(thing['size']))
    raise ValueError('; '.join(dict.fromkeys(reasons)))


def press(shelf, far, scene):
    """덜 들어간 책의 책등을 닫은 손끝으로 far만큼 밀어 넣는 (다가가는 길의 거꾸로, 미는 길, 물러나는 길).

    손을 수평으로 뻗으면 팔꿈치가 한계보다 접히므로 위에서 비스듬히 댄다.
    """
    push, up, reason = -shelf[:3, 1], np.array([0, 0, 1.0]), '팔이 닿지 않습니다'
    route = Route(scene, 0, None, [], CLOSE)
    for height in (0, -30, 30):
        for pitch in np.radians([30, 45, 20, 60]):
            into = push * np.cos(pitch) - up * np.sin(pitch)
            for way in (1, -1):
                x = np.cross(up, push) * way
                hand = np.eye(4)
                hand[:3, :3] = np.c_[x, np.cross(into, x), into]
                # 기울면 패드의 위쪽 모서리가 먼저 닿으므로 그만큼 덜 간다.
                hand[:3, 3] = spot(shelf, height, 110) - push * (far + 12 + PAD[0] / 2 * np.sin(pitch))
                for begin in near_turns(solve_all(hand[None])[0, :2], HOME):
                    if not np.isfinite(begin).all() or room(begin) <= 0:
                        continue
                    try:
                        go = safe_slide(begin, [[push * (far + 12)]], route, '밀어 넣기')
                        away = safe_slide(begin, [[into * -BACK]], route, '책등 앞')
                        return away, go, safe_slide(go[-1], [[push * -(far + 12 + BACK)], [push * -40, up * 60]], route, '물러나기')
                    except ValueError as error:
                        reason = str(error)
    raise ValueError(f'책등을 밀어 넣지 못합니다: {reason}')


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
                lift = safe_slide(tilt[-1], [[(0, 0, 80)], [(0, 0, 50)], [(0, 0, 30)]],
                                  Route(scene, option.width, held, ['student_desk', 'desk'], 1), '들기')
                if not Route(scene, option.width, held).free(lift[-1:])[0]:
                    raise ValueError('들고 나서 주변과 너무 가깝습니다')
                return tilt, lift
            except ValueError as error:
                reason = str(error)
    raise ValueError(f'세우기: {reason}')


def put_steps(option, out, far, thing, scene, start, pressing):
    """윗변을 쥐어 세워 들고, 책장에 far만큼 덜 꽂고, 책등을 밀어 마저 넣는 단계들을 만든다."""
    size, held = thing['size'], box_points(option.grasp, thing['size'])
    ways = [[(0, 0, 5), (-gone, 0, 0), (0, 0, rise)] for gone in (230 - far, 200 - far, 170 - far) for rise in (60, 30, 12)]
    put = safe_slide(option.place, ways, Route(scene, option.width, held, ['desk', *SLOT, 'virgil', 'books'], CLOSE), '꽂기')
    leave = safe_slide(option.place, [[(0, 0, 60)], [hand_of(option.place)[0][:3, 2] * -BACK]],
                       Route(scene, option.opened[1], None, [], 1.5), '물러나기')
    come, near = come_to(option, out, size, scene, start)
    tilt, lift = stand(option, out, thing, scene)
    carry = carry_level(lift[-1], put[-1], option, scene, held, 0)
    steps = [Step('다시 벌리기', width=option.opened[0]), Step('윗변 앞으로', come), Step('윗변에 다가가기', near, True),
            Step('쥐기', width=option.width, grip=True), Step('세우기', tilt, True), Step('빼기', lift, True), Step('옮기기', carry, True),
            Step('꽂기', put[::-1], True), Step('놓기', width=option.opened[1]), Step('손 빼기', leave, True)]
    if pressing is None:
        return [*steps, Step('돌아가기', Route(scene, option.opened[1]).plan(leave[-1], HOME))]
    away, go, back = pressing
    turn_back, home = Route(scene, option.opened[1]).plan(leave[-1], away[-1]), Route(scene, 10).plan(back[-1], HOME)
    return [*steps, Step('책등 쪽으로', turn_back), Step('손가락 닫기', width=0.0), Step('책등 앞까지', away[::-1], True), Step('밀어 넣기', go, True), Step('물러나기', back, True),
            Step('돌아가기', home)]


def tidy(config=None, flat=None):
    """누운 책을 정리하는 첫 동작. 계획만 볼 때 쓴다. 실기와 시뮬은 next_move를 되풀이한다."""
    config = config or load_scene()
    return next_move(config, lying_pose(config) if flat is None else flat)
