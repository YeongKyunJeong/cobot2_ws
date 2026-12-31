"""판 보기, 지우기, 쓰기를 이은 프로그램을 가짜 로봇과 가짜 카메라로 처음부터 끝까지 돌린다."""
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT/'scripts'), str(ROOT/'src/assistant_grasp'), str(ROOT/'src/assistant_hmi'), str(ROOT/'src/assistant_robot/test')]
pytest.importorskip('dsr_msgs2')
import action_bridge  # noqa: E402
import board_cycle as bc  # noqa: E402
import board_erase  # noqa: E402
import board_look as bl  # noqa: E402
import board_ready as br  # noqa: E402
import desk_vision as dv  # noqa: E402
import eraser_vision as ev  # noqa: E402
import test_board_look as pictures  # noqa: E402
import test_eraser_route as base  # noqa: E402
import test_route_run as fake  # noqa: E402

HOME, VIEW = fake.HOME, np.array(br.VIEW_DEG)
LINES = ['2x=8', 'x=4']
OLD = [('3x4=12', 100, 40)]


class World(fake.World):
    """판에 글씨가 있는 책상. 보드 지우개로 닦으면 wipes번째에 글씨가 사라진다."""

    def __init__(self, ink=(), wipes=1, start=HOME, thing=False, at=None):
        super().__init__('board', at=at)
        self.q, self.ink, self.wipes, self.thing = np.array(start, float), list(ink), wipes, thing
        self.events, self.wiped, self.tool = [], 0, None
        self.missing = False                  # 보드 지우개가 안 보이는지
        self.home_seen = 0

    def go(self, path):
        super().go(path)
        self.home_seen += abs(self.q-HOME).max() < .5
        if self.tool == 'eraser' and self.pose()[2] < 54 and self.pose()[0] > 380:
            self.events += ['wipe'] if self.events[-1] != 'wipe' else []

    def grab(self, held):
        """집은 자리로 마카인지 보드 지우개인지 정한다."""
        spot = np.array(fake.CFG['pick'][:2])
        near_pen = np.linalg.norm(self.pose()[:2]-spot) < 5
        if held:
            self.tool = 'pen' if near_pen else 'eraser'
            self.task = 'write' if near_pen else 'board'
            self.shape = fake.rr.held_shape(self.task, base.POSES)
        elif self.tool:
            self.events.append(self.tool+' 놓음')
            if self.tool == 'eraser' and 'wipe' in self.events:
                self.wiped += 1
                self.item['center'][:2] = base.POSES['board_eraser_grasp']['tcp_base_mm_deg'][:2]
                if self.wiped >= self.wipes:
                    self.ink = []
            self.tool = None
        super().grab(held)
        if held:
            self.events.append(self.tool+' 쥠')

    def shoot(self, arm):
        """판을 보는 자세면 판 사진을, 아니면 물건을 찾는 사진을 준다."""
        if abs(self.q-VIEW).max() > .5:
            result = super().shoot(arm)
            self.mask = self.mask & (not self.missing)
            return result
        self.events.append('판 봄')
        flat = pictures.board(self.ink)
        if self.thing:
            cv2.rectangle(flat, (300, 60), (420, 130), (60, 90, 40), -1)
        size = flat.shape[1], flat.shape[0]
        marks = np.zeros((720, 1280, 3), np.uint8)       # 어느 픽셀이 판의 어디인지 flatten과 같은 식으로 구한다.
        tcp = self.pose()
        corners = [bl.flatten(self.grid(k), tcp, base.LENS, np.zeros(5))[[0, 0, -1, -1], [0, -1, -1, 0]] for k in (0, 1)]
        spots = np.float32(np.stack([c[:, 0] for c in corners], 1))
        put = cv2.getPerspectiveTransform(np.float32([[0, 0], [size[0], 0], size, [0, size[1]]]), spots)
        marks[:] = 160                                   # 실제 판은 닦는 영역보다 넓어서 바깥도 판이다.
        cv2.warpPerspective(flat, put, (1280, 720), marks, borderMode=cv2.BORDER_TRANSPARENT)
        return marks, np.zeros((0, 720, 1280), np.uint16), base.LENS, tcp

    @staticmethod
    def grid(axis):
        """픽셀마다 자기 가로나 세로 위치를 적은 사진."""
        return np.repeat(np.indices((720, 1280))[1-axis][..., None], 3, 2).astype(np.float32)


def play(monkeypatch, tmp_path, world, *words, bridge=None):
    """가짜 장비를 끼우고 board_cycle을 돌린다. (끝난 코드, 알린 것들)을 반환한다."""
    said, put = [], monkeypatch.setattr
    put(bc.common, 'report', lambda kind, **more: said.append((kind, more)))
    if bridge:                             # 로봇 서버가 켤 때처럼 잇는다. 끝나면 원래 함수로 되돌린다.
        put(bc.common, 'ask', bc.common.ask)
        put(bc, 'canceled', bc.canceled)
        action_bridge.connect_board(bridge, bc)
    put(board_erase, 'Tee', lambda screen, path: screen)
    put(bc, 'PHOTOS', tmp_path)
    stage = ['look', '--auto'] if words == ('look',) else ['cycle', '--auto', '--', *LINES]

    def main():
        """fake.play가 부르는 route_run 대신 이 프로그램을 돌린다. sys.argv는 fake.play가 되돌린다."""
        sys.argv = ['board_cycle.py', *stage]
        bc.main()
    put(fake.rr, 'main', main)
    try:
        fake.play(monkeypatch, tmp_path, world)
        return 0, said
    except SystemExit as error:
        return error.code, said


def kinds(said):
    """알린 것의 이름만."""
    return [kind for kind, _ in said]


STARTS = dict(home=HOME, desk_all=fake.BASE, low=base.POSES['pen_place']['joints_deg'], eraser_carry=base.POSES['eraser_carry']['joints_deg'])


@pytest.mark.parametrize('start', STARTS)
def test_clean_board_is_written_at_once(monkeypatch, tmp_path, start):
    """깨끗하면 한 장만 찍고 지우개는 건드리지 않은 채 바로 쓴다. 시작한 곳에서 HOME에 들르지 않는다."""
    world = World(start=STARTS[start])
    code, said = play(monkeypatch, tmp_path, world)
    assert code == 0 and world.events == ['판 봄', 'pen 쥠', 'pen 놓음']
    assert abs(world.q-HOME).max() < .5 and world.home_seen == 1
    assert kinds(said) == ['observing', 'grasping', 'closing', 'held', 'writing', 'answering', 'placing', 'released', 'leaving']
    fake.check(world)


@pytest.mark.parametrize('wipes, at, homes', [(1, None, 1), (2, None, 1), (1, (240, 150), 1), (1, (300, 60), 2)])
def test_written_board_is_wiped_first(monkeypatch, tmp_path, wipes, at, homes):
    """글씨가 있으면 지우고 다시 본 뒤 쓴다. 남으면 한 번 더 지운다.

    끝날 때만 HOME에 간다. (300, 60)은 바로 가는 길이 연필꽂이와 가까워 HOME으로 돌아 들어간다.
    """
    world = World(OLD, wipes, at=at)
    world.off = np.array([.5, -.5, .4, 0, 0, 0])      # 실제 팔은 계산 모형과 0.8 mm쯤 다르다.
    code, said = play(monkeypatch, tmp_path, world)
    once = ['eraser 쥠', 'wipe', 'eraser 놓음', '판 봄']
    assert code == 0 and world.events == ['판 봄', *once*wipes, 'pen 쥠', 'pen 놓음']
    assert world.home_seen == homes and abs(world.q-HOME).max() < .5
    assert [more.get('origin', False) for kind, more in said if kind == 'released'] == [True]*wipes+[False]
    fake.check(world)


@pytest.mark.parametrize('case', ['thing', 'stubborn', 'missing'])
def test_does_not_write_when_it_must_not(monkeypatch, tmp_path, capfd, case):
    """물건이 있거나, 안 지워지거나, 지우개가 없으면 마카를 집지 않고 HOME으로 간다."""
    world = World(OLD, 9, thing=case == 'thing')
    world.missing = case == 'missing'
    code, _ = play(monkeypatch, tmp_path, world)
    out = capfd.readouterr().out
    assert code == 1 and 'pen 쥠' not in world.events and abs(world.q-HOME).max() < .5 and world.width == 96
    assert world.events.count('eraser 쥠') == dict(thing=0, stubborn=2, missing=0)[case]
    assert dict(thing='물건이 있음', stubborn='글씨가 남음', missing='찾지 못함')[case] in out
    fake.check(world)


def test_look_only(monkeypatch, tmp_path, capfd):
    """look은 보기만 하고 HOME으로 간다."""
    world = World(OLD)
    code, _ = play(monkeypatch, tmp_path, world, 'look')
    assert code == 0 and world.events == ['판 봄'] and '글씨 있음' in capfd.readouterr().out
    assert abs(world.q-HOME).max() < .5


def test_cancel_with_the_eraser_puts_it_back(monkeypatch, tmp_path):
    """지우개를 쥔 뒤 취소하면 지우지도 쓰지도 않고 돌려놓은 다음 HOME에서 끝난다."""
    world = World(OLD)
    monkeypatch.setattr(bc, 'canceled', lambda: 'eraser 쥠' in world.events)
    code, _ = play(monkeypatch, tmp_path, world)
    assert code == 1 and world.events == ['판 봄', 'eraser 쥠', 'eraser 놓음'] and abs(world.q-HOME).max() < .5


def test_closed_hand_never_moves(monkeypatch, tmp_path):
    """집게가 닫혀 있으면 움직이지 않는다."""
    world = World()
    world.width = 40.
    code, said = play(monkeypatch, tmp_path, world)
    assert code == 1 and not world.way and not said


def test_original_writing_is_put_back(monkeypatch, tmp_path):
    """끝나면 원래 쓰기 프로그램의 순서로 되돌린다."""
    from assistant_robot import pen_real
    execute = pen_real.execute
    play(monkeypatch, tmp_path, World())
    assert pen_real.execute is execute and dv.KINDS['board']['label'] == '보드 지우개' and ev.ONCE_MM == 40


def serve(monkeypatch, tmp_path, world, when=None):
    """로봇 서버의 실제 연결 코드로 돌려 (결과 코드, 단계들, Trip)을 반환한다. when이 일어나면 취소를 보낸다."""
    from types import SimpleNamespace as N
    from assistant_robot.real_runner import RealRunner, Trip
    bridge, stages = action_bridge.Bridge(0, 't', 's'), []
    trip = Trip(N(task_id='t', step_id='s', operation='WRITE', object_id='board_marker'))
    server, original = N(log=N(info=lambda _: None, warning=lambda _: None)), world.grab

    def send(kind, **values):
        """통로로 보내는 대신 바로 서버의 받는 함수에 넣는다."""
        RealRunner.receive(server, dict(task_id='t', step_id='s', kind=kind, **values), trip, stages.append)

    def grab(held):
        original(held)
        if world.events and world.events[-1] == when:
            bridge.cancel()
    bridge.send, world.grab = send, grab
    code, _ = play(monkeypatch, tmp_path, world, bridge=bridge)
    bridge.end(code, None)
    result = RealRunner.conclude(server, trip, N(problem=lambda: None), when is not None)
    return result[0], stages, trip


def test_server_does_not_take_the_eraser_for_the_marker(monkeypatch, tmp_path):
    """지우개를 놓은 것은 마카를 놓은 것으로 세지 않고, 답까지 쓰고 마카를 놓아야 OK다."""
    code, stages, trip = serve(monkeypatch, tmp_path, World(OLD))
    assert code == 'OK' and trip.placed and trip.wrote and not trip.held
    assert stages == ['OBSERVING', 'WIPING', 'GRASPING', 'MOVING', 'GRASPING', 'MOVING', 'WRITING', 'WRITING_ANSWER', 'PLACING', 'VERIFYING', 'RETREATING']


def test_server_failure_after_wiping_is_not_success(monkeypatch, tmp_path):
    """안 지워져 쓰지 못했으면 실패이고 아무것도 들고 있지 않다."""
    code, _, trip = serve(monkeypatch, tmp_path, World(OLD, 9))
    assert code == 'ACTION_FAILED' and not trip.held and not trip.placed


@pytest.mark.parametrize('when', ['eraser 쥠', 'pen 쥠'])
def test_server_cancel_puts_things_back(monkeypatch, tmp_path, when):
    """지우개나 마카를 쥔 뒤 취소하면 제자리에 놓고 HOME에서 CANCELED로 끝난다."""
    world = World(OLD)
    code, stages, trip = serve(monkeypatch, tmp_path, world, when)
    assert code == 'CANCELED' and not trip.held and world.width == 96 and abs(world.q-HOME).max() < .5
    assert 'WRITING' not in stages and world.events[-1] == when.replace('쥠', '놓음')
