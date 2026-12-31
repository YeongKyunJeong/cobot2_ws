"""모드 고르기(scripts/robot_mode.py)와 모드 2 실행(scripts/mode2.py)의 시험. 로봇은 쓰지 않는다."""
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT/'scripts'))
import robot_mode as rm  # noqa: E402

BOTH = {'pen_fetch', 'pen_return', 'eraser_fetch', 'eraser_return', 'book_fetch'}


@pytest.fixture(autouse=True)
def memory(tmp_path, monkeypatch):
    monkeypatch.setattr(rm, 'LAST', tmp_path/'log/robot_mode.json')


def test_only_the_agreed_tasks_have_two_modes():
    assert {name for name, task in rm.TASKS.items() if task[3]} == BOTH
    for name in rm.TASKS.keys()-BOTH:
        with pytest.raises(ValueError, match='모드 1만'):
            rm.pick_mode(name, 2)


def test_every_command_points_to_a_real_program():
    for name, (_, first, trial, second) in rm.TASKS.items():
        for line in filter(None, (first, trial, second)):
            assert (ROOT/'scripts'/line.split()[0]).exists(), name


def test_commands():
    def tail(*args, **more):
        line = rm.command(*args, **more)
        return [Path(line[1]).name, *line[2:]]
    assert tail('pen_fetch', 1, auto=True) == ['route_run.py', 'pen', '--go-home', '--auto']
    assert tail('pen_fetch', 1, hover=True) == ['route_run.py', 'pen', '--hover', '--go-home', '--ask']  # 로봇 서버는 auto를 안 주므로 Enter를 기다린다
    assert tail('eraser_return', 2, step=True) == ['mode2.py', 'eraser', 'return', '--step']
    assert tail('scan', 1, page='left') == ['page_scan.py', 'scan', '--page', 'left', '--ask']
    assert tail('write', 1, words=['2x=10', 'x=5']) == ['pen_write.bash', '2x=10', 'x=5']


@pytest.mark.parametrize('args, more', [
    (('pen_fetch', 2), dict(auto=True)), (('pen_fetch', 2), dict(hover=True)), (('pen_fetch', 1), dict(step=True)),
    (('pen_fetch', 1), dict(page='left')), (('wipe', 1), dict(words=['1'])), (('write', 1), {}), (('write', 1), dict(hover=True, words=['1']))])
def test_a_choice_that_would_be_ignored_is_refused(args, more):
    with pytest.raises(ValueError):
        rm.command(*args, **more)


def test_typed_command_moves_without_enter_unless_asked(monkeypatch):
    lines = []
    monkeypatch.setattr(rm, 'run', lambda line: lines.append(line) or 1)

    def go(*words):
        monkeypatch.setattr(sys, 'argv', ['robot_mode.py', *words])
        rm.main()
        return lines[-1]
    assert go('pen_fetch')[-1] == '--auto' and go('pen_fetch', '--ask')[-1] == '--ask' and go('scan')[-1] == '--auto'
    assert not {'--auto', '--ask'} & {*go('pen_fetch', '--mode', '2'), *go('write', 'x=5')}
    for words in (('pen_fetch', '--mode', '2', '--ask'), ('write', 'x=5', '--ask'), ('pen_fetch', '--mode', '2', '--auto')):
        with pytest.raises(SystemExit):
            go(*words)


def test_return_follows_the_mode_that_brought_it(monkeypatch):
    codes = [0]
    monkeypatch.setattr(rm, 'run', lambda line: codes[0])

    def go(*words):
        monkeypatch.setattr(sys, 'argv', ['robot_mode.py', *words])
        return rm.main()
    assert rm.pick_mode('pen_return', None) == (1, '')
    go('pen_fetch', '--mode', '2')
    assert rm.pick_mode('pen_return', None) == (2, '') and rm.pick_mode('eraser_return', None)[0] == 1
    assert '모드 2로 가져왔습니다' in rm.pick_mode('pen_return', 1)[1]
    codes[0] = 1  # 실패한 정리는 기억을 지우지 않는다.
    assert go('pen_return') == 1 and rm.pick_mode('pen_return', None)[0] == 2
    codes[0] = 0
    go('pen_return')
    assert rm.pick_mode('pen_return', None) == (1, '')


def test_mode2_does_only_the_asked_way_and_comes_home():
    mode2 = pytest.importorskip('mode2')
    did = []
    session = SimpleNamespace(title=lambda *_: did.append('물음'), survey=lambda _: did.append('스캔'), go_home=lambda: did.append('HOME'),
                              carry=lambda name, back: did.append((name, back)) or True, log=SimpleNamespace(event=lambda *_, **__: None))
    assert mode2.carry_one(session, 'pen', True)
    assert did == ['물음', '스캔', ('pen', 1), 'HOME']


def test_mode2_remembers_where_the_thing_was_picked(tmp_path):
    mode2 = pytest.importorskip('mode2')

    def record(name, *events):
        (tmp_path/f'{name}_session').mkdir()
        (tmp_path/f'{name}_session/events.jsonl').write_text('\n'.join(json.dumps(e) for e in events))
    assert mode2.last_home(tmp_path, 'pen') is None
    record('1', dict(kind='plan', thing='pen', pick=np.eye(4).tolist()), dict(kind='moved', thing='pen', back=0))
    record('2', dict(kind='plan', thing='eraser', pick=np.zeros((4, 4)).tolist()), dict(kind='moved', thing='eraser', back=0))
    assert np.allclose(mode2.last_home(tmp_path, 'pen'), np.eye(4))
    record('3', dict(kind='plan', thing='pen', pick=np.zeros((4, 4)).tolist()), dict(kind='moved', thing='pen', back=1))
    assert mode2.last_home(tmp_path, 'pen') is None


@pytest.mark.parametrize('spot, ref, taken, given', [('desk_pen', 'pen_return_ref', 'pen_desk_grasp', 'pen_place'),
                                                     ('desk_eraser', 'eraser_ref', 'eraser_grasp', 'eraser_place')])
def test_both_modes_put_things_at_the_same_place(spot, ref, taken, given):
    """모드 2의 놓는 자리가 모드 1이 놓은 물건의 가운데, 방향과 같다. 기준을 잰 자세에서 놓는 자세까지 옮겨진 만큼 물건도 옮긴다."""
    import yaml
    from eraser_vision import CONFIG, matrix
    place = yaml.safe_load((ROOT/'src/assistant_grasp/config/scene.yaml').read_text())['places'][spot]
    seen, poses = (yaml.safe_load((CONFIG/name).read_text()) for name in (ref+'.yaml', 'taught_poses.yaml'))
    old, new = (matrix(np.array(poses[name]['tcp_base_mm_deg'], float)) for name in (taken, given))
    turn = np.arctan2(old[0, 0]*new[1, 0]-old[1, 0]*new[0, 0], old[:2, 0]@new[:2, 0])
    c, s = np.cos(turn), np.sin(turn)
    middle = new[:2, 3]+np.array([[c, -s], [s, c]])@(np.array(seen['xy'])-old[:2, 3])
    assert place['floor'] == 'desk' and np.allclose(place['at'][:2], middle, atol=1)
    assert abs((place['turn'][0]-seen['yaw']-np.degrees(turn)+90) % 180-90) < 1
