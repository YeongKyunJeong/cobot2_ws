"""판 사진을 판정하는 과정의 그림과, 관리자 앱이 그것을 자동으로 보였다가 영상으로 돌아가는 것을 확인한다."""
import os
import time

import cv2
import numpy as np
import pytest

from assistant_hmi import board_watch, operator_board
from assistant_hmi.board_watch import BoardWatch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
TCP = [445.7, 25.2, 305.9, 0., 154.986, 0.]                  # 2026-12-29에 실제로 판을 찍은 자세와 렌즈 값
LENS = np.array([[906.06, 0, 646.31], [0, 905.77, 363.62], [0, 0, 1]])


def shoot(folder, name, writing=False, thing=False, ago=0.):
    """로봇이 남기는 것과 같은 모양의 사진과 자세를 만든다."""
    folder.mkdir(exist_ok=True)
    image = np.full((720, 1280, 3), 160, np.uint8)
    if writing:
        cv2.putText(image, 'x=4', (600, 380), cv2.FONT_HERSHEY_SIMPLEX, 3, (60, 60, 60), 8, cv2.LINE_AA)
    if thing:
        cv2.rectangle(image, (600, 300), (760, 420), (40, 60, 40), -1)
    cv2.imwrite(str(folder / f'{name}.png'), image)
    path = folder / f'{name}.npz'
    np.savez_compressed(path, depths=np.zeros((1, 2, 2)), lens=LENS, tcp=np.array(TCP))
    os.utime(path, (time.time() - ago,) * 2)


@pytest.mark.parametrize('shot, title, tone', [({}, '깨끗함', ''), ({'writing': True}, '글씨 있음', 'warn'),
                                               ({'thing': True}, '판 위에 물건이 있음', 'warn')])
def test_every_step_has_a_picture(tmp_path, shot, title, tone):
    """판정마다 네 단계의 설명과 그림이 있다."""
    shoot(tmp_path, 'a', **shot)
    watch = BoardWatch(tmp_path)
    found = watch.now()
    assert found['id'] == 'a' and found['tone'] == tone and found['steps'][-1][0] == title and len(found['steps']) == 4
    for number in range(4):
        assert cv2.imdecode(np.frombuffer(watch.picture('a', number), np.uint8), 1) is not None
    assert watch.picture('a', 4) is None and watch.picture('b', 0) is None


def test_after_wiping_both_are_shown(tmp_path):
    """지운 뒤의 사진이면 지우기 전과 위아래로 견준다. 오래전 사진과는 견주지 않는다."""
    shoot(tmp_path, 'a', writing=True, ago=60)
    shoot(tmp_path, 'b')
    watch = BoardWatch(tmp_path)
    assert '지우기 전' in watch.now()['steps'][-1][1]
    both, one = (cv2.imdecode(np.frombuffer(watch.picture('b', number), np.uint8), 1) for number in (3, 1))
    assert both.shape[0] == 2 * one.shape[0] + 14
    os.utime(tmp_path / 'a.npz', (time.time() - 3600,) * 2)
    assert '지우기 전' not in BoardWatch(tmp_path).now()['steps'][-1][1]


def test_nothing_to_show(tmp_path):
    """폴더가 없거나, 지난 사진이거나, 아직 쓰는 중이거나, 판이 안 보이는 사진이면 보일 것이 없다."""
    assert BoardWatch(tmp_path / 'none').now() is None
    shoot(tmp_path, 'a', ago=board_watch.FRESH + 1)
    assert BoardWatch(tmp_path).now() is None
    watch = BoardWatch(tmp_path)
    (tmp_path / 'b.npz').write_bytes(b'')
    assert watch.now() is None
    shoot(tmp_path, 'b')
    assert watch.now()['id'] == 'b'                         # 다 쓰면 읽는다.
    np.savez_compressed(tmp_path / 'c.npz', lens=LENS, tcp=np.array([0., 0, 300, 0, 180, 0]))
    cv2.imwrite(str(tmp_path / 'c.png'), np.zeros((720, 1280, 3), np.uint8))
    assert watch.now() is None


def test_the_app_shows_it_once_and_goes_back(tmp_path, monkeypatch):
    """단계를 차례로 보이고 결과를 더 오래 보인 뒤 끝난다. 같은 판정은 다시 보이지 않는다."""
    from PyQt5.QtTest import QTest
    from PyQt5.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    assert operator_board.RESULT_MS == 5000
    monkeypatch.setattr(operator_board, 'STEP_MS', 40)
    monkeypatch.setattr(operator_board, 'RESULT_MS', 200)
    shoot(tmp_path, 'a', writing=True)
    watch, seen = BoardWatch(tmp_path), []

    class Now:
        """요청하면 바로 답하는 통신."""

        def picture(self, path, done):
            """단계의 그림을 건넨다."""
            name, number = path.split('/')[-2:]
            done(watch.picture(name, int(number)), '')
    show = operator_board.BoardShow(Now(), lambda: seen.append((time.monotonic(), show.now() and show.now()[1])))
    show.follow(watch.now())
    QTest.qWait(600)
    show.follow(watch.now())
    app.processEvents()
    assert [title for _, title in seen] == ['1/4 보는 곳 고르기', '2/4 반듯하게 펴기', '3/4 가는 선 찾기', '글씨 있음', None]
    assert seen[4][0] - seen[3][0] > .18
