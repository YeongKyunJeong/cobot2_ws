"""판 지우기 동작의 임시 버전. 판에 닿지 않고 HOME 위 허공에서 좌우로 휘적거린다. **실제 로봇이 움직인다.**

보드마카 지우개를 집거나 판에 대지 않으며 그리퍼도 건드리지 않는다. 시작할 때 사람이 Enter를 한 번 누른다.
"""
import numpy as np

from assistant_hmi.arm import frames, solve

from .tour import check


def make_wave(config):
    """[(이름, 관절 각도)] 경로를 만든다. 손 방향은 HOME 그대로다. 검사에 걸리면 ValueError를 낸다."""
    home, wave = [float(value) for value in config['move']['home']], config['erase']
    start = frames(np.radians(home))[-1]
    spots = [(0, 0)]
    for row in range(wave['rows']):
        side = wave['swing'] if row % 2 == 0 else -wave['swing']
        spots += [(row * wave['step'], side), (row * wave['step'], -side)]
    route = [('home', home)]
    for number, (x, y) in enumerate([*spots, (0, 0)]):
        goal = start.copy()
        goal[:3, 3] += np.array([x, y, wave['lift']]) / 1000
        joints = np.degrees(solve(goal, np.radians(route[-1][1])))
        route.append((f'wave_{number}', [float(value) for value in joints]))
    route.append(('home', home))
    for (_, now), (name, goal) in zip(route, route[1:]):
        reason = check(now, goal, config['move'])
        if reason:
            raise ValueError(f'{name}: {reason}')
    return route


def erase(arm, route, ask):
    """사람이 빈 Enter를 누르면 경로를 끝까지 따라간다. 다른 글자를 적으면 움직이지 않고 False를 반환한다."""
    if ask('로봇이 HOME 위에서 여러 번 이어서 움직입니다. 길에 사람과 물건이 없는지 보고, 비상정지에 손을 두고 Enter '
           '(다른 글자를 적으면 안 움직임): ').strip():
        print('움직이지 않았습니다')
        return False
    for (_, now), (_, goal) in zip(route, route[1:]):
        arm.move(now, goal)
    return True
