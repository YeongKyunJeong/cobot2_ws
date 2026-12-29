"""물건 찾기를 저장된 실제 사진으로 시험한다. 모델이나 사진이 없으면 건너뛴다."""
import cv2
import numpy as np
import pytest

from assistant_grasp.segment import MODEL, Segmenter, draw

PHOTO = MODEL.parents[1] / 'records' / '1229_111650_empty' / '000.png'
needs_model = pytest.mark.skipif(not MODEL.exists(), reason='모델이 없음')


@needs_model
def test_blank_picture_has_no_objects():
    """빈 화면에서는 아무것도 찾지 않는다."""
    assert Segmenter().find(np.full((720, 1280, 3), 128, np.uint8)) == []


@needs_model
@pytest.mark.skipif(not PHOTO.exists(), reason='사진이 없음')
@pytest.mark.parametrize('size', [(1280, 720), (960, 540), (640, 480)])
def test_finds_board_eraser_in_real_photo(size):
    """HOME에서 찍은 사진에서 보드마카 지우개만, 사진 크기가 달라도 제자리에서 찾는다."""
    image = cv2.resize(cv2.imread(str(PHOTO)), size)
    found, = Segmenter().find(image)
    assert found.name == 'board_eraser' and found.score > .9 and found.mask.shape == image.shape[:2]
    middle = np.argwhere(found.mask).mean(0)[::-1] / size
    assert np.allclose(middle, (481 / 1280, 379 / 720), atol=.02)
    assert (draw(image, [found]) != image).any()
