"""( )보다 크게 그린 ○, ×를 모양으로 읽는 계산을 확인한다. 사진은 획을 그려 만든 것이다."""
from pathlib import Path

import cv2
import numpy as np
import pytest
import yaml

from assistant_ai.circle import find_sign, read_shape, read_sign
from assistant_ai.grade import check_sign
from assistant_ai.vote import UNREAD, Reading, Shot

DIGIT, MIDDLE = 21, (300, 80)  # 번호의 높이와 괄호의 가운데(픽셀)


@pytest.fixture
def config():
    """실제 설정 파일을 읽는다."""
    return yaml.safe_load((Path(__file__).parents[1] / 'vision/problems.yaml').read_text())


def ring(size, start=-90, turn=350):
    """높이가 size인 ○의 획이다. turn이 360보다 작으면 그만큼 덜 닫힌다."""
    angles = np.radians(np.linspace(start, start + turn, 40))
    return [np.stack([MIDDLE[0] + 0.45 * size * np.cos(angles), MIDDLE[1] + 0.5 * size * np.sin(angles)], axis=1)]


def cross(size, lean=0.0):
    """높이가 size인 ×의 획이다. lean은 두 획이 가운데가 아닌 곳에서 만나는 정도다."""
    x, y, half = *MIDDLE, size / 2
    return [np.array([[x - half, y - half], [x + half, y + half * (1 - lean)]]), np.array([[x + half * (1 - lean), y - half], [x - half, y + half]])]


def draw(strokes=(), desk=False):
    """번호, 식, 빈 괄호가 인쇄된 사진에 연필 획을 그려 Shot으로 만든다. desk면 책 오른쪽 바깥의 책상도 보인다."""
    big = np.full((160 * 4, 420 * 4, 3), 200, np.uint8)
    for text, x in (('04', 30), ('3x+5=2', 80), ('(', 264), (')', 328)):
        cv2.putText(big, text, (x * 4, 89 * 4), cv2.FONT_HERSHEY_SIMPLEX, 2.6, (100, 100, 100), 9, cv2.LINE_AA)
    for points in strokes:
        cv2.polylines(big, [np.round(np.asarray(points) * 4).astype(np.int32)], False, (60, 60, 60), 10, cv2.LINE_AA)
    if desk:
        cv2.rectangle(big, (376 * 4, 0), (420 * 4, 640), (70, 90, 110), -1)
    photo = cv2.resize(big, (420, 160), interpolation=cv2.INTER_AREA)
    box = (20, 58, 365, 104)
    return Shot(photo[box[1]:box[3], box[0]:box[2]], DIGIT, 36, 1.0, 'a', photo=photo, box=box, mark=(30, 68, 66, 89))


@pytest.mark.parametrize('size', [30, 40, 54, 72])
@pytest.mark.parametrize('strokes,sign', [(ring, 'O'), (cross, 'X')])
def test_big_sign(config, strokes, sign, size):
    """괄호보다 크게 그려 괄호와 겹쳐도 ○와 ×를 바르게 읽는지 확인한다."""
    assert find_sign(draw(strokes(size)), config) == sign


def test_rough_sign(config):
    """덜 닫힌 ○와 한쪽 팔이 짧은 ×도 읽고, 빗금 하나는 어느 쪽으로도 읽지 않는지 확인한다."""
    assert [find_sign(draw(ring(44, start, 320)), config) for start in (-90, 0, 130)] == ['O'] * 3
    assert find_sign(draw(ring(44, 40, 200)), config) is None  # 반쯤만 돈 획이다
    assert find_sign(draw(cross(44, 0.5)), config) == 'X'
    assert find_sign(draw(cross(44)[:1]), config) is None
    assert find_sign(draw([*ring(44), *cross(60)]), config) != 'X'  # ○를 ×로 고쳐 쓴 것이다


def test_no_sign(config):
    """빈 괄호, 작은 표시, 책 바깥의 책상은 큰 표시로 보지 않는지 확인한다. 작은 표시는 글자를 읽는 모델이 읽는다."""
    assert [find_sign(draw(strokes, desk=True), config) for strokes in ((), ring(20), cross(20))] == ['', '', '']


def test_check_sign(config, monkeypatch):
    """모양으로 읽은 표시로 '안 풂'을 고치고, 모델이 읽은 것과 다르면 답을 정하지 않는지 확인한다."""
    for answer, sign, wanted in (('', 'O', 'O'), (None, 'X', 'X'), ('O', '', 'O'), ('', '', ''), ('O', 'X', None), ('', None, None), ('X', None, 'X')):
        monkeypatch.setattr('assistant_ai.grade.read_sign', lambda shots, config: sign)
        read = check_sign(Reading('3x+5=2', answer, UNREAD if answer is None else ''), [], config)
        assert (read.answer, read.reason) == (wanted, UNREAD if wanted is None else '')


def test_read_shape():
    """획 하나의 모양을 본다. 갇힌 종이가 없는 ㄷ자나 네모난 얼룩은 어느 쪽도 아니다."""
    stroke = np.zeros((40, 40), bool)
    stroke[[2, 3, 36, 37]] = stroke[:, 2:4] = True
    assert read_shape(stroke) is None and read_shape(np.ones((40, 40), bool)) is None


@pytest.mark.parametrize('signs,wanted', [
    (['O'] * 4 + [''], 'O'), (['X'] * 3 + [None], 'X'), (['', '', '', None], ''),  # 한 장에서만 보인 것은 붙은 글자다
    (['O', 'O', 'O', 'X'], None), (['O', 'O'], None), ([None] * 3, None), ([], '')])
def test_read_sign(config, monkeypatch, signs, wanted):
    """여러 사진에서 본 모양을 하나로 정한다. 서로 다르거나 본 사진이 적으면 정하지 않는다."""
    monkeypatch.setattr('assistant_ai.circle.find_sign', lambda shot, config: signs[shot.digit])
    shots = [Shot(None, index, 0, 0, '', photo=0, mark=(0, 0, 0, 0)) for index in range(len(signs))]
    assert read_sign(shots, config) == wanted
