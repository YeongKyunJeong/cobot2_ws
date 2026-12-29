"""마이크 소리에서 말소리 구간을 찾아 Whisper로 글자로 바꾼다.

requirements-voice.txt의 라이브러리와 GPU를 사용한다. 음성을 저장하거나 외부로 보내지 않는다.
"""
import ctypes
import os
import re
import sys
from pathlib import Path

import numpy as np

LIBRARIES = Path(__file__).resolve().parents[3] / '.venv-voice'  # 도커에서는 없어도 된다
if LIBRARIES.is_dir():
    sys.path.insert(0, str(LIBRARIES))


def load_model(name):
    """시작할 때 호출한다. GPU 라이브러리를 먼저 연 뒤 Whisper 모델을 반환한다."""
    import nvidia
    os.environ['HF_HUB_OFFLINE'] = '1'  # 실행 중에는 네트워크를 쓰지 않는다
    for folder in nvidia.__path__:
        for path in sorted(Path(folder).glob('cu*/lib/*.so*')):
            ctypes.CDLL(str(path), mode=ctypes.RTLD_GLOBAL)
    from faster_whisper import WhisperModel
    return WhisperModel(name, device='cuda', compute_type='int8_float16')


def split_speech(audio, config):
    """소리가 쌓일 때마다 호출한다. (끝난 말소리 또는 None, 남길 소리)를 반환한다.

    말소리가 없으면 0.5초만 남기므로, 남은 소리가 그보다 길면 아직 말하는 중이다.
    """
    from faster_whisper.vad import VadOptions, get_speech_timestamps
    rate = config['sample_rate']
    silence, pad = config['end_silence_seconds'], config['speech_pad_seconds']
    spans = get_speech_timestamps(audio, VadOptions(
        threshold=config['speech_threshold'], min_silence_duration_ms=int(silence * 1000),
        speech_pad_ms=int(pad * 1000)), sampling_rate=rate)
    if not spans:
        return None, audio[-rate // 2:]
    end = spans[0]['end']
    if len(spans) > 1 or len(audio) - end >= (silence - pad) * rate:
        return audio[spans[0]['start']:end], audio[end:]
    if len(audio) >= config['max_seconds'] * rate:
        return audio[spans[0]['start']:], audio[:0]
    return None, audio


def loudness(speech):
    """말소리 한 마디의 평균 크기를 dB로 반환한다. 0이 마이크가 담을 수 있는 최대 크기다."""
    return 20 * np.log10(np.sqrt(np.mean(np.square(speech))) + 1e-9)


def transcribe(model, speech, hint, config=None, note=lambda text, sure: None):
    """끝난 말소리 한 마디를 글자로 바꿔 반환한다. hint는 잘 알아들어야 할 단어다.

    Whisper가 말 대신 hint의 단어들을 베껴 쓴 것 같으면 hint 없이 다시 받아쓴다.
    config를 주면 작고 확신도 낮은 소리는 말이 아닌 것으로 보고 빈 문자열을 반환한다.
    멀리서 부를 수 있으므로 호출어는 작아도 남긴다.
    note는 거르기 전의 글자와 확신(0에 가까울수록 확실)을 받는 함수다. 인식 과정을 살펴볼 때 쓴다.
    """
    segments = list(model.transcribe(speech, language='ko', beam_size=5, hotwords=hint,
                                     condition_on_previous_text=False)[0])
    text = ''.join(segment.text for segment in segments).strip()
    sure = min((segment.avg_logprob for segment in segments), default=0.0)
    note(text, sure)
    if (config and segments and config['wake_word'] not in text
            and loudness(speech) < config['quiet_db']
            and sure < config['quiet_logprob']):
        return ''
    words = set(re.findall(r'\w+', text))
    if hint and len(words) > 1 and words <= set(hint.split()):
        return transcribe(model, speech, None, config, note)
    return re.sub(r'\b(\w+)(?:[\s,.!?]+\1\b)+', r'\1', text)  # 같은 말을 되풀이해 적으면 하나만 남긴다
