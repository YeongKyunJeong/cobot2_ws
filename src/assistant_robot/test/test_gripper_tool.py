"""그리퍼 단독 명령의 설정과 보내는 값을 확인한다."""
import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest

from assistant_robot import pen_real

spec = importlib.util.spec_from_file_location('gripper_tool', Path(__file__).resolve().parents[3]/'scripts/gripper.py')
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)


@pytest.mark.parametrize('force', [2, 41])
def test_force_limit(force):
    with pytest.raises(ValueError):
        tool.settings({}, force)


@pytest.mark.parametrize('held,expected,state', [(True, [200, 30, 16], (0, 1, 50.)), (False, [200, 960, 16], (0, 0, 96.))])
def test_command_values(monkeypatch, held, expected, state):
    sent = []
    hand = pen_real.RG2.__new__(pen_real.RG2)
    hand.node = SimpleNamespace(count_services=lambda _: 0)
    hand.cfg = tool.settings({}, 20)
    hand.client = SimpleNamespace(write_registers=lambda address, values, slave: sent.append(values)
                                  or SimpleNamespace(isError=lambda: False))
    hand.read = lambda: state
    monkeypatch.setattr(pen_real.time, 'sleep', lambda _: None)
    hand.command(held, close_only=held)
    assert sent == [expected]
