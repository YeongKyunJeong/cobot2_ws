"""쪽 아래에 인쇄된 쪽 번호를 찾고 읽는 일을 확인한다. 사진 대신 책의 배치를 흉내 내어 그린 그림을 쓴다."""
from pathlib import Path

import cv2
import numpy as np
import pytest
import yaml

from assistant_ai.page_number import Foot, cut_foot, find_foot, parse_page, read_page, wipe_feet
from assistant_ai.problems import Problem, find_ink
from assistant_ai.vote import make_shot

BLACK, BLUE = (40, 40, 40), (170, 110, 70)


@pytest.fixture(scope='module')
def config():
    """실제로 쓰는 설정을 읽는다."""
    return yaml.safe_load((Path(__file__).parents[1] / 'vision/problems.yaml').read_text())


def write(image, text, left, bottom, tall, color=BLACK, thick=2):
    """숫자의 높이가 획의 굵기와 번짐까지 더해 tall 픽셀쯤 되게 글을 쓰고 오른쪽 끝의 x를 반환한다."""
    size = (tall - thick - 2) / 21
    cv2.putText(image, text, (left, bottom), cv2.FONT_HERSHEY_SIMPLEX, size, color, thick, cv2.LINE_AA)
    return left + cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, size, thick)[0][0]


def draw(side, number='130', color=BLACK, title='CHAPTER TITLE', **places):
    """종이에 문제 하나와 쪽 번호가 있는 사진을 그린다. places의 이름(outside, under)마다 그 자리에 글자를 더 적는다."""
    image = np.full((720, 1280, 3), 205, np.uint8)
    write(image, '05', 330, 420, 20, BLUE)
    write(image, '3x+5=2', 390, 420, 14, thick=1)
    left = side == 'left'
    end = write(image, number, 300 if left else 900, 600, 16, color, 3)
    if title:
        width = cv2.getTextSize(title, cv2.FONT_HERSHEY_SIMPLEX, 7 / 21, 1)[0][0]
        write(image, title, end + 14 if left else 900 - 14 - width, 598, 10, thick=1)
    if 'outside' in places:
        write(image, places['outside'], 230 if left else end + 40, 600, 14)
    if 'under' in places:
        write(image, places['under'], 310 if left else 890, 632, 14)
    return image


@pytest.mark.parametrize('side,number', [('left', '130'), ('left', '80'), ('right', '131'), ('right', '85')])
def test_find(side, number, config):
    """단원 이름 옆의 쪽 번호만 찾고, 자른 사진에 단원 이름이 들어가지 않는지 확인한다."""
    image = draw(side, number)
    (x0, y0, x1, y1), line = find_foot(image, side, config)
    assert abs(x0 - (300 if side == 'left' else 900)) <= 4 and 14 <= y1 - y0 <= 20 and abs(y1 - 600) <= 5
    width = cv2.getTextSize('CHAPTER TITLE', cv2.FONT_HERSHEY_SIMPLEX, 7 / 21, 1)[0][0]
    assert line[2] - line[0] == pytest.approx(x1 - x0 + 14 + width, abs=6) and (line[0] == x0 if side == 'left' else line[2] == x1)
    foot = cut_foot(image, side, 'a', config)
    assert foot.name == 'a' and foot.sharp > 0 and foot.image.shape[1] < x1 - x0 + 20 and foot.line == line
    assert find_foot(image, 'right' if side == 'left' else 'left', config) is None  # 반대쪽의 쪽 번호는 읽지 않는다


@pytest.mark.parametrize('side', ['left', 'right'])
@pytest.mark.parametrize('change', [
    {'title': ''}, {'title': 'T'}, {'color': BLUE}, {'color': (165, 165, 165)}, {'outside': '7'}, {'under': '12'}])
def test_not_page(side, change, config):
    """단원 이름이 없거나, 색이 있거나 흐리거나, 바깥쪽이나 아래에 글자가 있으면 쪽 번호로 보지 않는지 확인한다."""
    number = '130' if side == 'left' else '131'
    assert find_foot(draw(side, number), side, config)
    assert find_foot(draw(side, number, **change), side, config) is None


def test_empty(config):
    """빈 종이와 책상만 있는 사진에서 멈추지 않는지 확인한다."""
    for value in (205, 0):
        assert find_foot(np.full((720, 1280, 3), value, np.uint8), 'left', config) is None


def test_below_problems(config):
    """문제 번호이거나 문제 번호보다 위에 있는 숫자는 쪽 번호로 쓰지 않는지 확인한다. 80쪽의 18번을 18쪽으로 읽으면 안 된다."""
    image = draw('left', '18')
    assert cut_foot(image, 'left', 'a', config, [(330, 400, 360, 420)])
    assert cut_foot(image, 'left', 'a', config, [(330, 400, 360, 420), (300, 584, 325, 600)]) is None
    assert cut_foot(image, 'left', 'a', config, [(500, 640, 530, 660)]) is None


def shoot(image, config, foot=True, floor=720, down=0):
    """그린 사진의 05번을 쪽 번호 바로 위까지 자른 Shot을 만든다. foot이 False면 쪽 번호를 못 찾은 사진이다. down은 사진에서 내려간 거리다."""
    box, mark = (310, 380 + down, 700, 570 + down), (330, 400 + down, 360, 420 + down)
    found = cut_foot(image, 'left', 'a', config, [mark]) if foot else None
    return make_shot(Problem(5, 0, box, mark, True), image[box[1]:box[3], box[0]:box[2]], 'a', None, image, floor, found.line if found else None)


def test_wipe(config):
    """문제 사진에 들어온 쪽 번호 줄만 지우고 그 옆과 위에 쓴 답은 남기는지 확인한다. 쪽 번호를 못 찾은 사진은 다른 사진에서 잰 자리로 지운다."""
    plain = draw('left')
    end = find_foot(plain, 'left', config)[1][2]
    write(plain, 'x=-1', end + 40, 604, 20)
    write(plain, 'x=7', 400, 520, 20)
    moved = np.vstack([plain[:30], plain[:-30]])  # 30픽셀 아래로 내려간 사진
    shots = [shoot(plain, config), shoot(plain, config), shoot(moved, config, False, down=30)]
    assert shots[0].foot and not shots[2].foot
    before = plain.copy()
    for shot, clean in zip(shots, wipe_feet(shots, config)):
        ink, start = find_ink(clean.photo, config), shot.mark[1] - 400
        assert not ink[575 + start:, :end + 20].any()  # 쪽 번호와 단원 이름
        for part in ((slice(390 + start, 430 + start), slice(320, 480)), (slice(495 + start, 530 + start), slice(395, 460)), (slice(575 + start, 615 + start), slice(end + 30, end + 120))):
            assert np.array_equal(clean.photo[part], shot.photo[part]) and ink[part].any()  # 문제와 학생이 쓴 두 답
        left, top, right, bottom = clean.box
        assert np.array_equal(clean.image, clean.photo[top:bottom, left:right]) and clean.box[:3] == shot.box[:3] and bottom >= 615 + start
    assert np.array_equal(plain, before)  # 받은 사진은 고치지 않는다


def test_wipe_blank(config):
    """쪽 번호 옆에 쓴 글씨가 없으면 사진을 넓히지 않고, 사진에 이미 들어온 쪽 번호 줄만 지우는지 확인한다."""
    image = draw('left')
    shot = shoot(image, config)
    clean = wipe_feet([shot], config)[0]
    assert clean.box == shot.box and np.array_equal(clean.image, shot.image) and not find_ink(clean.photo, config)[575:].any()
    left, top, right, _ = shot.box
    low = shot._replace(image=image[top:610, left:right], box=(left, top, right, 610))  # 쪽 번호까지 함께 잘린 사진
    clean = wipe_feet([low], config)[0]
    assert clean.box == low.box and find_ink(low.image, config)[195:].any() and not find_ink(clean.image, config)[195:].any()
    write(image, '3', 560, 604, 12)  # 작게 쓴 답 하나만 있어도 넓힌다
    assert wipe_feet([shoot(image, config)], config)[0].box[3] > 604


def test_wipe_nothing(config):
    """쪽 번호를 한 장에서도 못 찾았거나, 아래에 다른 문제가 있어 쪽 번호까지 내려가지 않는 문제는 그대로 두는지 확인한다."""
    image = draw('left')
    lost, found = shoot(image, config, False), shoot(image, config)
    assert wipe_feet([lost], config)[0] is lost
    small = lost._replace(digit=found.digit - config['foot_alike'] - 1)  # 크기가 다르게 찍힌 사진의 자리는 빌리지 않는다
    assert wipe_feet([found, small], config)[1] is small
    short, beside = shoot(image, config, floor=560), found._replace(box=(700, 380, 1000, 570))
    assert wipe_feet([short, beside], config) == [short, beside]
    assert wipe_feet([short, found, short], config) == [short, found, short]  # found는 아래 번호를 놓친 사진일 뿐이다
    assert wipe_feet([short, found, found], config)[1] is not found  # 한 장에서만 보인 아래 번호는 잘못 읽은 것으로 본다


@pytest.mark.parametrize('text,side,page', [
    ('130', 'left', '130'), (' 131.\n', 'right', '131'), ('8', 'left', '8'), ('130', 'right', ''), ('131', 'left', ''), ('08', 'left', ''), ('285', 'right', ''),
    ('1301', 'left', ''), ('4', 'left', ''), ('', 'left', ''), ('130 132', 'left', ''), ('x=12', 'left', '12'), ('2x=12', 'left', ''), ('문자의 사용', 'left', '')])
def test_parse_page(text, side, page, config):
    """왼쪽은 짝수, 오른쪽은 홀수이고 교재에 있는 쪽일 때만 받는지 확인한다."""
    assert parse_page(text, side, config) == page


@pytest.mark.parametrize('texts,page,used', [
    (['130', '130', '132'], '130', 2), (['180', '130', '130'], '130', 3), (['130'], '', 1), ([], '', 0), (['131', '', '4', '7'], '', 4),
    (['130', '132', '134', '136', '138', '140', '130'], '', 6)])
def test_read_page(texts, page, used, config):
    """선명한 순서로 읽어 두 장이 같으면 바로 정하고, 정해지지 않으면 모른다고 하는지 확인한다."""
    feet = [Foot(np.full((20, 40, 3), index, np.uint8), 1 - index / 10, str(index)) for index in range(len(texts))]
    seen = []

    def read(image, length):
        """사진에 적어 둔 순서로 글을 돌려준다."""
        seen.append(int(image[0, 0, 0]))
        return texts[seen[-1]]
    assert read_page(feet[::-1], 'left', read, config) == page
    assert seen == list(range(used))
