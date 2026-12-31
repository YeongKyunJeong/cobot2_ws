"""판에 글씨가 남았는지 보는 계산을 답을 아는 가짜 사진으로 확인한다. 카메라와 로봇은 쓰지 않는다."""
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT/'scripts'))
import board_look as bl  # noqa: E402

LENS = [[910., 0, 640], [0, 910., 360], [0, 0, 1]]


def board(ink=(), dark=100, thick=6):
    """잡음과 조명 비침이 있는 판을 편 사진. ink는 (글, X mm, Y mm)들이다."""
    x0, x1, y0, y1 = bl.wipe_area()
    image = np.full((round((y1-y0)*bl.PX), round((x1-x0)*bl.PX)), 160.)
    image += np.linspace(-12, 12, image.shape[1])           # 고르지 않은 밝기
    cv2.rectangle(image, (0, 210), (290, 310), 225., -1)
    for text, x, y in ink:
        cover = np.zeros(image.shape, np.uint8)
        cv2.putText(cover, text, (round(x*bl.PX), round(y*bl.PX)), cv2.FONT_HERSHEY_SIMPLEX, 1.2, 255, thick, cv2.LINE_AA)
        image -= dark*(cover/255.)
    image += np.random.default_rng(1).normal(0, 2, image.shape)
    return cv2.cvtColor(np.clip(image, 0, 255).astype(np.uint8), cv2.COLOR_GRAY2BGR)


def test_clean_board_with_light_and_dust():
    """조명이 비치고 먼지와 이음매가 있어도 깨끗하다고 본다."""
    image = board()
    cv2.circle(image, (490, 82), 2, (40, 40, 40), -1)
    cv2.line(image, (40, 150), (42, 190), (40, 40, 40), 2)
    seen = bl.look(image)
    assert not seen.written and not seen.covered and .05 < seen.glare < .3


@pytest.mark.parametrize('ink, dark', [
    ([('x=4', 100, 40)], 100), ([('x=4', 100, 40)], 45),     # 지우다 남은 옅은 글씨
    ([('1', 95, 30)], 100), ([('2x=8', 90, 140)], 100), ([('-', 250, 160)], 100)])
def test_writing_is_seen(ink, dark):
    """글자 하나, 옅은 글씨, 조명이 비친 곳의 글씨도 찾는다."""
    seen = bl.look(board(ink, dark))
    assert seen.written and not seen.covered


def test_thick_writing_is_not_a_thing():
    """획이 만나 굵어진 곳이 있어도 물건으로 보지 않는다."""
    seen = bl.look(board([('3x4=12', 100, 40)], thick=9))
    assert seen.written and not seen.covered


def test_thing_on_the_board():
    """물건이 놓였으면 글씨가 아니라 물건이라고 알린다."""
    image = board()
    cv2.rectangle(image, (300, 60), (420, 130), (60, 90, 40), -1)
    assert bl.look(image).covered


def test_flatten_finds_the_place():
    """비스듬히 찍어도 판의 제자리로 펴고, 판이 다 안 보이면 알린다."""
    x0, x1, y0, y1 = bl.wipe_area()
    from scipy.spatial.transform import Rotation
    import yaml
    hand = yaml.safe_load((bl.CONFIG/'camera_tcp.yaml').read_text())
    down = Rotation.from_euler('ZYZ', [0, 165, 0], degrees=True)
    look = down*Rotation.from_quat(hand['quaternion_xyzw'])
    middle, spot = np.array([(x0+x1)/2, (y0+y1)/2, bl.TOP_MM]), np.array([600., 60., bl.TOP_MM])
    tcp = [*(middle-look.apply([0, 0, 500])-down.apply(hand['position_mm'])), 0, 165, 0]
    at = look.inv().apply(spot-tcp[:3]-down.apply(hand['position_mm']))
    image = np.full((720, 1280, 3), 200, np.uint8)
    cv2.circle(image, tuple(round(float(v)) for v in (910*at[0]/at[2]+640, 910*at[1]/at[2]+360)), 6, (0, 0, 0), -1)
    row, column = np.argwhere(bl.flatten(image, tcp, LENS, np.zeros(5))[:, :, 0] < 60).mean(0)
    assert np.allclose([x0+column/bl.PX, y1-row/bl.PX], spot[:2], atol=1.5)
    with pytest.raises(ValueError, match='다 들어오지'):
        bl.flatten(image, [tcp[0]+300, *tcp[1:]], LENS, np.zeros(5))
