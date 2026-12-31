"""로봇이 찍는 동안 저장되는 사진을 하나씩 빠짐없이, 한 번만 넣는지 확인한다. 문제를 찾는 일은 가짜로 바꾼다."""
import threading
import time

import cv2
import numpy as np
import pytest

from assistant_ai.page_finder import PageFinder, load_photo


class FakeGrader:
    """받은 사진의 이름을 적는 객체. gate가 닫혀 있으면 오래 걸리는 것처럼 기다린다. fail이면 도중에 예외를 낸다."""

    def __init__(self):
        """바로 끝나는 상태로 시작한다."""
        self.names, self.gate, self.adding, self.fail = [], threading.Event(), threading.Event(), False
        self.gate.set()
        self.ahead = 0

    def add(self, image, name):
        """사진 한 장을 받는다."""
        self.adding.set()
        self.gate.wait(10)
        if self.fail:
            raise InterruptedError
        self.names.append(name)

    def read_ahead(self):
        """지나간 문제를 미리 읽으라는 부탁을 받은 횟수를 센다."""
        self.ahead += 1


def save(folder, name, part=1.0):
    """사진 한 장을 저장한다. part가 1보다 작으면 앞부분만 저장된 상태로 만든다."""
    data = cv2.imencode('.png', np.random.default_rng(0).integers(0, 255, (72, 128, 3), np.uint8))[1].tobytes()
    (folder / f'{name}.png').write_bytes(data[:int(len(data) * part)])


def until(check):
    """조건이 맞을 때까지 기다린다."""
    end = time.monotonic() + 10
    while not check():
        assert time.monotonic() < end
        time.sleep(0.01)


@pytest.fixture
def finder(tmp_path):
    """가짜 채점기를 쓰는 PageFinder를 만들고 끝나면 멈춘다. 폴더는 실제처럼 첫 사진 때 생긴다."""
    one = PageFinder('left/20261230_180541', tmp_path / 'scan', FakeGrader(), threading.Lock())
    yield one
    one.grader.gate.set()
    one.stop()


def test_load_whole_photo_only(tmp_path):
    """끝까지 저장된 사진만 읽는지 확인한다."""
    for part in (0, 0.5, 0.999):
        save(tmp_path, 'a', part)
        assert load_photo(tmp_path / 'a.png') is None
    save(tmp_path, 'a')
    assert load_photo(tmp_path / 'a.png').shape == (72, 128, 3)


def test_finds_while_shooting(finder):
    """폴더가 없을 때 시작해도 되고, 저장되는 대로 넣고, 덜 저장된 사진은 다 저장된 뒤에 한 번만 넣는지 확인한다."""
    finder.start(10)
    time.sleep(0.2)
    finder.folder.mkdir()
    save(finder.folder, '1_01')
    until(lambda: finder.grader.names == ['1_01.png'])
    save(finder.folder, '1_02', 0.5)
    save(finder.folder, '1_03')
    until(lambda: len(finder.grader.names) == 2)
    assert finder.grader.names == ['1_01.png', '1_03.png']
    save(finder.folder, '1_02')
    until(lambda: len(finder.grader.names) == 3)
    finder.stop()
    save(finder.folder, '1_04')
    time.sleep(0.3)
    assert len(finder.grader.names) == 3  # 멈춘 뒤에는 뒤에서 넣지 않는다
    finder.finish(sorted(finder.folder.glob('*.png')))
    assert finder.grader.names == ['1_01.png', '1_03.png', '1_02.png', '1_04.png']


def test_finish_without_start(finder):
    """시작 신호를 놓쳤으면 finish가 모두 차례대로 넣고, 깨진 사진은 건너뛰는지 확인한다."""
    finder.folder.mkdir()
    for name, part in (('1_01', 1), ('1_02', 0.5), ('1_03', 1)):
        save(finder.folder, name, part)
    finder.stop()
    finder.finish(sorted(finder.folder.glob('*.png')))
    assert finder.grader.names == ['1_01.png', '1_03.png']


def test_stop_keeps_current_photo(finder):
    """멈추라고 하면 보고 있던 사진은 마치고 다음 사진은 넣지 않는지 확인한다."""
    finder.folder.mkdir()
    save(finder.folder, '1_01')
    save(finder.folder, '1_02')
    finder.grader.gate.clear()
    finder.start(10)
    assert finder.grader.adding.wait(10)
    threading.Timer(0.2, finder.grader.gate.set).start()
    finder.stop()
    assert finder.grader.names == ['1_01.png'] and not finder.thread.is_alive()


def test_interrupted_photo_is_added_again(finder):
    """취소로 끊긴 사진은 넣지 않은 것으로 남아 다음에 다시 넣는지 확인한다."""
    finder.folder.mkdir()
    save(finder.folder, '1_01')
    photos, finder.grader.fail = list(finder.folder.glob('*.png')), True
    with pytest.raises(InterruptedError):
        finder.finish(photos)
    finder.grader.fail = False
    finder.finish(photos)
    assert finder.grader.names == ['1_01.png']


def test_gives_up_when_scan_stops(finder):
    """새 사진이 오래 없으면 스스로 멈추는지 확인한다."""
    finder.start(0.3)
    finder.thread.join(5)
    assert not finder.thread.is_alive()
