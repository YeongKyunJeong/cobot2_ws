"""문장 녹음·채점 도구를 가짜 마이크와 가짜 받아쓰기로 검사한다."""
import sys
from pathlib import Path

import numpy as np
import yaml

PACKAGE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PACKAGE / 'wakeword'))
import sentences  # noqa: E402

VOICE = yaml.safe_load((PACKAGE / 'config/ai.yaml').read_text())['/**']['ros__parameters']
LISTS = yaml.safe_load((PACKAGE / 'wakeword/sentences.yaml').read_text())
KEYWORDS = {key: VOICE[f'{key.lower()}_keywords'] for key in sentences.KEYWORDS}


def test_perfect_transcript_scores_all():
    """글자를 완벽히 받아쓰면 목록의 모든 문장이 정답과 같아야 한다."""
    for text, expected in LISTS['commands']['sentences'].items():
        listening = not text.startswith(VOICE['wake_word'])
        actual = sentences.hear_command([text], listening, lambda speech, _: speech, VOICE, KEYWORDS)
        assert actual == (text, expected)
    for text, expected in LISTS['answers']['sentences'].items():
        assert sentences.hear_answer([text], lambda speech, _: speech, VOICE)[1] is expected
    for text, expected in LISTS['numbers']['sentences'].items():
        assert sentences.hear_number([text], lambda speech, _: speech)[1] == expected


def test_judge():
    """되묻는 실수와 엉뚱하게 실행하는 실수를 구분한다."""
    assert sentences.judge('FETCH pen', 'UNKNOWN') == '못 알아들음'
    assert sentences.judge('UNKNOWN', 'FETCH pen') == '잘못 알아들음'
    assert sentences.judge(False, None) == '못 알아들음'
    assert sentences.judge(False, True) == '잘못 알아들음'


def test_record_redo_and_resume(tmp_path, monkeypatch):
    """앞 문장을 다시 녹음하고, 종료 뒤에는 남은 문장부터 이어서 녹음한다."""
    clips = [(tmp_path / f's1_{name}.wav', name, 'UNKNOWN', 1.0) for name in 'abc']
    config = {'sample_rate': 16000, 'quiet_peak': 0.03, 'clip_peak': 0.99}
    made = []
    monkeypatch.setattr(sentences.time, 'sleep', lambda _: None)
    monkeypatch.setattr(sentences, 'record', lambda _: made.append(1) or np.zeros((16000, 1), np.int16))
    for keys, count, files in ((['', 'r', '', 'q'], 2, 1), (['', ''], 4, 3)):
        answers = iter(keys)
        monkeypatch.setattr('builtins.input', lambda _: next(answers))
        sentences.record_all(clips, 1, config)
        assert (len(made), len(list(tmp_path.iterdir()))) == (count, files)
