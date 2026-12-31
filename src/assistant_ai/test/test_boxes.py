"""네모 칸을 찾고 칸 안의 글씨만 떼어 내는 계산을 OCR 없이 확인한다. 사진은 네모와 획을 그려 만든 것이다."""
from pathlib import Path

import cv2
import numpy as np
import pytest
import yaml

from assistant_ai.boxes import Box, empty_boxes, find_boxes, sort_boxes, take_writing
from assistant_ai.marking import measure_dark

DIGIT, START = 21, 62  # 문제 번호 글자의 높이와 오른쪽 끝(픽셀)
SPOTS = [(150, 100, 178, 124), (260, 100, 288, 124), (150, 160, 190, 184)]  # 칸의 테두리가 지나는 곳. 두 칸은 같은 줄이다


@pytest.fixture
def config():
    """실제 설정 파일을 읽는다."""
    return yaml.safe_load((Path(__file__).parents[1] / 'vision/problems.yaml').read_text())


def draw(strokes=(), boxes=SPOTS):
    """흐린 네모 칸과 인쇄된 글씨가 있는 사진에 연필 획을 그린다. 네 배로 그려 줄이면 실제 사진처럼 부드럽다."""
    big = np.full((260 * 4, 420 * 4, 3), 200, np.uint8)
    cv2.putText(big, '01', (30 * 4, 50 * 4), cv2.FONT_HERSHEY_SIMPLEX, 3.6, (90, 90, 90), 12, cv2.LINE_AA)
    cv2.putText(big, 'x-2=3x+4', (90 * 4, 50 * 4), cv2.FONT_HERSHEY_SIMPLEX, 2.6, (110, 110, 110), 7, cv2.LINE_AA)
    for x0, y0, x1, y1 in boxes:
        cv2.rectangle(big, (x0 * 4 + 2, y0 * 4 + 2), (x1 * 4 + 2, y1 * 4 + 2), (150, 150, 150), 5)
    for points in strokes:
        cv2.polylines(big, [np.round(np.array(points) * 4).astype(np.int32)], False, (50, 50, 50), 11, cv2.LINE_AA)
    return cv2.resize(big, (420, 260), interpolation=cv2.INTER_AREA)


def near(box, spot):
    """찾은 칸이 그린 칸과 두 픽셀 안에서 같은지 본다."""
    return all(abs(one - other) <= 2 for one, other in zip(box[:4], spot))


def test_find_boxes(config):
    """칸 세 개를 읽는 순서대로 찾고, 칸이 없는 사진과 빈 종이에서는 찾지 않는지 확인한다."""
    found = find_boxes(draw(), DIGIT, START, config)
    assert len(found) == 3 and all(near(box, spot) for box, spot in zip(found, SPOTS))
    assert find_boxes(draw(boxes=()), DIGIT, START, config) == []
    assert find_boxes(np.full((260, 420, 3), 200, np.uint8), DIGIT, START, config) == []


def test_find_boxes_with_writing(config):
    """칸에 글씨를 쓰거나 획이 테두리를 넘어가도 같은 칸을 찾는지 확인한다."""
    one, long = [(164, 104), (164, 120)], [(270, 95), (264, 118), (276, 130), (280, 114), (266, 116)]
    found = find_boxes(draw([one, long]), DIGIT, START, config)
    assert len(found) == 3 and all(near(box, spot) for box, spot in zip(found, SPOTS))


def test_sort_boxes():
    """줄이 조금 기울어도 같은 줄은 왼쪽부터 놓는지 확인한다."""
    boxes = [Box(150, 160, 190, 184, 0), Box(260, 98, 288, 122, 0), Box(150, 104, 178, 128, 0)]
    assert [box[:2] for box in sort_boxes(boxes, DIGIT)] == [(150, 104), (260, 98), (150, 160)]


def test_empty_boxes():
    """칸 안에 쓴 글씨는 지워지고 테두리와 칸 밖의 글씨는 남는지 확인한다."""
    image = draw([[(164, 104), (164, 120)]])
    clean = empty_boxes(image, [Box(*spot, 0) for spot in SPOTS], DIGIT)
    assert image[112, 164].max() < 120 < 180 < clean[112, 164].min()
    assert clean[112, 150].max() < 110 and (clean[:80] == image[:80]).all()


def test_take_writing():
    """빈 칸은 None이고, 테두리를 넘은 획은 이어진 채로, 칸 밖의 다른 글씨는 빼고 떼어 내는지 확인한다."""
    box = Box(*SPOTS[0], 0)
    assert take_writing(measure_dark(draw()), box, DIGIT).picture is None
    alone = take_writing(measure_dark(draw([[(164, 104), (164, 134)]])), box, DIGIT).picture
    beside = take_writing(measure_dark(draw([[(164, 104), (164, 134)], [(196, 104), (196, 130)]])), box, DIGIT).picture
    down = np.flatnonzero((alone.max(axis=2) < 150).any(axis=1))
    assert (np.diff(down) == 1).all() and len(down) > 1.2 * DIGIT * 4  # 아래로 넘친 획이 끊기지 않았다
    assert abs(alone.shape[1] - beside.shape[1]) <= 4


@pytest.mark.parametrize('strokes,minus', [
    ([[(154, 112), (161, 112)], [(167, 104), (173, 104), (168, 112), (173, 116), (166, 121)]], True),  # -3
    ([[(143, 112), (154, 112)], [(160, 104), (166, 104), (161, 112), (166, 116), (159, 121)]], True),  # 왼쪽 테두리에 걸친 -3
    ([[(160, 104), (166, 104), (161, 112), (166, 116), (159, 121)]], False),  # 3
    ([[(157, 104), (170, 104), (162, 121)]], False)])  # 7의 윗획은 부호가 아니다
def test_dash(config, strokes, minus):
    """맨 앞 가로획의 길이로 음의 부호가 있는지 갈리는지 확인한다."""
    dash = take_writing(measure_dark(draw(strokes)), Box(*SPOTS[0], 0), DIGIT).dash
    low, high = config['blank_dash']
    assert dash >= high if minus else dash <= low


def test_front():
    """칸 왼쪽에 겹쳐 쓴 획이 있으면 front가 커지는지 확인한다. 부호를 등호 위에 쓴 것인지 의심할 때 쓴다."""
    three = [(160, 104), (166, 104), (161, 112), (166, 116), (159, 121)]
    box = Box(*SPOTS[0], 0)
    assert take_writing(measure_dark(draw([three])), box, DIGIT).front < 0.4 < 0.8 < take_writing(measure_dark(draw([three, [(136, 112), (146, 112)]])), box, DIGIT).front
