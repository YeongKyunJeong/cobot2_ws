"""로봇 동작 기록을 읽는 코드를 시험한다. 가짜 실행 기록을 만들어 쓰며 로봇과 ROS는 필요 없다."""
import json
import os
import pickle
import time
from datetime import datetime

import numpy as np
import pytest

from assistant_hmi.cloud import POINT, LiveCloud, Shot, merge, shoot
from assistant_hmi.motion import CHART_POINTS, Motion, thin
from assistant_hmi import path_study
from assistant_hmi.motion_log import describe, distance, hands
from assistant_hmi.operator_calc import CalcShow
from assistant_hmi.plan_trace import KEEP, PlanTrace
from assistant_hmi.route_log import RouteLog

HOME, THERE = [0, 0, 90, 0, 90, 0], [20, 10, 90, 0, 80, 0]
BEGIN = datetime(2026, 12, 30, 11, 0, 0)


def write(folder, events, robot):
    """기록 두 파일에 줄을 이어 쓴다."""
    folder.mkdir(parents=True, exist_ok=True)
    for name, rows in (('events', events), ('robot', robot)):
        with (folder / f'{name}.jsonl').open('a', encoding='utf-8') as file:
            file.writelines(json.dumps(row, ensure_ascii=False) + '\n' for row in rows)


def make_run(root, name='1230_110000_session'):
    """지우개를 집어 옮기는 10초짜리 실행을 만든다. 5초에 J2 토크가 가장 크다."""
    grasp, place = np.eye(4), np.eye(4)
    pick = hands(THERE)[0]
    place[:3, 3] = 600, -400, 10
    path = [HOME, THERE]
    events = [
        {'t': 0, 'kind': 'start', 'percent': 80}, {'t': .5, 'kind': 'pose', 'thing': 'eraser', 'pose': pick.tolist()},
        {'t': 1, 'kind': 'plan', 'thing': 'eraser', 'score': .9, 'grasp': grasp.tolist(), 'pick': pick.tolist(),
         'place': place.tolist(), 'notes': [], 'steps': [['다가가기', None, 2], ['쥐기', 20, None], ['빼기', None, 2], ['놓기', 90, None]]},
        {'t': 2, 'kind': 'step', 'number': 1, 'name': '다가가기', 'path': path},
        {'t': 4, 'kind': 'step', 'number': 2, 'name': '쥐기', 'path': None},
        {'t': 4.5, 'kind': 'gripper', 'asked': 20, 'state': {'width_mm': 21.5, 'gripped': True}},
        {'t': 5, 'kind': 'step', 'number': 3, 'name': '빼기', 'path': path[::-1]},
        {'t': 8, 'kind': 'failed', 'thing': 'eraser', 'why': '놓쳤습니다'}]
    robot = []
    for at in np.arange(0, 10, .1).round(2).tolist():
        share = np.clip((at - 2) / 2, 0, 1) if at < 5 else 1 - np.clip((at - 5) / 2, 0, 1)
        joints = (np.array(HOME) + (np.array(THERE) - HOME) * share).tolist()
        robot += [{'t': at, 'what': 'joints', 'deg': joints, 'deg_s': [0] * 6},
                  {'t': at, 'what': 'joint_torque', 'value': [1, -80 if at == 5 else -30, 2, 3, 4, 5]},
                  {'t': at, 'what': 'tool_force', 'value': [3, 4, 0, 1, 1, 1]}]
    write(root / name, events, robot)
    (root / name / 'scene.yaml').write_text(
        'boxes: {desk: {center: [385, 0, -10], size: [1000, 600, 20]}}\nthings: {eraser: {size: [76, 28, 19]}}\n', encoding='utf-8')
    for file in (root / name).iterdir():                    # 지금 돌고 있는 실기로 보이지 않게 예전 파일로 만든다.
        os.utime(file, (BEGIN.timestamp() + 10,) * 2)
    return root / name


def add_photo(run, second=1):
    """HOME에서 400mm 앞의 평면을 찍은 사진 한 장을 실행에 더한다."""
    import cv2
    folder = run / 'photos' / '01_home'
    folder.mkdir(parents=True)
    cv2.imwrite(str(folder / '000.png'), np.full((72, 128, 3), 90, np.uint8))
    np.savez_compressed(folder / '000.npz', depth_mm=np.full((3, 72, 128), 400, np.uint16))
    (folder / '000.json').write_text(json.dumps({
        'saved': f'2026-12-30 11:00:0{second}', 'joints_deg': HOME, 'camera': {'k': [91, 0, 64, 0, 91, 36, 0, 0, 1]}}))
    (run / 'capture.yaml').write_text('camera_guess: {position: [0, 60, 40], turn: [0, 0, 0]}\n')


def note(folder, kind, **values):
    """모드 2의 trace.py와 같은 모양으로 계산 하나를 남기고 번호를 반환한다."""
    folder.mkdir(exist_ok=True)
    number = time.time_ns()
    (folder / f'{number}_1.pkl').write_bytes(pickle.dumps((kind, values)))
    return number


def note_grasps(folder):
    """잡을 곳 후보 네 개와 비교한 이동 둘을 남긴다."""
    start = np.radians([HOME, HOME])
    return note(folder, 'grasps', state=np.array([0, 1, 2, 3]), tips=np.array([[500, 0, z] for z in (0, 50, 100, 150)], float),
                moves=(start, np.radians([THERE, THERE]), np.array([1, 3]), np.array([0, 1]), np.array([0, .8]), 40),
                best=(hands(THERE)[0], 30.0, .8, 'reach'))


def note_route(folder):
    """양쪽에서 뻗은 가지, 부딪혀 버린 가지, 찾은 길을 남긴다."""
    ends = np.radians([HOME, THERE])
    return note(folder, 'route', trees=[(ends, [-1, 0]), (ends[::-1], [-1, 0])], path=ends, found=True, missed=[ends], checked=900)


@pytest.fixture
def motion(tmp_path):
    """실행 하나가 들어 있는 기록 폴더를 읽는 Motion을 제공한다."""
    make_run(tmp_path)
    return Motion(tmp_path)


def test_distance_to_path():
    """길 옆으로 벗어난 만큼을 거리로 센다."""
    line = np.array([[0, 0, 0], [100, 0, 0]], float)
    assert distance(np.array([[50, 3, 4], [-6, 0, 8], [100, 0, 0]], float), line) == pytest.approx([5, 10, 0])


def test_list_and_moment(motion):
    """지난 실행을 고르면 그때의 자세, 단계, 쥔 물건, 계획과의 차이를 보여 준다."""
    run, = motion.list()
    assert run['id'] == '1230_110000_session' and run['things'] == ['지우개'] and run['result'] == '실패'
    assert datetime.fromisoformat(run['begin']).replace(tzinfo=None) == BEGIN
    on_way = motion.view(run['id'], 3, 'joint_torque', None)
    assert not on_way['live'] and on_way['joints'] == pytest.approx([10, 5, 90, 0, 85, 0])
    assert on_way['steps'] == [['다가가기', 'ACTIVE'], ['쥐기', 'WAITING'], ['빼기', 'WAITING'], ['놓기', 'WAITING']]
    assert on_way['gap'] < 0.5 and on_way['route'] and not on_way['item']['held'] and on_way['item']['grasp']
    assert on_way['values']['force'] == [3, 4, 0] and on_way['width'] is None
    assert on_way['ages']['force'] == 0 and motion.view(run['id'], 9.9, 'gap', None)['chart']['times']
    holding = motion.view(run['id'], 6, 'gap', None)
    assert holding['item']['held'] and holding['width'] == 21.5 and holding['title'] == '빼기'
    assert np.array(holding['item']['pose']) == pytest.approx(hands(holding['joints'])[0], abs=.01)
    failed = motion.view(run['id'], 9, 'gap', None)
    assert failed['title'] == '실패' and failed['tone'] == 'bad' and failed['gap'] is None and failed['route'] == []
    assert [state for _, state in failed['steps']] == ['DONE', 'DONE', 'STOPPED', 'SKIPPED']
    assert motion.view('../../etc', 0, 'gap', None) is None


def test_off_path_is_seen(motion, tmp_path):
    """로봇이 계획한 길에서 벗어나면 그만큼 차이가 커진다."""
    name = '1230_120000_session'
    make_run(tmp_path, name)
    away = [3, 0, 90, 0, 90, 0]
    write(tmp_path / name, [{'t': 11, 'kind': 'step', 'number': 9, 'name': '다가가기', 'path': [HOME, HOME]}],
          [{'t': 12, 'what': 'joints', 'deg': away, 'deg_s': [0] * 6}])
    expected = np.linalg.norm(hands(away)[0][:3, 3] - hands(HOME)[0][:3, 3])
    assert expected > 15 and motion.view(name, 12, 'gap', None)['gap'] == pytest.approx(expected, abs=.1)


def test_live_run_is_followed(motion, tmp_path):
    """기록이 늘어나는 중이면 지금 모습으로 보고, 적는 중인 줄은 다 적힌 뒤에 읽는다."""
    robot = {'source': 'MOCK', 'joints': HOME, 'width': 96, 'title': '가짜 로봇'}
    assert motion.view('', None, 'angle', robot)['source'] == 'MOCK'
    folder = make_run(tmp_path, datetime.now().strftime('%m%d_%H%M%S_session'))
    os.utime(folder / 'robot.jsonl')
    first = motion.view('', None, 'angle', robot)
    assert first['source'] == 'RECORD' and first['live'] and first['at'] == pytest.approx(9.9)
    line = json.dumps({'t': 20, 'what': 'joints', 'deg': THERE, 'deg_s': [0] * 6})
    with (folder / 'robot.jsonl').open('a') as file:
        file.write(line[:30])
        file.flush()
        assert motion.view('', None, 'angle', robot)['at'] == pytest.approx(9.9)
        file.write(line[30:] + '\n')
    assert motion.view('', None, 'angle', robot)['joints'] == THERE
    os.utime(folder / 'robot.jsonl', (time.time() - 60,) * 2)
    assert motion.view('', None, 'angle', robot)['source'] == 'MOCK'


def test_connected_robot_only_has_joints(tmp_path):
    """기록이 없으면 연결된 로봇의 관절만 보이고 토크를 지어내지 않는다. 로봇도 없으면 없다고 한다."""
    motion = Motion(tmp_path / 'none')
    robot = {'source': 'ROS', 'joints': HOME, 'width': None, 'title': '로봇'}
    seen = motion.view('', None, 'joint_torque', robot)
    assert seen['joints'] == HOME and seen['chart']['times'] == [] and 'joint_torque' not in seen['values']
    assert len(motion.view('', None, 'angle', robot)['chart']['times']) == 2
    assert motion.view('', None, 'angle', None)['source'] == 'NONE' and motion.list() == []


def test_search_by_period_and_name(motion):
    """기간과 데이터 이름으로 거르고, 가장 큰 값과 그때 하던 단계를 알려 준다."""
    begin = BEGIN.timestamp()
    found = motion.search('joint_torque', begin, begin + 10)
    assert found['count'] == 100 and found['rows'][0]['t'] == 9.9
    peak = found['peaks'][1]
    assert (peak['name'], peak['value'], peak['t'], peak['stage']) == ('J2', -80, 5, '빼기')
    assert motion.search('joint_torque', begin + 2, begin + 3)['count'] == 11
    assert motion.search('joint_torque', begin - 100, begin - 50)['count'] == 0
    assert [row['values'] for row in motion.search('gripper', begin, begin + 10)['rows']] == [[21.5]]
    events = motion.search('events', begin + 4, begin + 9)['rows']
    assert [row['stage'] for row in events] == ['실패', '빼기', '그리퍼', '쥐기'] and '놓쳤습니다' in events[0]['note']


def test_thin_keeps_spikes():
    """점을 줄여도 잠깐 튄 값은 그래프에 남는다."""
    values = np.zeros((50000, 2))
    values[31234, 1] = -99
    times, few = thin(np.arange(50000.0), values)
    assert len(times) == len(few) == CHART_POINTS * 2 and few[:, 1].min() == -99 and (np.diff(times) >= 0).all()


def test_unknown_event_is_still_shown():
    """새로 생긴 종류의 기록도 화면이 멈추지 않고 이름대로 보인다."""
    assert describe({'t': 1, 'kind': 'wiped'}) == ('wiped', '', '')


def test_old_torque_is_marked(motion, tmp_path):
    """움직이는 동안 토크가 드물게 오면 얼마나 지난 값인지 알리고, 너무 오래되면 보이지 않는다."""
    name = '1230_110000_session'
    write(tmp_path / name, [], [{'t': at, 'what': 'joints', 'deg': HOME, 'deg_s': [0] * 6} for at in (13, 30)])
    assert motion.view(name, 13, 'gap', None)['ages']['joint_torque'] == pytest.approx(3.1)
    assert 'joint_torque' not in motion.view(name, 30, 'gap', None)['values']


def test_cloud_follows_time(motion, tmp_path):
    """사진을 찍기 전에는 점이 없고, 찍은 뒤에는 그 거리에 점이 있다."""
    add_photo(tmp_path / '1230_110000_session', second=3)
    name = '1230_110000_session'
    before, after = motion.view(name, 1, 'gap', None), motion.view(name, 6, 'gap', None)
    assert before['cloud'] == before['photo'] == '' and after['cloud'] and after['photo_at']
    spots = np.frombuffer(motion.cloud(name, 6), POINT)['spot']
    assert len(spots) > 50 and np.ptp(spots[:, 2]) <= 10     # HOME에서는 바로 아래를 보므로 높이가 같다.
    assert len(motion.cloud(name, 1)) == 0 and motion.photo(name, 1) is None and motion.photo(name, 6)[1:4] == b'PNG'


def test_moved_thing_leaves_no_points():
    """로봇이 가져간 물건의 점은 원래 자리에 남지 않고, 그 뒤에 새로 찍은 점은 남는다."""
    box, far = [[500, 0, 0]], [[700, 0, 0]]

    def shot(at, points):
        """깊이로 다시 확인할 수 없는 곳의 점만 있는 사진을 만든다."""
        away = np.eye(4)
        away[:3, 3] = 0, 0, -5000
        return Shot(at, np.array(points, float), np.zeros((len(points), 3), np.uint8), np.zeros((10, 10)), (10, 10, 5, 5), away)
    taken = [(5, np.eye(4) + np.array([[0, 0, 0, 500], [0] * 4, [0] * 4, [0] * 4]), [50, 50, 50])]
    assert len(merge([shot(1, box + far)], [])[0]) == 2
    assert len(merge([shot(1, box + far)], taken)[0]) == 1
    assert len(merge([shot(1, far), shot(9, box)], taken)[0]) == 2


def test_finished_calculation_is_dropped(tmp_path):
    """새 물건, 로봇의 움직임, 정한 계획, 시간에 따라 끝난 계산을 버린다."""
    folder = tmp_path / 'trace'
    note_grasps(folder)
    time.sleep(.01)
    trace = PlanTrace(folder)
    assert trace.poll() == [] and (folder / 'on').exists()   # 켜기 전에 남은 계산은 보이지 않는다.
    used, other = np.radians([HOME, THERE]), np.radians([THERE, HOME, THERE])
    first = note_grasps(folder)
    note(folder, 'route', trees=[], path=other, found=True)
    kept = note(folder, 'route', trees=[(used, [-1, 0])], path=used, found=True, missed=[], checked=9)
    note(folder, 'route', trees=[], path=None, found=False)
    assert len(trace.poll()) == 4
    note(folder, 'mission', thing='eraser', steps=[('reach', used, None), ('grip', None, 20)], grasp=None, place=None, size=None)
    assert [item[0] for item in trace.poll()] == [first, kept]
    json.dumps([trace.get(first), trace.get(kept)])          # 앱에 그대로 보낼 수 있다.
    second = note_grasps(folder)
    assert [item[0] for item in trace.poll()] == [second] and trace.get(first) is None
    trace.drop_before(time.time())
    assert trace.poll() == []
    third = note_grasps(folder)
    assert trace.poll()
    trace.items = [(third, time.time() - KEEP - 1, trace.items[0][2])]
    assert trace.poll() == []


def test_calculation_plays_once():
    """계산을 차례로 한 번만 보여 주고, 백엔드가 버리면 보이던 것도 사라진다."""
    show, route = CalcShow(), {'kind': 'route', 'trees': []}
    assert show.follow([1, 2]) == [1, 2] and show.playing() is None
    show.add(1, route)
    show.add(2, route)
    show.add(9, route)                                       # 이미 버린 계산의 늦은 답
    assert show.playing()[2] == 1 and 9 not in show.items
    show.begin -= .7
    assert show.playing()[2] == 2
    show.follow([2])
    assert show.playing()[2] == 2
    show.begin -= 10
    assert show.playing() is None
    show.follow([])
    assert not show.items


ROUTE_LOG = """12-31 10:00:00 실행: route_run pen --auto
12-31 10:00:05 새 물건 상자 1개. 이것을 피해 갑니다
12-31 10:00:05 새 물건(100, 100): 크기 20 x 20, 높이 90 mm
12-31 10:01:00 실행: route_run eraser --auto --go-home
"""
SEEN = """12-31 10:01:06 새 물건 상자 2개. 이것을 피해 갑니다
12-31 10:01:06 새 물건(480, -210): 크기 60 x 80, 높이 160 mm
12-31 10:01:06 새 물건(-20, 300): 크기 40 x 40, 높이 80 mm
"""


def test_route_log_shows_only_this_run(tmp_path):
    """마지막 실행에서 찾은 물건만 보이고, 프로그램이 끝나면 사라진다."""
    path, running = tmp_path / 'route_run.log', [False]
    log = RouteLog(path, lambda: running[0])
    path.write_text(ROUTE_LOG, encoding='utf-8')
    assert log.now() is None                                 # 돌고 있지 않으면 옛 기록이다.
    running[0], log.checked = True, 0
    first = log.now()
    assert first['title'] == '지우개 갖다주기' and first['note'] == '책상을 살피는 중' and first['blocks'] == []
    path.write_text(ROUTE_LOG + SEEN + '12-31 10:01:07 놓을 곳이 막힘. 옆의 빈 자리 X 512, Y -430 mm에 놓습니다\n', encoding='utf-8')
    os.utime(path, (time.time() + 5,) * 2)
    seen = log.now()
    assert seen['blocks'] == [[480, -210, 80, 60, 80, 160], [-20, 300, 40, 40, 40, 80]] and seen['place'] == [512, -430]
    path.write_text(ROUTE_LOG + SEEN + '12-31 10:01:08 중단: 피해 가는 길을 찾지 못함\n', encoding='utf-8')
    os.utime(path, (time.time() + 9,) * 2)
    assert log.now()['note'] == '피해 가는 길을 찾지 못함' and log.now()['tone'] == 'warn'
    running[0], log.checked, log.alive = False, 0, log.alive - 100
    assert log.now() is None


def test_best_way_is_followed(tmp_path):
    """한 이동에서 찾은 길을 비교해 가장 적게 도는 길을 고르고, 움직이면 지금 지나는 이동만 남긴다."""
    trace = PlanTrace(tmp_path / 'trace')
    around, short, last = [0, 60, 90, 0, 90, 0], [10, 20, 90, 0, 85, 0], [60, 10, 90, 0, 80, 0]

    def way(*path):
        ends = np.radians([path[0], path[-1]])
        return note(tmp_path / 'trace', 'route', trees=[(ends[:1], [-1]), (ends[1:], [-1])], path=np.radians(path), found=True, checked=5)
    trace.poll()
    numbers = [way(HOME, around, THERE), way(HOME, short, THERE), way(THERE, last)]
    trace.poll()
    first, second, third = map(trace.get, numbers)
    assert (first['turn'], second['turn'], third['turn']) == (1, 2, 1) and len(second['others']) == 1
    assert second['path'] != first['path'] and second['others'] == [first['path']]
    assert trace.route(HOME) == second['path']                # 떠나기 전에는 첫 이동, 도착하면 다음 이동을 보인다.
    assert trace.route(short) == second['path'] and trace.route(THERE) == third['path']
    assert trace.route([90, 0, 0, 0, 0, 0]) == []
    trace.keep_going(short)
    assert [item[0] for item in trace.items] == numbers[:2]
    again = way(HOME, around, THERE)                         # 가기 직전에 같은 길을 처음부터 다시 찾는다.
    trace.poll()
    assert [item[0] for item in trace.items] == [again] and trace.get(again)['turn'] == 1


def test_connected_robot_shows_what_it_avoids(tmp_path):
    """실제 로봇이 이어져 있고 카메라 화면을 볼 때 피할 물건과 지금 지나는 길을 보낸다."""
    path = tmp_path / 'route_run.log'
    path.write_text(ROUTE_LOG + SEEN, encoding='utf-8')
    motion = Motion(tmp_path / 'runs', PlanTrace(tmp_path / 'trace'), RouteLog(path, lambda: True))
    robot = {'source': 'ROS', 'joints': HOME, 'width': None, 'title': '로봇이 보내는 자세', 'cloud': ''}
    assert not motion.view('', None, 'angle', robot).get('blocks')
    motion.view('', None, 'angle', robot, watching=True)
    number = note_route(tmp_path / 'trace')
    seen = motion.view('', None, 'angle', robot, watching=True)
    assert seen['title'] == '지우개 갖다주기' and len(seen['blocks']) == 2 and seen['calc'] == [number] and len(seen['route']) > 2
    assert not motion.view('', None, 'angle', {**robot, 'source': 'MOCK'}, watching=True).get('blocks')
    json.dumps(seen)


def test_ways_are_compared():
    """막힌 것이 없으면 곧장 가는 길을, 새 물건이 막으면 막히지 않은 다른 길을 고른다."""
    free = path_study.study('eraser')
    assert [leg['title'] for leg in free] == ['지우개로 다가가기', '지우개 옮기기']
    assert all(leg['best'] == 0 and len(leg['ways']) >= 4 for leg in free)
    carry = path_study.study('eraser', [[480, -210, 90, 80, 80, 180]])[1]
    assert carry['ways'][0]['why'] == '새 물건에 막힘' and not all(carry['ways'][0]['good'])
    best = carry['ways'][carry['best']]
    assert carry['best'] and not best['why'] and all(best['good'])
    assert best['turned'] == min(way['turned'] for way in carry['ways'] if not way['why'])
    assert all(path_study.study(task) for task in path_study.LEGS)


def test_comparison_follows_the_task(tmp_path, monkeypatch):
    """책상을 다 살핀 뒤 한 번만 비교하고, 로봇이 직접 길을 찾으면 그것을 대신 보인다."""
    asked, path = [], tmp_path / 'route_run.log'
    monkeypatch.setattr(path_study, 'ask', lambda task, **what: asked.append((task, what)) or [{'kind': 'study', 'ways': [], 'best': None}])
    motion = Motion(tmp_path / 'runs', PlanTrace(tmp_path / 'trace'), RouteLog(path, lambda: True))
    robot = {'source': 'ROS', 'joints': HOME, 'width': None, 'title': '', 'cloud': '', 'task': ['eraser', 'a']}

    def look():
        """화면이 한 번 물어본 것처럼 하고 보일 계산의 번호들을 반환한다."""
        motion.view('', None, 'angle', robot, watching=True)
        time.sleep(.1)
        return motion.view('', None, 'angle', robot, watching=True)['calc']
    path.write_text(ROUTE_LOG + SEEN, encoding='utf-8')
    assert look() == [] and not asked                        # 아직 살피는 중이다.
    path.write_text(ROUTE_LOG + SEEN + '12-31 10:01:07 대략 위치: X 420, Y -100 mm. 그 위로 바로 갑니다\n'
                    '12-31 10:01:07 그림: datasets/eraser_route/last_look.png\n', encoding='utf-8')
    os.utime(path, (time.time() + 5,) * 2)
    number, = look()
    assert look() == [number] and motion.calculation(number)['blind'] is False
    assert asked == [('eraser', {'blocks': [[480, -210, 80, 60, 80, 160], [-20, 300, 40, 40, 40, 80]], 'spot': [420, -100]})]
    real = note_route(tmp_path / 'trace')
    assert look() == [real] and len(asked) == 1
    path.unlink()                                            # 로봇 프로그램이 다른 PC에 있으면 작업 관리자의 소식으로 안다.
    motion.route_log.running = lambda: False
    motion.route_log.checked = motion.route_log.alive = 0
    robot['task'] = ['pen', 'b']
    look()
    assert asked[-1] == ('pen', {})


def test_live_cloud_replaces_only_what_is_seen_again():
    """본 곳을 모두 쌓고, 다시 본 곳만 새 점으로 바꾼다. 움직이는 동안 본 것은 쌓지 않는다."""
    lens, guess, cloud = (600., 600., 320., 240.), {'position': [0, 0, 0], 'turn': [0, 0, 0]}, LiveCloud()
    left, right = [35, 0, 90, 0, 90, 0], [-35, 0, 90, 0, 90, 0]

    def see(number, joints, color, depth=400):
        """joints에서 고른 면을 본 것처럼 더하고, 화면에 나올 점들의 색을 반환한다."""
        picture = np.full((480, 640, 3), color, np.uint8)
        data = cloud.add(number, joints, lambda: shoot(0, np.full((1, 480, 640), depth, np.uint16), picture, lens, joints or HOME, guess, far=1000))
        return np.frombuffer(data, POINT)['color'][:, 0]
    see(1, left, 10)
    first = see(2, left, 10)
    assert set(first) == {10} and len(first) > 1000
    assert set(see(3, right, 20)) == {10, 20} and set(cloud.colors[:, 0]) == {10}     # 막 옮겨 왔다. 보이지만 아직 쌓지 않는다.
    see(4, right, 20)
    kept = (cloud.colors[:, 0] == 20).sum()
    assert kept > 1000 and 10 in cloud.colors[:, 0]
    see(5, left, 30, 370)
    again = see(6, left, 30, 370)                            # 면이 높아졌다. 다른 쪽에서 본 점은 그대로다.
    assert (again == 10).sum() < 0.1 * (again == 30).sum() and (again == 20).sum() > 0.8 * kept
    see(7, left, 40)
    assert not (see(8, left, 40) == 30).sum() > 0.02 * len(first)      # 치우면 빈 곳의 옛 점도 사라진다.
    assert set(see(9, None, 50)) == {50} and 20 in cloud.colors[:, 0]  # 로봇 자세를 모르면 섞지 않는다.
