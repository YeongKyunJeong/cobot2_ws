"""켜지다 죽은 드라이버를 스스로 다시 켜는지 시험한다. 실제 드라이버는 켜지 않는다."""
from types import SimpleNamespace

import pytest

from assistant_grasp.guide import Guide


class FakeDriver:
    """처음 몇 번은 켜지다 죽는 드라이버."""

    name = '로봇 드라이버'

    def __init__(self, folder, failures):
        """failures번 죽는다."""
        self.log, self.failures, self.starts = folder / 'driver.log', failures, 0
        self.start()

    def start(self):
        """켠다."""
        self.starts += 1
        self.log.write_text('[ERROR] [ros2_control_node-1]: process has died' if self.starts <= self.failures else 'ok')

    def stop(self):
        """끈다."""

    def said(self, text):
        """출력에 text가 있는지."""
        return text in self.log.read_text()

    def dead(self):
        """launch 자체는 살아 있다."""
        return False


@pytest.mark.parametrize('failures, good, starts', [(0, True, 1), (1, True, 2), (9, False, 4)])
def test_restarts_dead_driver(tmp_path, monkeypatch, failures, good, starts):
    """죽으면 세 번까지 다시 켜고, 그래도 안 되면 포기한다. 실패한 기록은 남긴다."""
    monkeypatch.setattr('rclpy.spin_once', lambda *_, **__: None)
    driver = FakeDriver(tmp_path, failures)
    guide = SimpleNamespace(programs={'joints': driver}, node=None, recorder=SimpleNamespace(missing=lambda: []),
                            answers=lambda: driver.said('ok'))
    assert Guide.wait_ready(guide, limit=.3) == good and driver.starts == starts
    assert len(list(tmp_path.glob('driver_failed_*.log'))) == min(failures, 3)
