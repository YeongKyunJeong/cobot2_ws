"""시간을 묻는 말을 알아듣고 연월일시분을 바르게 읽는지 검사한다."""
from datetime import datetime
from pathlib import Path

import pytest
import yaml

from assistant_ai.clock import answer_time, read_time
from assistant_ai.intent import KEYWORDS, interpret
from assistant_ai.voice import Dialog

CONFIG = yaml.safe_load((Path(__file__).parents[1] / 'config/ai.yaml').read_text())
CONFIG = CONFIG['/**']['ros__parameters']


@pytest.mark.parametrize('moment,expected', [
    ((2026, 12, 29, 21, 5), '지금은 이천이십육년 십이월 이십구일 오후 아홉 시 오 분이에요.'),
    ((2027, 1, 5, 9, 30), '지금은 이천이십칠년 일월 오일 오전 아홉 시 삼십 분이에요.'),
    ((2027, 6, 1, 0, 1), '지금은 이천이십칠년 유월 일일 오전 열두 시 일 분이에요.'),
    ((2027, 10, 10, 12, 0), '지금은 이천이십칠년 시월 십일 오후 열두 시예요.')])
def test_read_time(moment, expected):
    """달과 시의 특별한 읽기, 자정과 정오, 0분을 확인한다."""
    assert read_time(datetime(*moment)) == expected


def ask(text):
    """설정에 적힌 문장으로 시간을 묻는 말인지 확인한다."""
    return answer_time(text, CONFIG['time_sentences'], CONFIG['utc_offset_hours'])


@pytest.mark.parametrize('text', ['시간 알려주세요.', '시간 알려 주세요', '지금 시간 알려주세요', '지금 몇 시예요?', '몇시야'])
def test_asked(text):
    """시간을 묻는 말에는 대답하고, 로봇 명령으로는 보지 않는지 확인한다."""
    keywords = {key: CONFIG[key.lower() + '_keywords'] for key in KEYWORDS}
    assert ask(text).startswith('지금은 ') and interpret(text, keywords)[0] == 'UNKNOWN'


@pytest.mark.parametrize('text', ['시간 없어요', '한 시간 뒤에 알려 주세요', '몇 번이에요', '펜 주세요', ''])
def test_not_asked(text):
    """비슷한 다른 말에는 대답하지 않는지 확인한다."""
    assert ask(text) is None


def test_dialog():
    """부른 뒤에만 답하고 대기로 돌아가며, 작업 중이거나 질문을 받은 동안에도 답하는지 확인한다."""
    dialog = Dialog('선생님', 5.0, lambda text: False,
                    reply=lambda text: '아홉 시' if text == '몇 시예요' else None)
    assert dialog.hear('몇 시예요') == (None, None)
    assert dialog.hear('선생님, 몇 시예요') == ('아홉 시', None) and dialog.deadline is None
    dialog.hear('선생님')
    assert dialog.hear('몇 시예요') == ('아홉 시', None) and dialog.deadline is None
    assert dialog.hear('선생님, 몇 시예요', busy=True) == ('아홉 시', None)
    assert dialog.answer('선생님, 몇 시예요', 'p1', lambda text: None) == ('아홉 시', None)
