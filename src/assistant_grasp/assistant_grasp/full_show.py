"""실기와 같은 순서 전체를 Gazebo 창으로 이어서 보여 준다. 실제 로봇과 ROS에는 접근하지 않는다.

사용: ./run.sh full          준비(지우개, 펜, 책) → 보드마카 지우개 → 정리(지우개, 펜, 책). 동작마다 창이 떴다가 스스로 닫힌다.
      ./run.sh full check    창 없이 결과만 확인한다.

실기와 다른 점: 카메라 대신 설정한 자리를 쓰고, 동작마다 HOME에서 시작해 HOME에서 끝난다.
"""
import multiprocessing
import sys
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from .book_task import fetch
from .book_tidy import next_move
from .book_trial import STARTS, lying_now, scenes
from .choose import load_scene
from .replay import TASKS, open_window
from .mission import simple, visit
from .stage import Luck, play, verdict
from .trace import tell

NAMES = {'eraser': '지우개', 'pen': '펜', 'book': '책', 'board_eraser': '보드마카 지우개'}
ORDER = [('eraser', 0), ('pen', 0), ('book', 0), ('board_eraser', 0), ('eraser', 1), ('pen', 1), ('book', 1)]
START = '똑바로 선 책'


def around(real, name, done):
    """지금 옮기는 것 말고 다른 물건들을 있는 자리에 상자로 놓는다. 컵에 꽂힌 펜은 기울어 있어 그리지 않는다."""
    for other in ('eraser', 'pen', 'board_eraser'):
        place = real['places'][TASKS[other, 0][int(done[other])]]
        if other == name or 'ends' in place:
            continue
        thing = real['things'][other]
        size = list(thing['size'])
        if abs(np.sin(np.radians(place['turn'][0]))) > .7:           # 긴 변이 y를 따라 놓인 물건
            size = [size[1], size[0], size[2]]
        real['boxes'][f'item_{other}'] = {'center': [*place['at'][:2], place['at'][2] + .3], 'size': size, 'mass': thing['mass']}


def job(order):
    """동작 하나를 계획하고 실행해 (성공, 설명, 책이 누운 자세)를 반환한다."""
    name, back, flat, done, window = order
    plan, real, lean = scenes(START, True)
    luck, book = Luck(np.zeros(2), 0.0, .4, 1.0, 1.0, 0.0, slide=.35, com=25), None
    luck.lean = lean
    if name == 'book':
        mission = next_move(plan, flat) if back else fetch(plan, np.array(STARTS[START][0], float))
    else:
        mission = visit() if name == 'board_eraser' else simple(*TASKS[name, back])
        if done['book']:
            real['boxes']['desk_book'] = load_scene()['boxes']['desk_book']
        else:
            real['boxes']['item_book'] = {'center': [803, -164.5, 151.5], 'size': [220, 10, 300]}
    around(real, name, done)
    tell(mission)
    result = play((mission, real, luck, None), open_window() if window else None, 2)
    if not result['finished'] or result['lag'] > 1:
        return False, f'팔이 막힘(뒤처짐 {result["lag"]:.1f}도)', flat, mission.goal
    if name == 'book' and not (back and mission.goal == 'shelf_book'):
        book = lying_now(result['states']['돌아가기'][0])
        return True, f'{mission.notes[0]}, 예상과 {np.linalg.norm((book - mission.place)[:2, 3]):.0f}mm 차이', book, mission.goal
    good, why, off, _ = verdict(mission, real, result)
    return good, f'{why}, {off:.0f}mm 차이', flat, mission.goal


def run(order):
    """Gazebo는 한 번 쓰면 새 프로그램이 필요해, 동작마다 따로 띄운다."""
    with multiprocessing.get_context('spawn').Pool(1) as pool:
        try:
            return pool.apply(job, (order,))
        except ValueError as error:
            return False, str(error), order[2], ''


def book_back(flat, done, window):
    """책 정리. 밀 때마다 놓인 자세를 다시 읽어 다음 동작을 정한다."""
    for _ in range(9):
        good, text, flat, goal = run(('book', 1, flat, done, window))
        yield good, text
        if not good or goal != 'turned':
            return


def main():
    """순서대로 한 번 보여 준다. check면 창 없이 여러 동작을 함께 돌려 빨리 끝낸다."""
    window, done, flat, orders = 'check' not in sys.argv[1:], dict.fromkeys(NAMES, False), None, []
    for name, back in ORDER:
        orders.append((name, back, None, dict(done), window))
        done[name] = not back and name != 'board_eraser'             # 보드마카 지우개는 판에 다녀와 제자리에 놓인다.
    if window:
        print('동작마다 잠깐 계산한 뒤 창이 뜹니다. 책은 30초쯤 계산합니다. 멈추려면 Ctrl+C를 누르세요.', flush=True)
    with ThreadPoolExecutor(1 if window else 4) as pool:
        waiting = [pool.submit(run, order) if order[:2] != ('book', 1) else None for order in (orders if not window else [])]
        for number, (name, back, _, before, _) in enumerate(orders):
            print(f'\n{number + 1}/{len(orders)} {NAMES[name]} {"정리" if back else "판에 다녀오기" if name == "board_eraser" else "준비"}', flush=True)
            results = book_back(flat, before, window) if (name, back) == ('book', 1) else [waiting[number].result() if waiting else run(orders[number])]
            for good, text, *more in results:
                print(f'  {"성공" if good else "실패"}: {text}', flush=True)
                if name == 'book' and more:
                    flat = more[0]


if __name__ == '__main__':
    main()
