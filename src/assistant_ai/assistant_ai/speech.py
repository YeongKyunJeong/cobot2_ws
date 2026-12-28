"""마이크 소리에서 말소리 구간을 찾아 Whisper로 글자로 바꾼다.

requirements-voice.txt의 라이브러리와 GPU를 사용한다. 음성을 저장하거나 외부로 보내지 않는다.
"""
import ctypes
import os
import sys
from pathlib import Path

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


def transcribe(model, speech, hint):
    """끝난 말소리 한 마디를 글자로 바꿔 반환한다. hint는 잘 알아들어야 할 단어다."""
    segments, _ = model.transcribe(speech, language='ko', beam_size=5, hotwords=hint,
                                   condition_on_previous_text=False)
    return ''.join(segment.text for segment in segments).strip()
