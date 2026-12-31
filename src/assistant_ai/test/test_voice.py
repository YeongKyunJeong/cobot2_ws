"""호출어 대화의 응답·명령·무시·시간 초과를 검사한다."""
from types import SimpleNamespace

import numpy as np
import pytest
from test_logic import KEYWORDS

from assistant_ai.intent import ask_tidy, find_tidy, interpret
from assistant_ai.speaker import Ahead, Voice, measure_tail, trim_tail
from assistant_ai.speech import transcribe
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


@pytest.mark.parametrize('text,expected', [
    ('선생님 준비해 줘 선생님', (None, '준비해 줘')), ('선생님, 준비해 줘 감사합니다.', (None, '준비해 줘')),
    ('선생님 준비해 줘 한글자막 by 한글자막', (None, '준비해 줘')), ('선생님 선생님', ('called', None)),
    ('감사합니다.', (None, None)), ('선생님, 감사합니다.', ('called', None))])
def test_phantom_tail(text, expected):
    """Whisper가 말끝에 지어낸 말을 지우고, 지어낸 말만 있으면 무시하는지 확인한다."""
    phantoms = ['(?:시청해 ?주셔서 )?감사합니다', '고맙습니다', '한글 ?자막.*']
    assert Dialog('선생님', 5.0, lambda text: '준비' in text, phantoms=phantoms).hear(text) == expected


def test_phantom_while_listening():
    """명령을 기다리는 동안 지어낸 말이 들려도 되묻지 않고 계속 기다리는지 확인한다."""
    talk = Dialog('선생님', 5.0, lambda text: False, phantoms=['감사합니다'])
    assert talk.hear('선생님')[0] == 'called'
    assert talk.hear('감사합니다.') == (None, None) and talk.deadline is not None


def test_hint():
    """부르기, 명령, 네/아니요를 기다릴 때 서로 다른 힌트를 쓰는지 확인한다."""
    talk = Dialog('선생님', 5.0, lambda text: False, lambda text: ('펜 드릴까요?', '펜 주세요'))
    assert talk.hint('call', 'listen') == 'call'
    talk.hear('선생님')
    assert talk.hint('call', 'listen') == 'listen'
    talk.hear('쓸 게 없어')
    assert talk.hint('call', 'listen') is None


def test_trim_tail():
    """들리는 소리는 남기고 끝의 무음만 0.1초 남기고 자르는지 확인한다."""
    sound = np.r_[np.full(1000, 9000), np.zeros(9000)].astype(np.int16)
    assert len(trim_tail(sound, 1000)) == 1099
    assert len(trim_tail(sound / 32768, 1000)) == 1099 and len(trim_tail(sound[2000:], 1000)) == 0


@pytest.mark.parametrize('first,expected', [
    ('수학책 펜 지우개', '다시 들음'), ('수학책, 펜.', '다시 들음'), ('펜', '펜'),
    ('수학책이랑 펜 주세요', '수학책이랑 펜 주세요')])
def test_hint_echo(first, expected):
    """힌트의 단어들만 베낀 글이면 힌트 없이 다시 받아쓰는지 확인한다."""
    def fake(speech, hotwords, **options):
        """힌트가 있으면 first를, 없으면 다른 글을 돌려주는 가짜 모델이다."""
        return [SimpleNamespace(text=first if hotwords else '다시 들음', avg_logprob=-0.3)], None
    assert transcribe(SimpleNamespace(transcribe=fake), None, '수학책 펜 지우개') == expected


@pytest.mark.parametrize('level,logprob,expected', [
    (0.001, -1.0, ''), (0.001, -0.3, '펜 주세요'), (0.1, -1.0, '펜 주세요')])
def test_quiet_sound(level, logprob, expected):
    """작고 확신도 낮은 소리만 무시하는지 확인한다."""
    model = SimpleNamespace(transcribe=lambda *_, **__: (
        [SimpleNamespace(text='펜 주세요', avg_logprob=logprob)], None))
    config = {'quiet_db': -34.0, 'quiet_logprob': -0.6, 'wake_word': '선생님'}
    raw = []
    assert transcribe(model, np.full(100, level), None, config, lambda *heard: raw.append(heard)) == expected
    assert raw == [('펜 주세요', logprob)]  # 버린 말도 원인을 볼 수 있게 알려 준다
    config['wake_word'] = '펜'  # 호출어가 들어 있으면 작아도 남긴다
    assert transcribe(model, np.full(100, level), None, config) == '펜 주세요'


def test_repeated_words():
    """같은 말을 되풀이해 적으면 하나만 남기는지 확인한다."""
    model = SimpleNamespace(transcribe=lambda *_, **__: (
        [SimpleNamespace(text='선생님, 선생님, 선생님.', avg_logprob=-0.3)], None))
    assert transcribe(model, np.ones(100), None) == '선생님.'


@pytest.mark.parametrize('answers,expected', [
    (['3번'], [(None, '3번 힌트 주세요')]), (['펜 주세요'], [(None, '펜 주세요')]),
    (['한 번', '네'], [('1번 맞나요?', None), (None, '1번 힌트 주세요')]),
    (['몰라요', '4번이요'], [('number', None), (None, '4번 힌트 주세요')]),
    (['몰라요', '글쎄요'], [('number', None), ('standby', None)]), (['아니요'], [('standby', None)])])
def test_ask_number_dialog(answers, expected):
    """번호를 물은 뒤 대답에 따라 명령, 확인, 다시 묻기, 대기로 이어지는지 확인한다."""
    talk = Dialog('선생님', 5.0, lambda text: text == '펜 주세요',
                  lambda text: ('number', 'N번 힌트 주세요') if '힌트' in text else None,
                  lambda text: {'네': True, '아니요': False}.get(text))
    assert talk.hear('선생님, 힌트 주세요') == ('number', None)
    assert talk.hint('call', 'listen') is None
    assert [talk.hear(text) for text in answers] == expected


@pytest.mark.parametrize('answers,expected', [
    (['왼쪽이요'], [(None, '왼쪽 페이지 다 풀었어요')]), (['오른쪽'], [(None, '오른쪽 페이지 다 풀었어요')]),
    (['음', '왼쪽'], [('page', None), (None, '왼쪽 페이지 다 풀었어요')]),
    (['둘 다요', '글쎄요'], [('page', None), ('standby', None)]), (['아니요'], [('standby', None)]),
    (['펜 주세요'], [(None, '펜 주세요')])])
@pytest.mark.parametrize('first', [['선생님, 다 풀었어요'], ['선생님, 문제 다 했어요', '네']])
def test_ask_page_dialog(first, answers, expected):
    """바로 말했거나 LLM이 되물었거나 채점 전에 쪽을 묻고, 대답에 따라 이어지는지 확인한다."""
    talk = Dialog('선생님', 5.0, lambda text: text in ('펜 주세요', '다 풀었어요'),
                  lambda text: ('채점해 드릴까요?', '다 풀었어요') if '했어요' in text else None,
                  lambda text: {'네': True, '아니요': False}.get(text),
                  ask_more=lambda text: ('page', f'PAGE 페이지 {text}') if text == '다 풀었어요' else None)
    talk_first = [talk.hear(text) for text in first]
    assert talk_first[-1] == ('page', None)
    assert [talk.hear(text) for text in answers] == expected


@pytest.mark.parametrize('answers,expected', [
    (['펜이요'], [(None, '펜 정리해 주세요')]), (['볼펜이랑 지우개요.'], [(None, '볼펜이랑 지우개 정리해 주세요')]),
    (['둘 다요'], [(None, '다 정리해 주세요')]), (['다 정리해 주세요'], [(None, '다 정리해 주세요')]),
    (['지우개 정리해줘'], [(None, '지우개 정리해줘')]), (['음', '지우개'], [('tidy_items', None), (None, '지우개 정리해 주세요')]),
    (['칠판지우개', '펜 말고'], [('tidy_items', None), ('standby', None)]), (['아니요'], [('standby', None)])])
@pytest.mark.parametrize('first', ['선생님, 정리해 주세요', '선생님 정리해줘'])
def test_ask_tidy_dialog(first, answers, expected):
    """무엇을 정리할지 빠졌으면 묻고, 대답한 물건만 또는 모두 정리하는 명령으로 바꾸는지 실제 단어 목록으로 확인한다."""
    talk = Dialog('선생님', 5.0, lambda text: interpret(text, KEYWORDS)[0] != 'UNKNOWN',
                  agree=lambda text: False if '아니' in text else None, ask_more=lambda text: ask_tidy(text, KEYWORDS),
                  find_tidy=lambda text: find_tidy(text, KEYWORDS))
    assert talk.hear(first) == ('tidy_items', None)
    assert talk.hint('call', 'listen') == 'listen'  # 물건 이름을 기다린다
    assert [talk.hear(text) for text in answers] == expected
    intents = {'다 정리해 주세요': ('CLEANUP', []), '펜 정리해 주세요': ('RETURN', ['pen']), '지우개 정리해 주세요': ('RETURN', ['eraser']),
               '볼펜이랑 지우개 정리해 주세요': ('RETURN', ['pen', 'eraser'])}
    if expected[-1][1] in intents:
        assert interpret(expected[-1][1], KEYWORDS)[::3] == intents[expected[-1][1]]


@pytest.mark.parametrize('text', ['다 정리해 주세요', '다 정리해줘', '전부 정리해 줘', '모두 정리해 주세요', '펜 정리해 주세요', '펜 주세요'])
def test_no_ask_tidy(text):
    """무엇을 정리할지 말했으면 묻지 않는지 확인한다."""
    assert ask_tidy(text, KEYWORDS) is None


def test_ahead():
    """안내와 풀이를 한 번씩만 미리 만들고, 다른 문장은 바로 만들며, 새 풀이가 오면 바꾸는지 확인한다."""
    made = []
    ahead = Ahead(lambda text: made.append(text) or f'<{text}>')
    for _ in range(2):  # 같은 상태가 반복해서 온다
        ahead.prepare('안내\n풀이1\n풀이2')
    assert ahead.get('안내') == '<안내>' and ahead.get('풀이1\n풀이2\n') == '<풀이1\n풀이2>'
    assert made == ['안내', '풀이1\n풀이2']
    assert ahead.get('질문') == '<질문>'
    ahead.prepare('')
    assert not ahead.made


def make_sound(tail, rate=1000):
    """0.3초 동안 크게 울리다가 tail초에 걸쳐 고르게 잦아드는 소리를 만든다. tail이 0이면 뚝 끊긴다."""
    size = int(rate * tail)
    level = np.concatenate([np.ones(300), np.linspace(1, 0, size), np.zeros(50 if tail else 0)])
    return (level * np.sin(np.arange(len(level)))).astype(np.float32)


def test_measure_tail():
    """잦아드는 시간이 길수록 크고, 소리가 남은 채 끝나면 0인지 확인한다."""
    assert measure_tail(make_sound(0), 1000) == 0 < measure_tail(make_sound(0.1), 1000) < measure_tail(make_sound(0.4), 1000)
    assert measure_tail(np.zeros(500, np.float32), 1000) == measure_tail(np.zeros(0, np.float32), 1000) == 0


def test_tell():
    """문장마다 세 번씩 합성해 말끝이 가장 부드러운 것을 쓰고, 앞뒤의 조용한 시간을 잘라 정한 만큼만 쉬며, 마지막 문장은 '요~'로 끝내는지 확인한다."""
    voice, said = Voice.__new__(Voice), []
    voice.rate, voice.config = 1000, {'tries': 3, 'together': 1, 'pause_seconds': 0.3, 'echo_seconds': 0.05, 'echo_level': 0}

    def make(text):
        """세 번 가운데 두 번째의 말끝을 가장 길게 만든다. 앞뒤에는 조용한 시간이 0.5초씩 있다."""
        said.append(text)
        return np.concatenate([np.zeros(500), make_sound((0.2, 0.5, 0)[len(said) % 3 - 1]), np.zeros(500)]).astype(np.float32)

    voice.make = make
    audio = voice.tell('답은 영 점 오예요. 맞았어요!\n잘했어요.')
    assert said == [text for text in ('답은 영 점 오예요.', '맞았어요!', '잘했어요~') for _ in range(3)]
    assert abs(len(audio) - (3 * (100 + 800 + 100) + 2 * 300 + 50)) <= 40
