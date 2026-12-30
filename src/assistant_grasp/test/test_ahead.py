"""로봇이 움직이는 동안 사진을 미리 계산하는지, 멈출 때 그 계산을 기다리지 않는지 확인한다. 로봇과 카메라 없이 돈다."""
import json
import time
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from assistant_grasp import session as module
from assistant_grasp.record import load_config
from assistant_grasp.scan import combine, look, merge
from assistant_grasp.session import Session

HOME = np.degrees(module.HOME)


class Recorder:
    """부를 때마다 사진 한 장을 저장한다."""

    def shoot(self, title, asked=None):
        """사진, 깊이, 관절 각도를 파일로 남기고 경로를 반환한다."""
        self.folder.mkdir(parents=True, exist_ok=True)
        number = len(list(self.folder.glob('*.json')))
        path = self.folder / f'{number:03d}.json'
        cv2.imwrite(str(path.with_suffix('.png')), np.full((480, 640, 3), number, np.uint8))
        np.savez(path.with_suffix('.npz'), depth_mm=np.full((3, 480, 640), 400 + number, np.uint16))
        path.write_text(json.dumps({'joints_deg': HOME.tolist(), 'camera': {'k': [600, 0, 320, 0, 600, 240, 0, 0, 1]}}))
        return path


def make(tmp_path, monkeypatch, move):
    """자세 네 곳을 도는 Session을 만든다. move는 로봇이 움직이는 척하는 함수다."""
    monkeypatch.setattr(module, 'view_routes', lambda *_, **__: [np.zeros((2, 6))] * 5)
    arm = SimpleNamespace(move=move, joints=lambda: HOME)
    log = SimpleNamespace(folder=tmp_path, event=lambda *_, **__: None)
    config = load_config()
    config['real']['calm'] = 0
    return Session(arm, Recorder(), lambda image: [], config, log)


def test_work_is_done_while_moving(tmp_path, monkeypatch):
    """계산이 이동과 겹쳐 끝나고, 결과는 찍은 순서대로 담긴다."""
    session = make(tmp_path, monkeypatch, lambda *_: time.sleep(.3))

    def slow(shot):
        """사진 번호를 천천히 읽는다."""
        time.sleep(.2)
        return int(shot[0][0, 0, 0])
    start = time.time()
    shots = session.shoot('시험', [], None, ahead=slow)
    assert time.time() - start < 5 * .3 + 4 * .2 - .3
    assert session.looks == [0, 1, 2, 3] and len(shots) == 4


def test_stop_does_not_wait(tmp_path, monkeypatch):
    """이동 중에 멈추면 남은 계산을 기다리지 않고 바로 빠져나온다."""
    moves = []

    def move(*_):
        """세 번째 이동에서 사람이 멈춘다."""
        moves.append(1)
        if len(moves) == 3:
            raise KeyboardInterrupt
    session = make(tmp_path, monkeypatch, move)
    start = time.time()
    with pytest.raises(KeyboardInterrupt):
        session.shoot('시험', [], None, ahead=lambda shot: time.sleep(2))
    assert time.time() - start < 1


def test_same_as_all_at_once(tmp_path, monkeypatch):
    """미리 한 장씩 계산해 합친 높이가 한꺼번에 합친 것과 같다."""
    session = make(tmp_path, monkeypatch, lambda *_: None)
    shots = session.shoot('시험', [], None, ahead=lambda shot: look(shot, session.finder))
    height = combine(session.looks).height
    assert np.isfinite(height).any()
    np.testing.assert_array_equal(height, merge(shots, session.finder).height)
