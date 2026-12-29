"""판의 글씨 찾기와 문지를 줄 정하기를 그린 사진으로 시험한다. 실제 로봇과 카메라는 쓰지 않는다."""
import cv2
import numpy as np
import pytest

from assistant_grasp.ink import find_ink, rows

BOARD = {'center': [543, 102, 16], 'size': [352, 306, 10]}
LENS = np.array([[924., 0, 640], [0, 924., 360], [0, 0, 1]])


def photo(marks, shine=None, shift=0):
    """판 위에 획을 그리고, 위에서 비스듬히 본 사진 한 장을 만든다. shine은 반사된 네모 (x, y, 너비, 높이)다."""
    flat = np.full((306, 352, 3), 205, np.uint8)
    for a, b in marks:
        cv2.line(flat, a, b, (30, 30, 30), 4)
    if shine:
        x, y, w, h = shine
        flat[y:y + h, x:x + w] = 255
    camera = np.eye(4)
    c, s = np.cos(.25), np.sin(.25)
    camera[:3, :3] = np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]]) @ np.diag([1., -1, -1])
    camera[:3, 3] = [700 + shift, 102, 640]
    onto = np.array([[1, 0, 367], [0, 1, -51], [0, 0, 21], [0, 0, 1.]])
    view = LENS @ (np.linalg.inv(camera) @ onto)[:3]
    return cv2.warpPerspective(flat, view, (1280, 720), borderValue=(120, 140, 160)), None, LENS, None, camera


def test_finds_marks_and_covers_them():
    """그린 획만 찾고, 문지르는 줄이 획을 모두 덮으며 판 밖으로 나가지 않는다."""
    ink, seen = find_ink([photo([((80, 80), (250, 90)), ((250, 90), (240, 200))])], BOARD)
    assert ink[80:92, 85:245].any(0).all() and not ink[230:, :].any() and seen.mean() > .95
    lines = rows(ink, BOARD, (121, 50))
    covered = np.zeros(ink.shape, bool)
    for x, start, end in lines:
        assert 367 + 60 <= x <= 719 - 60 and -51 + 25 <= start < end <= 255 - 25
        covered[int(start + 51 - 25):int(end + 51 + 25), int(x - 367 - 60):int(x - 367 + 60)] = True
    assert covered[ink].all()


def test_clean_board_needs_no_rows():
    """깨끗한 판에서는 지울 줄이 없다."""
    ink, _ = find_ink([photo([])], BOARD)
    assert not ink.any() and rows(ink, BOARD, (121, 50)) == []


@pytest.mark.parametrize('second, found', [(None, False), ((20, 200, 60, 60), True)])
def test_shine_hides_marks(second, found):
    """반사에 가린 곳은 못 본 곳으로 남고, 다른 자세에서 보이면 글씨를 찾는다."""
    mark = [((100, 100), (180, 100))]
    ink, seen = find_ink([photo(mark, (90, 80, 110, 40)), *([photo(mark, second, 30)] if second else [])], BOARD)
    assert ink[95:105, 110:170].any() == found and seen[100, 140] == found
