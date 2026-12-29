"""Gazebo 없이 계산으로 만든 깊이 영상에서 책의 위치와 거절 조건을 시험한다."""
import numpy as np
import pytest

from assistant_grasp.book_pose import Camera, find_book, fit_plane

SIZE = (0.257, 0.188, 0.005)
CAMERA = Camera(462., 462., 320., 180., np.array([[0, -1., 0], [-1, 0, 0], [0, 0, -1]]).T,
                np.array([.45, 0, .5]))


def inside(points, x, y, yaw, length, width):
    """점이 돌아간 사각형 안에 있는지 반환한다."""
    c, s = np.cos(yaw), np.sin(yaw)
    local = np.abs((points[:, :2] - [x, y]) @ np.array([[c, -s], [s, c]]))
    return (local < [length / 2, width / 2]).all(1)


def picture(x=.45, y=0., yaw=.3, cover=None, size=SIZE):
    """책상 위 책을 위에서 본 (깊이, 책 마스크)를 만든다. cover는 책을 가리는 높은 상자다."""
    v, u = np.mgrid[:360, :640]
    rays = CAMERA.rays(np.c_[u.ravel(), v.ravel()])

    def hit(height):
        """높이가 같은 평면과 만나는 점을 반환한다."""
        return CAMERA.position + rays * ((height - .5) / rays[:, 2])[:, None]
    depth = np.full(len(rays), .5)
    book = inside(hit(size[2]), x, y, yaw, *size[:2])
    depth[book] = .5 - size[2]
    if cover:
        hidden = inside(hit(.05), *cover)
        depth[hidden], book[hidden] = .45, False
    return depth.reshape(360, 640), book.reshape(360, 640)


def off(pose, x, y, yaw):
    """찾은 자세의 (위치 오차 mm, 각도 오차 도)를 반환한다."""
    turn = abs((pose.yaw - yaw + np.pi / 2) % np.pi - np.pi / 2)
    return np.linalg.norm(pose.center[:2] - [x, y]) * 1000, np.degrees(turn)


@pytest.mark.parametrize('yaw', [0, .3, 1.2, np.pi / 2, 2.5])
def test_finds_any_direction(yaw):
    """책이 어느 방향이어도 1픽셀(약 1mm) 안팎으로 찾는다."""
    pose = find_book(*picture(yaw=yaw), CAMERA, SIZE)
    far, turn = off(pose, .45, 0, yaw)
    assert pose.valid and far < 1.5 and turn < .5 and pose.center[2] == pytest.approx(.005, abs=.001)


def test_covered_corner_does_not_pull_the_answer():
    """모서리가 가려져도 위치가 가린 물건 쪽이나 반대쪽으로 밀리지 않는다."""
    pose = find_book(*picture(yaw=0, cover=(.56, .08, .2, .12, .09)), CAMERA, SIZE)
    far, turn = off(pose, .45, 0, 0)
    assert pose.valid and pose.visible < .95 and far < 2 and turn < 1


def test_refuses_when_both_ends_are_hidden():
    """책등 방향의 양 끝이 모두 가려지면 어디까지가 책인지 모르므로 거절한다."""
    depth, mask = picture(yaw=0, cover=(.35, 0, 0, .08, .4))
    other, rest = picture(yaw=0, cover=(.56, 0, 0, .08, .4))
    pose = find_book(np.minimum(depth, other), mask & rest, CAMERA, SIZE)
    assert not pose.valid and pose.reason


@pytest.mark.parametrize('scale', [.8, 1.2])
def test_refuses_other_book(scale):
    """등록한 책과 크기가 다른 책은 거절한다."""
    pose = find_book(*picture(size=(SIZE[0] * scale, SIZE[1] * scale, .005)), CAMERA, SIZE)
    assert not pose.valid


def test_refuses_tiny_mask_and_missing_depth():
    """책이 거의 안 보이거나 책상 깊이가 없으면 이유를 알리며 멈춘다."""
    depth, mask = picture()
    with pytest.raises(ValueError, match='마스크'):
        find_book(depth, np.zeros_like(mask), CAMERA, SIZE)
    with pytest.raises(ValueError, match='책상'):
        find_book(np.zeros_like(depth), mask, CAMERA, SIZE)


def test_plane_ignores_other_objects():
    """점의 30%가 다른 높이에 있어도 책상 평면을 찾는다."""
    random = np.random.default_rng(0)
    points = np.c_[random.uniform(-.5, .5, (2000, 2)), random.normal(0, .001, 2000)]
    points[:600, 2] += .05
    normal, middle = fit_plane(points)
    assert normal[2] > .999 and abs(middle[2]) < .001
