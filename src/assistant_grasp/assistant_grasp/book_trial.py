"""수매씽의 준비와 정리를 실기와 같은 순서로 Gazebo에서 이어서 시험한다. 실제 로봇과 ROS에는 접근하지 않는다.

사용: ./run.sh book_trial [횟수]     처음 자세, 미끄러운 정도, 무게, 무게 쏠림을 바꿔 가며 센다.
      ./run.sh book_trial 12 show      12번 시험하면서 0번은 Gazebo 창으로도 보여 준다.
      ./run.sh book_trial show [번호]  시험 하나를 Gazebo 창으로 본다. 준비 한 번과 정리 세 번이 차례로 창에 뜨고 스스로 닫힌다.

동작 하나가 끝날 때마다 책이 실제로 놓인 자세에 재는 오차를 더해 다음 계획을 세운다. 앞의 결과가 나쁘면 뒤도 그대로 어려워진다.
"""
import multiprocessing
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from .book_task import fetch
from .book_tidy import lying_pose, next_move
from .choose import load_scene
from .stage import Luck, play

# 12월 29일 실기에서 잰 (책 자세, 옆 책이 있는 y 범위와 기울기, 옆 책이 기댄 철판의 y, 책을 받치려면 있어야 하는 옆 책의 y)
STARTS = {
    '똑바로 선 책': ([[-.03287, -.99889, .03373, 803.0], [-.02632, -.03287, -.99911, -164.5], [.99911, -.03373, -.02521, 151.5], [0, 0, 0, 1]],
                (-116, -73, 8), -71),
    '16도 기댄 책': ([[-.02562, -.99775, -.062, 800.2], [.2814, .05231, -.95816, -125.2], [.95925, -.04199, .27943, 146.8], [0, 0, 0, 1]],
                (-107, -72, 11), -82, -119),
    '비틀린 책': ([[-.03, -.95, .31, 797.3], [-.02, -.31, -.95, -136.2], [.999, -.03, -.01, 151.4], [0, 0, 0, 1]], (-116, -73, 8), -71),
}
# 책을 준비할 때 이미 학생 책상에 있는 지우개와 펜. 정리할 때는 책보다 먼저 치워져 있다.
OTHERS = {'item_eraser': {'center': [655, -470, 6.8], 'size': [28, 76, 19], 'mass': .03}, 'item_pen': {'center': [590, -398, 2.8], 'size': [11, 133, 11], 'mass': .012}}


def case(seed):
    """시험 번호마다 (시작 이름, 흔든 값, 물건 재는 오차를 뽑을 난수)를 정한다."""
    r = np.random.default_rng(1000 + seed)
    luck = Luck(np.zeros(2), 0.0, r.uniform(.15, .6), r.uniform(.8, 1.25), r.uniform(.85, 1.1), r.normal(0, 1.5), slide=r.uniform(.2, .5),
                com=r.uniform(5, 45))
    return list(STARTS)[(0, 1, 0, 2)[seed % 4]], luck, r


def scenes(name, back=False):
    """(계획에 쓰는 배치, 시뮬에 쓰는 배치)를 만든다. 계획은 사진에서 잰 상자로, 시뮬은 실제로 기운 옆 책으로 한다."""
    (low, high, lean), plate, *stands = STARTS[name][1:]
    plan, real = load_scene(), load_scene()
    plan['boxes']['virgil'].update(center=[835, (low + high) / 2, 151], size=[180, high - low, 300])
    for scene in (plan, real):
        scene['boxes'].update({} if back else {label: dict(spec) for label, spec in OTHERS.items()})
    plan['places']['shelf_book']['home'] = -160
    real['boxes']['virgil']['center'][1] = stands[0] if stands else low + 13.5
    real['boxes']['slot_left']['center'][1] = plate
    real['boxes']['books']['center'][1] -= 3
    real['boxes'].pop('desk_book')
    return plan, real, lean


def lying_now(parts):
    """책 조각들의 자세에서 누운 책의 자세를 읽는다."""
    along, across = parts[:, :3, 0].mean(0), parts[-1, :3, 3] - parts[0, :3, 3]
    yaw = np.degrees(np.arctan2(along[1], along[0]))
    flat = np.eye(4)
    flat[:2, :2] = [[np.cos(np.radians(yaw)), -np.sin(np.radians(yaw))], [np.sin(np.radians(yaw)), np.cos(np.radians(yaw))]]
    flat[:3, 3] = [*parts[:, :2, 3].mean(0), 2.5]
    if abs(parts[:, 2, 3].mean() - 2.5) > 15 or abs(across[2]) > 40 or parts[:, 2, 2].mean() < .8:
        raise ValueError(f'책이 책상에 누워 있지 않습니다(높이 {parts[:, 2, 3].mean():.0f}mm)')
    return flat


def shaken(pose, r):
    """재는 오차를 더한 자세."""
    turn, noisy = np.radians(r.normal(0, 1)), pose.copy()
    noisy[:3, :3] = np.array([[np.cos(turn), -np.sin(turn), 0], [np.sin(turn), np.cos(turn), 0], [0, 0, 1]]) @ pose[:3, :3]
    noisy[:2, 3] += r.normal(0, 2, 2)
    return noisy


def stage(job):
    """동작 하나를 계획하고 실행해 (이름, 메모, 끝난 책 조각들, 결과)를 반환한다. 계획이 없으면 ValueError다."""
    name, back, true, seen, luck, window = job
    plan, real, lean = scenes(name, back)
    luck.lean = lean
    mission = next_move(plan, seen) if back else fetch(plan, seen)
    mission.pick = true
    if window:
        from .replay import open_window
        print(f'  ▶ {mission.notes[0]}', flush=True)
        window = open_window()
    result = play((mission, real, luck, None), window or None, 3)
    if not result['finished'] or result['lag'] > 1:
        raise ValueError(f'{mission.goal or "준비"}: 팔이 막혔습니다(뒤처짐 {result["lag"]:.1f}도)')
    return mission.goal, mission.notes[0], result['states']['돌아가기'][0], result['states'], result['moved'], mission.place


def alone(job):
    """Gazebo는 한 번 쓰면 새 프로그램이 필요해, 동작마다 따로 띄운다."""
    with multiprocessing.get_context('spawn').Pool(1) as pool:
        return pool.apply(stage, (job,))


def cycle(seed, window=False):
    """준비와 정리를 이어서 해 보고 결과를 한 줄씩 모아 반환한다."""
    name, luck, r = case(seed)
    lines = [f'{seed}번 {name}, 마찰 {luck.friction:.2f}, 무게 쏠림 {luck.com:.0f}mm, 무게 {luck.mass:.2f}배']
    good = {'준비': False, '정리': False}
    pick = np.array(STARTS[name][0], float)
    try:
        _, note, parts, states, moved, _ = alone((name, 0, pick, pick, luck, window))
        flat, hung = lying_now(parts), states['빼기'][0][-1][:3, 1][2]
        off, turn = np.linalg.norm((flat - lying_pose(load_scene()))[:2, 3]), abs(np.degrees(np.arctan2(-flat[0, 0], flat[1, 0])))
        touched = max(moved[label] for label in OTHERS)
        good['준비'] = off < 35 and turn < 10 and touched < 5
        lines.append(f'  준비: {off:.0f}mm, {turn:.0f}도 벗어남, 들었을 때 {np.degrees(np.arcsin(np.clip(hung, -1, 1))):.0f}도로 책등이 섬, 펜과 지우개 밀림 '
                     f'{touched:.0f}mm ({note})')
    except ValueError as error:
        lines.append(f'  준비 실패: {error}')
        flat = None
    if flat is None or not good['준비']:                             # 정리는 준비와 따로 센다.
        flat = lying_pose(load_scene())
        lines.append('  (정리는 설정한 자리에서 시작)')
    try:
        for _ in range(9):
            goal, note, parts, states, moved, place = alone((name, 1, flat, shaken(flat, r), luck, window))
            if goal != 'turned':
                break
            flat = lying_now(parts)
            lines.append(f'  {note}: 예상과 {np.linalg.norm((flat - place)[:2, 3]):.0f}mm 차이')
        middle, foot = parts[len(parts) // 2], (parts[len(parts) // 2] @ [-150, 0, 0, 1])[:3]
        off = np.linalg.norm(foot - (place @ [-150, 0, 0, 1])[:3])
        lean = np.degrees(np.arccos(np.clip(middle[2, 0], -1, 1)))
        good['정리'] = goal == 'shelf_book' and off < 30 and lean < 25
        lines.append(f'  꽂기: 아랫변이 {off:.0f}mm 벗어남, {lean:.0f}도 기욺 ({note})')
    except ValueError as error:
        lines.append(f'  정리 실패: {error}')
    lines.insert(1, f'  → 준비 {"성공" if good["준비"] else "실패"}, 정리 {"성공" if good["정리"] else "실패"}')
    return good, '\n'.join(lines)


def main():
    """횟수만큼 시험하거나, 시험 하나를 창으로 보여 준다."""
    options, begin = sys.argv[1:], time.time()
    numbers = [int(one) for one in options if one.isdigit()]
    if options[:1] == ['show']:
        print(cycle(numbers[0] if numbers else 0, True)[1])
        return
    results = []
    with ThreadPoolExecutor(4) as pool:
        for good, text in pool.map(lambda seed: cycle(seed, seed == 0 and 'show' in options), range(numbers[0] if numbers else 12)):
            print(text, flush=True)
            results.append(good)
    print(f'\n준비 {sum(one["준비"] for one in results)}/{len(results)}, 정리 {sum(one["정리"] for one in results)}/{len(results)} '
          f'({(time.time() - begin) / 60:.0f}분)')


if __name__ == '__main__':
    main()
