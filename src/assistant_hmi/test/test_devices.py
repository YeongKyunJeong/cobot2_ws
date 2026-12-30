"""장비 켜고 끄기를 시험한다. 실제 드라이버 대신 잠자는 명령을 쓰므로 로봇과 카메라에는 닿지 않는다."""
import asyncio

import pytest

from assistant_hmi.devices import DeviceError, Devices


class Sensors:
    """이름이 seen에 있는 장비만 연결된 것으로 답하는 가짜."""

    def __init__(self):
        """아무것도 연결되지 않은 채로 시작한다."""
        self.seen = set()

    def connected(self, name):
        """연결됐는지 반환한다."""
        return name in self.seen


@pytest.fixture
def bench(tmp_path):
    """가짜 실행 파일을 쓰는 Devices를 만드는 함수와 가짜 연결을 제공한다."""
    script = tmp_path / 'run.sh'
    script.write_text('#!/bin/bash\n[ "$1" = camera ] && { echo "D435i가 보이지 않습니다"; exit 1; }\nsleep 60 & wait\n')
    script.chmod(0o755)
    sensors, reason = Sensors(), ['']

    async def busy():
        """끄면 안 되는 이유를 반환한다."""
        return reason[0]
    return lambda: Devices(sensors, busy, lambda: None, script, tmp_path / 'run'), sensors, reason


def state(devices, name='robot'):
    """장비의 상태 이름을 반환한다."""
    return devices.view()['items'][name]['state']


def test_on_off_and_restart(bench):
    """켜는 중, 켜짐, 꺼짐이 차례로 보이고, 백엔드를 다시 켜도 이어서 끌 수 있다."""
    async def run():
        """켜기부터 끄기까지 한 번 한다."""
        make, sensors, reason = bench
        devices = make()
        assert state(devices) == 'OFF'
        await devices.switch('robot', True)
        assert state(devices) == 'STARTING'
        number = devices._process('robot')
        await devices.switch('robot', True)                  # 두 번 눌러도 하나만 켠다.
        assert devices._process('robot') == number
        sensors.seen.add('robot')
        assert state(devices) == 'ON'
        again = make()
        assert state(again) == 'ON' and again._process('robot') == number
        reason[0] = '작업이 진행 중이에요'
        with pytest.raises(DeviceError, match='진행 중'):
            await devices.switch('robot', False)
        assert state(devices) == 'ON'
        reason[0] = ''
        sensors.seen.clear()
        await devices.switch('robot', False)
        assert state(devices) == state(again) == 'OFF'
    asyncio.run(run())


def test_failure_and_others_device(bench):
    """켜지 못하면 이유를 보이고, 다른 터미널에서 켠 것은 끄지 않는다."""
    async def run():
        """없는 카메라를 켜 보고, 남이 켠 카메라를 꺼 본다."""
        make, sensors, _ = bench
        devices = make()
        await devices.switch('camera', True)
        while state(devices, 'camera') == 'STARTING':
            await asyncio.sleep(.02)
        assert devices.view()['items']['camera']['state'] == 'ERROR'
        assert '보이지 않습니다' in devices.view()['items']['camera']['message']
        sensors.seen.add('camera')
        assert state(devices, 'camera') == 'ON'
        with pytest.raises(DeviceError, match='다른 터미널'):
            await devices.switch('camera', False)
    asyncio.run(run())


def test_mock_run_never_starts():
    """모의 실행에서는 켤 수 없다."""
    devices = Devices(None, None, None)
    assert not devices.view()['available']
    with pytest.raises(DeviceError, match='모의'):
        asyncio.run(devices.switch('robot', True))
