"""계산 과정을 파일로 흘려보낸다. 보는 프로그램(watch.py)이 켜져 있을 때만 남기고, 꺼져 있으면 아무것도 하지 않는다.

계산하는 쪽은 그리는 쪽을 기다리지 않는다. 그리는 쪽이 느리거나 꺼져도 로봇 동작은 그대로다.
"""
import os
import pickle
import tempfile
import time
from pathlib import Path

FOLDER = Path(tempfile.gettempdir()) / f'grasp_trace_{os.getuid()}'
ON = FOLDER / 'on'                  # 보는 프로그램이 켜져 있는 동안 1초마다 새로 쓰는 파일


def watched():
    """보는 프로그램이 켜져 있으면 True다."""
    try:
        return time.time() - ON.stat().st_mtime < 5
    except OSError:
        return False


def note(kind, **values):
    """계산 과정 하나를 남긴다. 실패해도 계산에는 영향이 없다."""
    if not watched():
        return
    try:
        name = FOLDER / f'{time.time_ns()}_{os.getpid()}'
        name.with_suffix('.part').write_bytes(pickle.dumps((kind, values)))
        name.with_suffix('.part').rename(name.with_suffix('.pkl'))    # 다 쓴 파일만 보이게 한다.
    except OSError:
        pass


def tell(mission):
    """정한 계획(Mission)에서 그리는 데 필요한 것만 남긴다."""
    note('mission', thing=mission.thing, steps=[(one.name, one.path, one.width) for one in mission.steps],
         grasp=None if mission.choice is None else mission.choice.grasp, place=mission.place, size=mission.size)
