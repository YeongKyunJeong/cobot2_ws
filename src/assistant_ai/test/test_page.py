"""훑기 시작점과 끝점을 가상의 펼친 책(44x30 cm)으로 검사한다. 카메라와 GPU를 사용하지 않는다."""
import cv2
import numpy as np
import pytest
from test_cloud import BOOK, CONFIG, MATRIX, scene

from assistant_ai.page import find_scan

OPEN = BOOK * [.44 / .30, .30 / .22, 1]


@pytest.mark.parametrize('side, x', [('left', .11), ('right', -.11)])
@pytest.mark.parametrize('tilt, turn', [(0, 0), (0, 25), (0, -25), (20, 15)])
def test_scan_points(side, x, tilt, turn):
    """책이 돌거나 기울어도 고른 페이지의 위에서 아래로 가는 두 점이 실제와 1 cm 안에서 맞다.

    카메라에는 책이 거꾸로 보이므로 푸는 사람의 왼쪽 페이지는 화면 오른쪽(x가 양수)에 있다.
    """
    scan, reason = find_scan(*scene(tilt, 0.003, turn, OPEN), MATRIX, side, CONFIG)
    assert reason == ''
    pose = (cv2.Rodrigues(np.array([np.radians(tilt), 0, 0]))[0]
            @ cv2.Rodrigues(np.array([0, 0, np.radians(turn)]))[0])
    for point, y in ((scan.start, .09), (scan.end, -.09)):
        assert point == pytest.approx(pose @ [x, y, 0] + [0, 0, .6], abs=0.01)
    assert scan.normal @ pose[:, 2] == pytest.approx(-1, abs=0.01)


def test_other_seat():
    """카메라에 책이 바로 보이는 자리면 page_up만 바꿔 왼쪽 페이지가 화면 왼쪽이 된다."""
    scan, _ = find_scan(*scene(0, 0, 0, OPEN), MATRIX, 'left', {**CONFIG, 'page_up': [0, -1]})
    assert scan.start == pytest.approx([-.11, -.09, .6], abs=0.01)


def test_moved_book():
    """책이 옆으로 옮겨지면 훑을 점도 그만큼 따라간다."""
    scan, _ = find_scan(*scene(0, 0, 0, OPEN + [.08, .02, 0]), MATRIX, 'left', CONFIG)
    assert scan.start == pytest.approx([.19, .11, .6], abs=0.01)


def test_unusable_book():
    """닫힌 책, 화면 밖으로 잘린 책, 옆으로 돌아간 책은 점을 만들지 않고 이유를 알린다."""
    def reason(turn, shape, **change):
        """가상의 책에서 구하지 못한 이유를 반환한다."""
        scan, why = find_scan(*scene(0, 0, turn, shape), MATRIX, 'left', {**CONFIG, **change})
        assert scan is None
        return why
    assert reason(0, BOOK) == 'not open'
    assert reason(0, OPEN + [.3, 0, 0]) == 'cut'
    assert reason(35, OPEN) == 'cut'
    assert reason(0, OPEN, page_up=[1, 0]) == 'turned'
