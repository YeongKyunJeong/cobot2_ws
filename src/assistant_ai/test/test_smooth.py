"""물건 인식 결과의 깜빡임 거르기를 검사한다. 카메라와 GPU를 사용하지 않는다."""
import numpy as np
import pytest

from assistant_ai.smooth import Smoother


def item(name, x):
    """(x, 0)에서 시작하는 한 변 100픽셀 사각형 윤곽의 물건을 만든다."""
    return name, 0.9, np.array([[x, 0], [x + 100, 0], [x + 100, 100], [x, 100]])


@pytest.fixture
def smoother():
    """5장 중 3장 이상에서 찾은 것만 남기는 객체를 반환한다."""
    return Smoother({'history_frames': 5, 'min_seen': 3, 'match_iou': 0.5})


def names(objects):
    """결과에서 이름만 뽑는다."""
    return [name for name, _, _ in objects]


def test_short_miss_is_filled(smoother):
    """두 장까지 놓쳐도 남기고, 계속 안 보이면 지운다."""
    results = [names(smoother.update(frame)) for frame in
               [[item('pen', 0)]] * 3 + [[]] * 3]
    assert results == [[], [], ['pen'], ['pen'], ['pen'], []]


def test_short_false_is_removed(smoother):
    """두 장에만 나타난 물건은 표시하지 않는다."""
    frames = [[item('eraser', 0)]] * 2 + [[]] * 3
    assert all(not smoother.update(frame) for frame in frames)


def test_latest_place_and_kinds(smoother):
    """움직인 물건은 최신 자리로 한 번만, 다른 종류와 다른 자리의 물건은 따로 남긴다."""
    for x in (0, 10, 20):
        kept = smoother.update([item('pen', x), item('eraser', x), item('pen', x + 500)])
    assert names(kept) == ['pen', 'eraser', 'pen']
    assert kept[0][2].min(axis=0)[0] == 20
