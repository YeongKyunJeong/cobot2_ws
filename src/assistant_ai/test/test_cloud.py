"""포인트 클라우드와 크기 측정을 가상의 책(30x22 cm)으로 검사한다. 카메라와 GPU를 사용하지 않는다."""
from pathlib import Path

import cv2
import numpy as np
import pytest
import yaml

from assistant_ai.cloud import (compare_size, measure, save_ply, Surface, to_pixels, to_points,
                                to_rays)

CONFIG = yaml.safe_load((Path(__file__).parents[1] / 'vision/cloud.yaml').read_text())
MATRIX = np.array([[906.1, 0, 646.3], [0, 905.8, 363.6], [0, 0, 1]])
BOOK = np.array([[-.15, -.11, 0], [.15, -.11, 0], [.15, .11, 0], [-.15, .11, 0]])


def scene(tilt, noise=0.0, turn=20, shape=BOOK):
    """0.6 m 앞에 tilt도 기운 책과 1.2 m 뒤 바닥이 있는 (depth, 책 윤곽)을 만든다."""
    turned = cv2.Rodrigues(np.array([0, 0, np.radians(turn)]))[0]
    tilted = cv2.Rodrigues(np.array([np.radians(tilt), 0, 0]))[0]
    corners = shape @ (tilted @ turned).T + [0, 0, .6]
    contour = to_pixels(corners, MATRIX).round().astype(np.int32)
    v, u = np.mgrid[:720, :1280]
    normal = tilted[:, 2]
    rays = to_rays(np.column_stack([u.ravel(), v.ravel()]), MATRIX)
    book = (.6 * normal[2] / (rays @ normal)).reshape(720, 1280)
    mask = cv2.fillPoly(np.zeros((720, 1280), np.uint8), [contour], 1).astype(bool)
    depth = np.where(mask, book, 1.2) + np.random.default_rng(1).normal(0, noise, mask.shape)
    return (depth * 1000).round().astype(np.uint16), contour


@pytest.mark.parametrize('tilt', [0, 30, 60])
def test_book_size(tilt):
    """책이 기울어도 실제 크기와 5 mm 안에서 맞고 방향도 맞다. depth 잡음은 3 mm다."""
    result, _ = measure(*scene(tilt, 0.003), MATRIX, CONFIG)
    assert result.kind == 'cover'
    assert result.size == pytest.approx((.30, .22), abs=0.005)
    assert abs(result.normal[2]) == pytest.approx(np.cos(np.radians(tilt)), abs=0.02)
    assert compare_size(result, CONFIG['sizes']['math_book'], CONFIG['size_tolerance']) == 'ok'


@pytest.mark.parametrize('tilt, turn', [(0, 20), (0, 60), (40, 90)])
def test_top_of_book(tilt, turn):
    """책을 위에서 봐 22 x 1.5 cm 윗면만 보여도 길이를 5 mm 안에서 잰다. depth 잡음은 3 mm다."""
    result, _ = measure(*scene(tilt, 0.003, turn, BOOK * [.22 / .30, .015 / .22, 1]), MATRIX, CONFIG)
    assert result.kind == 'top'
    assert result.size == pytest.approx((.22, .015), abs=0.005)


def test_background_and_holes():
    """윤곽에 뒤쪽 바닥이 30% 섞이고 depth가 군데군데 비어도 책의 면을 찾는다."""
    depth, contour = scene(30)
    x, y = contour.min(axis=0)
    width, height = np.ptp(contour, axis=0)
    depth[y:y + height, x:x + int(width * .3)] = 1200
    depth[::3] = 0
    assert measure(depth, contour, MATRIX, CONFIG)[0].size == pytest.approx((.30, .22), abs=0.005)


def test_unusable_depth():
    """depth가 거의 없거나 책을 옆에서 스치듯 보면 추측하지 않고 이유를 알려 준다."""
    depth, contour = scene(0)
    assert measure(np.zeros_like(depth), contour, MATRIX, CONFIG) == (None, 'little depth')
    assert measure(*scene(80), MATRIX, CONFIG) == (None, 'side view')


def test_compare_size():
    """작게 재면 가려진 것, 크게 재면 잘못 잰 것으로 구분한다."""
    def compare(kind, *size):
        """kind 면을 size로 쟀을 때의 판정을 반환한다."""
        return compare_size(Surface(kind, *[None] * 4, size), (.30, .22), .02)
    assert [compare('cover', *size) for size in ((.29, .21), (.30, .12), (.40, .22))] == [
        'ok', 'small', 'big']
    assert [compare('top', *size) for size in ((.22, .03), (.15, .01), (.30, .01))] == [
        'ok', 'small', 'big']


def test_points_and_file(tmp_path):
    """렌즈 중심의 픽셀은 정면에 놓이고, 거리값이 0인 픽셀은 빠지며, 점 수대로 저장된다."""
    depth = np.zeros((720, 1280), np.uint16)
    depth[364, 646] = 500
    points = to_points(depth, np.ones_like(depth, bool), MATRIX)
    assert points == pytest.approx(np.array([[0, 0, .5]]), abs=0.001)
    save_ply(tmp_path / 'a.ply', points)
    assert (tmp_path / 'a.ply').read_text().splitlines()[2:] == [
        'element vertex 1', 'property float x', 'property float y', 'property float z',
        'end_header', '-0.00017 0.00022 0.50000']
