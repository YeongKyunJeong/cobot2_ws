"""실기 순서 전체를 가짜 로봇으로 끝까지 돌려 본다. 실제 로봇, 카메라, ROS 통신은 쓰지 않는다."""
import json
from types import SimpleNamespace

import numpy as np
import pytest

from assistant_grasp.choose import place_family
from assistant_grasp.logbook import Logbook
from assistant_grasp.mission import HOME
from assistant_grasp.record import load_config
from assistant_grasp.route import slide
from assistant_grasp.session import SPOTS, Session

pytest.importorskip('dsr_msgs2')


class FakeArm:
    """요청받은 자세로 바로 가는 팔. 이어지지 않는 이동과, 힘 제어를 켠 채 하는 관절 이동을 거절한다."""

    def __init__(self, depth=5.0):
        """depth는 힘 제어를 켰을 때 판에 닿기까지 내려가는 거리다."""
        self.q, self.soft, self.depth, self.speeds, self.calls = np.degrees(HOME), False, depth, [], []

    def joints(self):
        """지금 관절 각도(도)."""
        return self.q.copy()

    def move(self, start, goal, speed=None):
        """관절 이동."""
        assert np.abs(self.q - start).max() < .5 and not self.soft
        self.q = np.array(goal, float)
        self.speeds.append(speed)

    def call(self, name, _, **values):
        """직선 이동과 힘 제어 요청을 흉내 낸다."""
        self.calls.append(name)
        if name == 'motion/move_line':
            self.q = np.degrees(slide(np.radians(self.q), values['pos'][:3])[-1])
        elif name == 'force/task_compliance_ctrl':
            self.soft = True
        elif name == 'force/set_desired_force':
            assert self.soft and values['fd'][2] == -20
            self.q = np.degrees(slide(np.radians(self.q), (0, 0, -self.depth))[-1])
        elif name == 'force/release_compliance_ctrl':
            self.soft = False
        return SimpleNamespace(success=True, tool_force=[1., 5., 20., 0., 0., 0.])


class FakeGripper:
    """폭을 기억하고, 물건보다 좁게 닫으면 잡았다고 답한다."""

    def __init__(self, misses=0):
        """misses번은 놓친다."""
        self.width, self.gripped, self.misses, self.forces = 90, False, misses, []

    def grip(self, config, width):
        """폭을 바꾼다. 좁힐 때는 물건(목표 + 6)에 걸린다."""
        closing = width < self.width and width not in (50, 60) and (width, config['force']) != (0, 10)      # 빈손으로 닫을 때는 걸리지 않는다.
        self.gripped = closing and self.misses == 0
        self.misses = max(self.misses - closing, 0)
        self.width = width + 6 if self.gripped else width
        self.forces.append(config['force'])
        return self.read(config)

    def read(self, _):
        """상태를 답한다."""
        return {'width_mm': self.width, 'gripped': self.gripped, 'busy': False}


class Tryout(Session):
    """사진 대신 설정에서 몇 mm 벗어난 자세를 쓰는 시험."""

    ink_left = 1

    def shoot(self, *_, **__):
        """찍지 않는다."""
        return []

    def survey(self, title):
        """아무것도 못 본 것으로 한다."""
        self.scan = None

    def measure(self, name, back, close=False):
        """설정한 자리에서 조금 벗어난 곳에 있다고 한다."""
        self.closes.append((name, back, close))
        if self.lies is not None:
            pose = self.lies.copy()
            pose[:2, 3] += [2, -1]
            return pose
        pose = self.homes_now.get(name)
        if pose is None or not back:
            pose = place_family(self.scene['places'][SPOTS[name][back]])[0]
        pose = pose.copy()
        pose[:2, 3] += [2, -1]
        return pose

    @property
    def homes_now(self):
        """옮겨 놓은 물건들의 자세."""
        return {name: pose for name, (pose, _) in self.placed_at.items()}

    placed_at = {}
    closes = []

    def look_board(self, title, **more):
        """처음과 첫 확인에는 글씨가 있고 그 뒤에는 깨끗하다."""
        ink = np.zeros((306, 352), bool)
        if self.ink_left >= 0:
            ink[80:200, 90:260] = True
        self.ink_left -= 1
        if 'after' in more:                                         # 확인한 뒤 돌아갈 길이 실제로 있는지도 본다.
            assert len(more['after'](more['start'])) and more['held'].shape[1] == 3
        return ink, np.ones(ink.shape, bool)


def make(tmp_path, monkeypatch, answers=(), only=(), **gripper):
    """가짜 로봇과 그리퍼로 Session을 만든다. answers에 없는 물음에는 Enter로 답한다."""
    monkeypatch.setattr('assistant_grasp.session.ORDER', ('eraser', 'pen'))
    monkeypatch.setattr('assistant_grasp.wipe.time.sleep', lambda _: None)
    monkeypatch.setattr(Tryout, 'closes', [])
    hand, arm, given, asked = FakeGripper(**gripper), FakeArm(), list(answers), []

    def ask(text, *_):
        """물음을 모으고 준비한 답을 준다."""
        asked.append(text)
        assert len(asked) < 20, '같은 것을 계속 되묻습니다'
        return given.pop(0) if given else ''
    log = Logbook(tmp_path)
    session = Tryout(arm, SimpleNamespace(), None, load_config(), log, 80, ask=ask, only=only, grip=hand.grip, read=hand.read)
    return session, arm, hand, asked, log


def test_whole_day(tmp_path, monkeypatch):
    """준비, 판 지우기 두 번, 정리를 마치고 HOME에서 끝난다. 물건마다 한 번씩만 묻고 모든 단계가 기록된다."""
    session, arm, hand, asked, log = make(tmp_path, monkeypatch, only=('pen', 'eraser', 'wipe'))
    session.run()
    log.close()
    assert np.abs(arm.q - np.degrees(HOME)).max() < .5 and not arm.soft and not hand.gripped
    assert len([text for text in asked if '▶' in text]) == 5 and len(asked) == 9
    assert max(arm.speeds) == pytest.approx(32) and min(arm.speeds) == pytest.approx(9.6)
    assert arm.calls.count('force/task_compliance_ctrl') == arm.calls.count('force/release_compliance_ctrl') == 4
    assert 35 in hand.forces
    events = [json.loads(line) for line in (tmp_path / 'events.jsonl').read_text().splitlines()]
    kinds = [one['kind'] for one in events]
    assert events[-1]['ready'] == ['eraser', 'pen'] and events[-1]['tidied'] == ['eraser', 'pen']
    assert {'cycle', 'plan', 'step', 'gripper', 'hold', 'press', 'moved'} <= set(kinds)


def test_missed_grip_goes_back_and_tries_again(tmp_path, monkeypatch):
    """한 번 놓치면 온 길로 떠난 자세까지 돌아온 뒤 다시 해서 성공한다."""
    session, arm, hand, asked, log = make(tmp_path, monkeypatch, misses=1)
    assert session.carry('eraser', 0)
    session.go_home()
    log.close()
    assert any('되돌아갑니다' in text for text in asked) and np.abs(arm.q - np.degrees(HOME)).max() < .5


def test_missing_board_stops_and_releases(tmp_path, monkeypatch):
    """판이 없어 지우개가 계속 내려가면 멈추고 힘 제어를 푼다."""
    session, arm, _, _, log = make(tmp_path, monkeypatch)
    arm.depth = 30
    with pytest.raises(RuntimeError, match='내려갔습니다'):
        session.wipe()
    log.close()
    assert not arm.soft


def test_skip(tmp_path, monkeypatch):
    """s를 누르면 움직이지 않고 넘어간다."""
    session, arm, _, _, log = make(tmp_path, monkeypatch, ['s', 's'])
    assert not session.carry('eraser', 0) and not arm.speeds
    log.close()


def test_board_eraser_trip(tmp_path, monkeypatch):
    """보드마카 지우개를 수직으로 집어, 놓지 않고 판 위에 다녀와 처음 자리에 놓는다. 그 자리는 한 번만 찍는다."""
    session, arm, hand, asked, log = make(tmp_path, monkeypatch, only=('board_eraser',))
    measured, plain = [], session.measure
    session.measure = lambda name, back, close: measured.append((back, close, np.abs(arm.q - np.degrees(HOME)).max() < .5)) or plain(name, back)
    session.run()
    log.close()
    events = [json.loads(line) for line in (tmp_path / 'events.jsonl').read_text().splitlines()]
    assert measured == [(0, True, True)] and not hand.gripped
    assert np.abs(arm.q - np.degrees(HOME)).max() < .5
    plans = [one for one in events if one['kind'] == 'plan']
    assert len(plans) == 1 and np.allclose(plans[0]['place'], plans[0]['pick'])
    names = [one[0] for one in plans[0]['steps']]
    assert names.index('쥐기') < names.index('판 위로') < names.index('놓기') and names.count('놓기') == 1
    assert abs(np.array(plans[0]['grasp'])[2, 2]) > .999 and abs(np.array(plans[0]['grasp'])[0, 3]) < 1
    assert 'force/task_compliance_ctrl' not in arm.calls and [one for one in events if one['kind'] == 'board_eraser'][0]['done']


def test_book_is_pushed_then_shelved(tmp_path, monkeypatch):
    """책 정리는 밀기 여러 번과 꽂기로 나눠 묻고, 밀 때마다 그 자리를 다시 재며, 사이에 HOME에 들르지 않는다."""
    session, arm, hand, asked, log = make(tmp_path, monkeypatch)
    homes, plain = [], arm.move
    monkeypatch.setattr(arm, 'move', lambda start, goal, speed=None: (plain(start, goal, speed), homes.append(np.abs(arm.q - np.degrees(HOME)).max() < .5)))
    assert session.carry('math_book', True)
    starts = [text for text in asked if '▶' in text]
    assert len(starts) >= 4 and all('밀기' in text for text in starts[:-1]) and '제자리로 정리' in starts[-1]
    assert [close for *_, close in session.closes] == [False] + [True] * (len(starts) - 1)
    assert not any(homes) and not hand.gripped
    session.go_home()
    log.close()
    assert np.abs(arm.q - np.degrees(HOME)).max() < .5


def test_no_home_between_things(tmp_path, monkeypatch):
    """준비하는 물건 사이에는 HOME에 들르지 않고, 사람이 책상을 만지기 전과 끝날 때만 들른다."""
    session, arm, _, _, log = make(tmp_path, monkeypatch, only=('pen', 'eraser'))
    visits, plain = [], arm.move
    monkeypatch.setattr(arm, 'move', lambda start, goal, speed=None: (plain(start, goal, speed), visits.append(np.abs(arm.q - np.degrees(HOME)).max() < .5)))
    session.run()
    log.close()
    assert sum(visits) == 2 and visits[-1]


def test_scan_is_enough(tmp_path, monkeypatch):
    """스캔에서 잰 물건은 다시 찍지 않고, 못 재면 그 물건만 찍는다."""
    session, _, _, _, log = make(tmp_path, monkeypatch)
    asked = []
    session.scan = object()
    session.from_scan = lambda name, back: 'scan' if name == 'pen' else (_ for _ in ()).throw(ValueError('안 보임'))
    session.close_up = lambda name, back: asked.append(name) or 'close'
    measure = lambda name, close=False: Session.measure(session, name, 0, close)      # noqa: E731
    assert [measure('pen'), measure('eraser'), measure('pen', True)] == ['scan', 'close', 'close'] and asked == ['eraser', 'pen']
    log.close()


def test_resume_skips_preparing(tmp_path, monkeypatch):
    """resume이면 준비를 건너뛰고 보드마카 지우개와 정리만 하며, 지난번에 집은 자리로 돌려놓는다."""
    session, _, _, _, log = make(tmp_path, monkeypatch, only=('eraser', 'board_eraser'))
    home = place_family(session.scene['places']['eraser_tray'])[0]
    home[:2, 3] += [6, -4]
    session.resume = True
    session.homes['eraser'] = home
    session.run()
    log.close()
    moved = [json.loads(line) for line in (tmp_path / 'events.jsonl').read_text().splitlines()]
    plans = [one for one in moved if one['kind'] == 'plan']
    assert [one['thing'] for one in plans] == ['board_eraser', 'eraser']
    assert np.allclose(np.array(plans[1]['place'])[:2, 3], home[:2, 3], atol=1)


def test_lost_camera_is_restarted_once(tmp_path, monkeypatch):
    """영상이 끊기면 카메라를 다시 켜고 다시 찍는다. 다시 켜지 못하거나 관절 값이 끊겼으면 멈춘다."""
    session, _, _, _, log = make(tmp_path, monkeypatch)
    answers = [TimeoutError('색상 토픽이 오지 않습니다'), 'photo', TimeoutError('관절 토픽이 오지 않습니다')]

    def shoot(*_, **__):
        """준비한 답을 차례로 준다."""
        one = answers.pop(0)
        if isinstance(one, Exception):
            raise one
        return one
    session.recorder.shoot, session.revive = shoot, lambda: True
    assert session.photo('시험') == 'photo'
    with pytest.raises(TimeoutError):
        session.photo('시험')
    log.close()
