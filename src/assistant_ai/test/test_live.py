"""호출어만 말한 경우와 문장 속에 들어 있는 경우의 판정을 검사한다."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'wakeword'))
from live_test import judge  # noqa: E402


@pytest.mark.parametrize('text,mark', [
    ('선생님', '★'), ('선생님!', '★'), ('선생님, 선생님.', '★'),
    ('우리 선생님이 그러셨어', '☆'), ('손님', ' '), ('', ' ')])
def test_judge(text, mark):
    """판정 기호가 기대와 같은지 확인한다."""
    assert judge(text, '선생님') == mark
