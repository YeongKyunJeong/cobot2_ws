"""문자가 든 분수와 지수를 책에서 읽는 말로 바꾸는지 확인한다."""
import pytest

from assistant_ai.reading import to_speech


@pytest.mark.parametrize('text,said', [
    ('x/4+x/6=5', '사분의 엑스 더하기 육분의 엑스는 오'), ('12/x', '엑스분의 십이'), ('3/4', '사분의 삼'), ('(x+4)/3', '삼분의 ( 엑스 더하기 사)'), ('2^a', '이의 에이제곱')])
def test_letters(text, said):
    """x/4는 '사분의 엑스'이고, 수만 있는 분수는 그대로인지 확인한다."""
    assert to_speech(text) == said
