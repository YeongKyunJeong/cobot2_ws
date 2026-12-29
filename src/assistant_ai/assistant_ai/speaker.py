"""문장을 Supertonic으로 합성하고 스피커로 재생한다.

설정은 sounds/sounds.yaml을 쓴다. 이 PC에서 합성하며 문장을 외부로 보내지 않는다.
"""
import time
import wave

import numpy as np

from . import speech  # noqa: F401  음성 라이브러리 경로를 먼저 추가한다


def add_echo(audio, rate, seconds, level):
    """합성 직후 호출한다. 음성(1차원)에 옅은 방 울림을 더해 반환한다. rate는 초당 표본 수다."""
    times = np.arange(int(rate * seconds)) / rate
    room = np.random.default_rng(0).normal(size=len(times)) * np.exp(-6.9 * times / seconds)
    room *= level / np.linalg.norm(room)
    size = len(audio) + len(room)
    echo = np.fft.irfft(np.fft.rfft(audio, size) * np.fft.rfft(room, size), size)
    echo[:len(audio)] += audio
    return (echo * min(1, 0.99 / np.abs(echo).max())).astype(np.float32)


def read_sound(path):
    """미리 만든 안내 음성 파일을 읽어 (소리 배열, 초당 표본 수)를 반환한다."""
    with wave.open(str(path)) as file:
        return np.frombuffer(file.readframes(file.getnframes()), np.int16), file.getframerate()


def trim_tail(audio, rate):
    """재생 직전에 호출한다. 들리지 않는 끝부분을 잘라 반환한다. 재생이 끝나야 마이크를 켤 수 있다."""
    level = np.abs(audio / (32768 if audio.dtype == np.int16 else 1))
    heard = np.flatnonzero(level > 0.003)  # 최대 크기의 0.3%. 말끝 울림보다 작다
    return audio[:heard[-1] + rate // 10] if len(heard) else audio[:0]


def play(audio, rate, stop=lambda: False):
    """소리를 스피커로 재생한다. 끝까지 재생하면 True, stop()이 참이 되어 멈추면 False를 반환한다."""
    import sounddevice as sd
    sd.play(trim_tail(audio, rate), rate)
    while sd.get_stream().active:
        if stop():
            sd.stop()
            return False
        time.sleep(0.05)
    sd.wait()
    return True


class Voice:
    """sounds.yaml의 목소리로 문장을 읽는 합성기."""

    def __init__(self, config, download=False):
        """합성 모델을 불러온다. download가 참이면 모델이 없을 때 내려받는다."""
        from supertonic import TTS
        self.config = config
        self.tts = TTS(auto_download=download)
        self.rate = self.tts.sample_rate
        self.style = self.tts.get_voice_style(voice_name=config['voice'])

    def say(self, text):
        """문장 하나를 합성해 소리 배열(1차원)을 반환한다. 초당 표본 수는 self.rate다."""
        audio, _ = self.tts.synthesize(
            text=text, voice_style=self.style, lang='ko', speed=self.config['speed'],
            total_steps=self.config['quality_steps'])
        return add_echo(audio.squeeze(), self.rate,
                        self.config['echo_seconds'], self.config['echo_level'])
