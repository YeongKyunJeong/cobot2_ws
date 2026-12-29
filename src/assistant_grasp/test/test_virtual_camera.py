"""Gazebo의 가상 카메라가 오래 써도 멈추지 않고, 찍은 책의 위치가 정답과 맞는지 시험한다."""
import numpy as np
import pytest

from assistant_grasp.book_pose import find_book
from assistant_grasp.compare import errors

pytest.importorskip('gz.transport13')
from assistant_grasp.virtual_camera import VirtualCamera  # noqa: E402


def test_many_moves_and_shots():
    """영상을 받으면서 80번 옮겨도 멈추지 않고, 두 자세 모두 책을 3mm 안으로 찾는다."""
    with VirtualCamera() as camera:
        book = camera.config['book']
        size = book['length'], book['width'], book['thickness']
        for turn in range(80):
            truth = .45, .001 * turn - .04, .03 * turn
            camera.place({'book': (*truth[:2], size[2] / 2, truth[2])})
            if turn % 10 == 0:
                for view in camera.config['views']:
                    pose = find_book(*camera.shoot(view), size)
                    assert pose.valid and errors(pose.center, pose.yaw, truth)[0] < 3
        assert np.isfinite(pose.error)
