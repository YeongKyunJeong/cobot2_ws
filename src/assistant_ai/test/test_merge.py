"""같은 문제를 찍은 사진들을 맞추어 겹치고, 어긋나거나 다른 사진은 빼는지 확인한다. 사진은 직접 그린다."""
from pathlib import Path

import cv2
import numpy as np
import pytest
import yaml

from assistant_ai.merge import carry_spots, clear_shots, merge_shots
from assistant_ai.vote import Shot

BOX = (60, 60, 420, 200)


@pytest.fixture
def config():
    """실제 설정 파일을 읽는다."""
    return yaml.safe_load((Path(__file__).parents[1] / 'vision/problems.yaml').read_text())


def page(text='12 (3-8)x2+7=45', moved=(0, 0), noise=14, seed=0):
    """글을 쓴 큰 종이를 옮겨서 줄여 찍은 사진을 만든다. moved는 옮긴 거리(픽셀)이고 소수여도 된다."""
    big = np.full((1200, 2000, 3), 200, np.uint8)
    cv2.putText(big, text, (300, 480), cv2.FONT_HERSHEY_DUPLEX, 3, (60, 60, 60), 8, cv2.LINE_AA)
    cv2.putText(big, 'abc 961', (320, 680), cv2.FONT_HERSHEY_DUPLEX, 3, (60, 60, 60), 8, cv2.LINE_AA)
    small = cv2.warpAffine(big, np.float32([[0.25, 0, moved[0]], [0, 0.25, moved[1]]]), (500, 300), flags=cv2.INTER_AREA)
    return np.clip(small + np.random.default_rng(seed).normal(0, noise, small.shape), 0, 255).astype(np.uint8)


def shot(photo, moved=(0, 0)):
    """사진에서 문제 칸을 자른 Shot을 만든다."""
    x0, y0, x1, y1 = (int(side + moved[index % 2]) for index, side in enumerate(BOX))
    return Shot(photo[y0:y1, x0:x1], 20, 26, 40, '1', None, photo, (x0, y0, x1, y1), (x0 + 8, y0 + 30, x0 + 40, y0 + 50), 290)


def test_merge(config):
    """조금씩 옮겨 찍은 사진을 모두 겹치고, 겹친 사진이 한 장보다 깨끗한지 확인한다."""
    places = [(0, 0), (3.4, -2.6), (-4.7, 1.3), (1.5, 4.5)]
    shots = [shot(page(moved=place, seed=index), place) for index, place in enumerate(places)]
    clear = shot(page(noise=0))
    goal, _ = merge_shots([clear], BOX[3], {**config, 'merge_sharp': 0})
    errors = []
    for count in (1, 4):
        picture, merged = merge_shots(shots[:count], BOX[3], {**config, 'merge_sharp': 0})
        assert merged == count and picture.shape == (3 * 140, 3 * 360, 3)
        errors.append(np.abs(picture.astype(float) - goal)[60:-60, 60:-60].mean())
    assert errors[1] < 0.9 * errors[0]


def test_leave_out(config):
    """다른 문제를 찍은 사진과 빈 종이는 겹치지 않는지 확인한다."""
    other, empty = shot(page('97 5+6x(1-4)=2', seed=1)), shot(np.full((300, 500, 3), 200, np.uint8))
    assert merge_shots([shot(page()), other, empty], BOX[3], config)[1] == 1 and merge_shots([empty, other], BOX[3], config)[1] == 1


def test_clear_shots(config):
    """사진을 서로 다른 묶음으로 나누어 겹치고, 원래 사진은 바꾸지 않으며, 사진이 모자라면 빈 목록인지 확인한다."""
    places = [(0, 0), (3.4, -2.6), (-4.7, 1.3), (1.5, 4.5), (2.2, 0.7), (-1.6, -3.1), (0.8, 2.9)]
    taken = [shot(page(moved=place, seed=index), place)._replace(sharp=40 - index) for index, place in enumerate(places)]
    before = taken[0].photo.copy()
    clear = clear_shots(taken, config)
    assert len(clear) == 3 and all(one.box == taken[0].box and one.image.shape == taken[0].image.shape for one in clear)
    assert (taken[0].photo == before).all() and np.abs(clear[0].image.astype(int) - clear[1].image).mean() > 0.5
    assert clear_shots(taken[:4], config) == []


def test_carry_spots():
    """한 사진의 점이 옮겨 찍은 사진의 같은 글자 자리로 가고, 맞출 수 없는 사진은 None인지 확인한다."""
    base, spots = shot(page()), [(40, 40), (200, 60), (120, 110)]
    places = [(3.4, -2.6), (-4.7, 1.3)]
    moved = [shot(page(moved=place, seed=index)) for index, place in enumerate(places)]  # 문제 칸은 같은 자리에서 자르고 종이만 옮겼다
    carried = list(carry_spots(base, spots, [*moved, shot(np.full((300, 500, 3), 200, np.uint8))]))
    assert carried[2] is None and all(np.abs(found - spots - np.float32(place)).max() < 1 for found, place in zip(carried, places))
