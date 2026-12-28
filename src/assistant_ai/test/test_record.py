"""녹음 도구의 저장·이어쓰기·삭제를 가짜 마이크 입력으로 검사한다."""
import sys
import wave
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'wakeword'))
import record  # noqa: E402

CONFIG = {'sample_rate': 16000, 'clip_seconds': 2.0, 'quiet_peak': 0.03, 'clip_peak': 0.99}


def test_record_delete_resume(tmp_path, monkeypatch):
    """두 번 녹음, 마지막 삭제, 다시 녹음한 뒤 파일과 형식을 확인한다."""
    keys = iter(['', '', 'd', 'd', '', 'q'])
    monkeypatch.setattr('builtins.input', lambda _: next(keys))
    monkeypatch.setattr(record.time, 'sleep', lambda _: None)
    monkeypatch.setattr(record, 'record', lambda _: np.zeros((32000, 1), np.int16))
    record.run('positive', 1, tmp_path, CONFIG)
    assert sorted(p.name for p in tmp_path.iterdir()) == ['s1_0001.wav', 's1_0002.wav']
    with wave.open(str(tmp_path / 's1_0001.wav')) as file:
        assert (file.getframerate(), file.getnchannels(), file.getnframes()) == (16000, 1, 32000)


def test_level_warning():
    """작은 소리와 깨진 소리에만 경고가 붙는지 확인한다."""
    assert '작습니다' in record.level(np.zeros(10, np.int16), CONFIG)
    assert '깨졌' in record.level(np.full(10, -32768, np.int16), CONFIG)
    assert '·' not in record.level(np.full(10, 9000, np.int16), CONFIG)
