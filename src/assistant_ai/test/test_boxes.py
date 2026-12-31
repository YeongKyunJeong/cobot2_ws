"""네모 칸을 찾고 칸 안의 글씨만 떼어 내는 계산을 OCR 없이 확인한다. 사진은 네모와 획을 그려 만든 것이다."""
from pathlib import Path

import cv2
import numpy as np
import pytest
import yaml

from assistant_ai.boxes import Box, empty_boxes, find_boxes, sort_boxes, take_writing, wipe_writing
from assistant_ai.marking import measure_dark

DIGIT, START = 21, 62  # 문제 번호 글자의 높이와 오른쪽 끝(픽셀)
SPOTS = [(150, 100, 178, 124), (260, 100, 288, 124), (150, 160, 190, 184)]  # 칸의 테두리가 지나는 곳. 두 칸은 같은 줄이다


def two(x, y, size):
    """(x, y)가 가운데이고 높이가 size인 2의 획이다."""
    return [(x + size * across, y + size * down) for across, down in ((-0.3, -0.35), (0, -0.5), (0.27, -0.3), (0.2, 0), (-0.3, 0.5), (0.35, 0.47))]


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


@pytest.mark.parametrize('size', [24, 29, 33])
def test_find_covered_boxes(config, size):
    """숫자를 칸(높이 24)에 꽉 차게, 또는 1.2배와 1.4배로 써서 획이 테두리를 여러 번 넘어도 같은 칸을 찾는지 확인한다."""
    found = find_boxes(draw([two((x0 + x1) / 2, (y0 + y1) / 2, size) for x0, y0, x1, y1 in SPOTS]), DIGIT, START, config)
    assert len(found) == 3 and all(abs(one - other) <= 4 for box, spot in zip(found, SPOTS) for one, other in zip(box[:4], spot))


def test_sort_boxes():
    """줄이 조금 기울어도 같은 줄은 왼쪽부터 놓는지 확인한다."""
    boxes = [Box(150, 160, 190, 184), Box(260, 98, 288, 122), Box(150, 104, 178, 128)]
    assert [box[:2] for box in sort_boxes(boxes, DIGIT)] == [(150, 104), (260, 98), (150, 160)]


def test_empty_boxes():
    """칸 안에 쓴 글씨는 지워지고 테두리와 칸 밖의 글씨는 남는지 확인한다."""
    image = draw([[(164, 104), (164, 120)]])
    clean = empty_boxes(image, [Box(*spot) for spot in SPOTS], DIGIT)
    assert image[112, 164].max() < 120 < 180 < clean[112, 164].min()
    assert clean[112, 150].max() < 110 and (clean[:80] == image[:80]).all()
    assert empty_boxes(image, [Box(*spot) for spot in SPOTS], DIGIT, [Box(*SPOTS[1])])[112, [150, 260]].max(axis=1).tolist()[0] > 180  # 다른 줄의 칸은 네모까지 가린다


def take(image, box=Box(*SPOTS[0]), others=()):
    """사진에서 칸 하나에 쓴 글씨를 떼어 낸다."""
    return take_writing(image, measure_dark(image), box, DIGIT, others)


def test_take_writing():
    """빈 칸은 None이고, 테두리를 넘은 획은 이어진 채로, 칸 밖의 다른 글씨는 빼고 떼어 내는지 확인한다."""
    assert take(draw()).picture is None
    alone = take(draw([[(164, 104), (164, 134)]])).picture
    beside = take(draw([[(164, 104), (164, 134)], [(196, 104), (196, 130)]])).picture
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
    assert (take(draw(strokes)).dash > config['blank_dash']) == minus


def test_keep_natural():
    """테두리와 옆에 인쇄된 글은 종이색으로 덮이고, 칸을 넘친 획은 사진 그대로 남는지 확인한다."""
    stroke, beside = [(164, 104), (164, 134)], [(196, 104), (196, 130)]
    photo, plain = take(draw([stroke, beside])).photo, take(draw([[(164, 108), (164, 116)], beside])).photo
    dark = photo.max(axis=2) < 150
    down, across = (np.flatnonzero(dark.any(axis=axis)) for axis in (1, 0))
    assert (np.diff(down) == 1).all() and len(down) > 1.2 * DIGIT * 4  # 아래로 넘친 획이 끊기지 않았다
    assert np.ptp(across) < 0.6 * DIGIT * 4  # 테두리도 옆의 획도 없다
    assert plain.shape[0] < photo.shape[0] and photo[0, 0].min() > 180


def test_front():
    """칸 왼쪽에 겹쳐 쓴 획이 있으면 front가 커지는지 확인한다. 부호를 등호 위에 쓴 것인지 의심할 때 쓴다."""
    three = [(160, 104), (166, 104), (161, 112), (166, 116), (159, 121)]
    assert take(draw([three])).front < 0.4 < 0.8 < take(draw([three, [(136, 112), (146, 112)]])).front


@pytest.mark.parametrize('size', [24, 30, 36, 42])
def test_take_big_writing(size):
    """칸보다 크게 써서 획이 칸의 둘레에만 있어도 빈칸으로 보지 않고, 숫자를 온전히 떼어 내는지 확인한다."""
    x0, y0, x1, y1 = SPOTS[0]
    picture = take(draw([two((x0 + x1) / 2, (y0 + y1) / 2, size)])).picture
    rows, columns = (np.flatnonzero((picture.max(axis=2) < 150).any(axis=axis)) for axis in (1, 0))
    assert 0.9 * size * 4 < np.ptp(rows) < 1.25 * size * 4 and 0.55 * size * 4 < np.ptp(columns) < 0.95 * size * 4
    assert (np.diff(rows) == 1).all() and (np.diff(columns) == 1).all()  # 테두리와 겹친 곳에서 끊기지 않았다


@pytest.mark.parametrize('gap', [3, 4])
def test_bar_above_box(gap):
    """칸의 바로 위에 분수의 가로선이 진하게 인쇄되어 있어도, 빈 칸은 비었다고 하고 쓴 글씨는 남기는지 확인한다. 칸의 자리는 가로선 쪽으로 1픽셀 어긋났다."""
    x0, y0, x1, y1 = SPOTS[0]
    bar = [(x0 - 4, y0 - gap), (x1 + 4, y0 - gap)]
    blank, wrote = (take_writing(image, measure_dark(image), Box(x0, y0 - 1, x1, y1), DIGIT) for image in (draw([bar]), draw([bar, two(164, 112, 15)])))
    assert blank.picture is None and wrote.picture is not None


@pytest.mark.parametrize('spot', SPOTS)
@pytest.mark.parametrize('across, down', [(0, 0), (1, 1), (-1, -1), (1, -1), (-1, 1)])
def test_shifted_box(spot, across, down):
    """다른 사진에서 옮겨 온 칸의 자리가 한 픽셀 어긋나도, 빈 칸은 비었다고 하고 쓴 글씨는 남기는지 확인한다."""
    x0, y0, x1, y1 = spot
    box = Box(x0 + across, y0 + down, x1 + across, y1 + down)
    blank, wrote = (take_writing(image, measure_dark(image), box, DIGIT) for image in (draw(), draw([two((x0 + x1) / 2, (y0 + y1) / 2, 15)])))
    assert blank.picture is None and wrote.picture is not None


def test_nearer_box():
    """두 칸 사이로 넘친 획은 가까운 칸의 글씨로만 보는지 확인한다. 윗줄의 획이 아랫줄 칸의 글씨에 섞이지 않는다."""
    boxes = [Box(*spot) for spot in ((150, 100, 178, 124), (150, 134, 178, 158))]
    image = draw([two(164, 112, 32), two(164, 146, 32)], boxes=[box[:4] for box in boxes])
    alone, shared = (take(image, boxes[1], others).picture for others in ((), boxes))
    assert shared.shape[0] < alone.shape[0] and shared.shape[0] - 2 * int(0.8 * DIGIT * 4) < 1.2 * 32 * 4


def test_wipe_writing():
    """칸 밖으로 넘친 글씨까지 지우고, 넘친 것이 없으면 None인지 확인한다. 칸 옆의 인쇄된 글은 남는다."""
    boxes, beside = [Box(*spot) for spot in SPOTS], [(192, 112), (204, 112)]
    assert wipe_writing(draw([[(164, 104), (164, 120)], beside]), boxes, DIGIT) is None
    image = draw([two(164, 112, 36), beside])
    clean = wipe_writing(image, boxes, DIGIT)
    assert image[95:98, 155:175].min() < 100 < 170 < clean[92:98, 150:180].min()  # 칸 위로 넘친 2의 윗획
    assert clean[112, 198].max() < 120


def test_pale_stroke():
    """6의 고리가 테두리의 모서리와 겹쳐, 선을 지우면 옅어지는 획도 끊기지 않고 남는지 확인한다. 끊기면 b나 t로 읽힌다."""
    six = [(174, 100), (166, 108), (161, 122), (164, 130), (171, 128), (178, 121), (175, 114), (166, 118), (162, 124)]
    picture = take(draw([six])).picture
    paper = (picture.max(axis=2) > 215).astype(np.uint8)
    assert np.sort(cv2.connectedComponentsWithStats(paper, connectivity=4)[2][1:, cv2.CC_STAT_AREA])[-2] > 100  # 고리 안의 종이가 갇혀 있다


def test_digit_beside_box():
    """-3을 크게 써서 3이 칸의 오른쪽 바깥에 놓여도 부호만 남기지 않는지 확인한다. 부호와 숫자가 다 있으면 옆에 인쇄된 글은 더하지 않는다."""
    minus, three = [(153, 112), (164, 112)], [(183, 96), (192, 97), (184, 111), (193, 120), (182, 130)]
    outside = take(draw([minus, three]))
    assert all(np.ptp(np.flatnonzero((picture.max(axis=2) < 150).any(axis=0))) > 36 * 4 for picture in (outside.picture, outside.photo))
    small = [(167, 104), (173, 104), (168, 112), (173, 116), (166, 121)]
    alone, beside = (take(draw([minus, small, *more])) for more in ((), [three]))
    assert abs(alone.picture.shape[1] - beside.picture.shape[1]) <= 4


def test_empty_close_boxes():
    """위아래로 붙은 칸을 비울 때 아랫줄의 칸을 가리다가 윗줄 네모의 밑변을 덮지 않는지 확인한다. 덮으면 □가 ⊆로 읽힌다."""
    boxes = [Box(150, 100, 178, 124), Box(150, 126, 178, 150)]
    clean = empty_boxes(draw(boxes=boxes), boxes, DIGIT)
    assert clean[[100, 124, 126, 150], 164].max() < 110
