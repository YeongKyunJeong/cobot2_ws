"""호출어 대화의 응답·명령·무시·시간 초과를 검사한다."""
import pytest

from assistant_ai.voice import Dialog


@pytest.fixture
def dialog():
    """'다 풀었어요'와 '준비해 줘'만 명령으로 아는 대화 객체를 반환한다."""
    return Dialog('선생님', 5.0, lambda text: '풀었' in text or '준비' in text)


@pytest.mark.parametrize('text,expected', [
    ('선생님', ('called', None)), ('선생님!', ('called', None)),
    ('선생님, 선생님.', ('called', None)),
    ('선생님 다 풀었어요', (None, '다 풀었어요')),
    ('선생님이 그러셨어', (None, None)), ('선생님이 준비하래', (None, None)),
    ('선생님 안녕하세요', (None, None)), ('우리 선생님', (None, None)),
    ('다 풀었어요', (None, None)), ('', (None, None))])
def test_waiting(dialog, text, expected):
    """호출어를 기다릴 때의 반응을 확인한다."""
    assert dialog.hear(text) == expected


def test_command_after_call(dialog):
    """부른 뒤에는 호출어 없이 명령을 받고, 처리한 뒤 다시 호출어를 기다린다."""
    dialog.hear('선생님')
    dialog.start_timer(0)
    assert dialog.hear('다 풀었어요') == (None, '다 풀었어요')
    assert dialog.hear('다 풀었어요') == (None, None)


def test_unknown_twice(dialog):
    """모르는 말은 한 번 되묻고, 또 모르면 대기로 돌아간다."""
    dialog.hear('선생님')
    assert dialog.hear('배고파') == ('retry', None)
    assert dialog.hear('배고파') == ('standby', None)
    assert dialog.hear('배고파') == (None, None)


def test_timeout(dialog):
    """5초 동안 말이 없으면 한 번만 알리고, 말하는 중에는 끊지 않는다."""
    assert dialog.check_timeout(100, False) is None
    dialog.hear('선생님')
    dialog.start_timer(10)
    assert dialog.check_timeout(14.9, False) is None
    assert dialog.check_timeout(15.1, True) is None
    assert dialog.check_timeout(15.1, False) == 'standby'
    assert dialog.check_timeout(15.2, False) is None


def test_busy(dialog):
    """작업 중에는 명령을 받지 않고 잠시만요로 답한다."""
    assert dialog.hear('선생님', busy=True) == ('busy', None)
    assert dialog.hear('선생님 다 풀었어요', busy=True) == ('busy', None)
    assert dialog.hear('선생님이 그러셨어', busy=True) == (None, None)
    assert dialog.deadline is None


def test_answer(dialog):
    """질문에는 호출어 없이 답하고, 모르는 말은 질문마다 한 번만 되묻는다."""
    def choose(text):
        """'네'만 선택지로 인정한다."""
        return 'confirm' if text == '네' else None
    assert dialog.answer('배고파', 'p1', choose) == ('retry', None)
    assert dialog.answer('배고파', 'p1', choose) == (None, None)
    assert dialog.answer('선생님', 'p1', choose) == ('called', None)
    assert dialog.answer('선생님 다 풀었어요', 'p1', choose) == ('busy', None)
    assert dialog.answer('선생님, 네', 'p1', choose) == (None, 'confirm')
    assert dialog.answer('배고파', 'p2', choose) == ('retry', None)
    assert dialog.check_timeout(1e9, False) is None


@pytest.fixture
def guessing():
    """'필기'가 들어간 말을 펜 요청으로 짐작하는 대화 객체를 반환한다."""
    return Dialog('선생님', 5.0, lambda text: text == '지우개 주세요',
                  lambda text: ('펜 가져다드릴까요?', '펜 주세요') if '필기' in text else None,
                  lambda text: {'네': True, '아니요': False}.get(text))


@pytest.mark.parametrize('reply,expected', [
    ('네', (None, '펜 주세요')), ('아니요', ('retry', None)), ('음', ('retry', None)),
    ('지우개 주세요', (None, '지우개 주세요'))])
def test_guess(guessing, reply, expected):
    """짐작한 명령은 확인 질문에 긍정했을 때만 실행하는지 확인한다."""
    assert guessing.hear('선생님 필기할 것 좀요') == ('펜 가져다드릴까요?', None)
    guessing.start_timer(0)
    assert guessing.hear(reply) == expected
    assert guessing.hear('네')[1] is None


def test_guess_expires(guessing):
    """대답이 없거나 작업 중이 되거나 호출어가 없으면 짐작한 명령을 실행하지 않는다."""
    assert guessing.hear('필기할 것 좀요') == (None, None)
    guessing.hear('선생님 필기할 것 좀요')
    guessing.start_timer(0)
    assert guessing.check_timeout(6, False) == 'standby'
    assert guessing.hear('네') == (None, None)
    guessing.hear('선생님 필기할 것 좀요')
    assert guessing.hear('네', busy=True) == (None, None)
    assert guessing.hear('선생님, 네') == (None, None)
