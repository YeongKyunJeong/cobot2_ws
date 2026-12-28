#!/usr/bin/env python3
"""마이크에 말하면 Whisper가 알아들은 글자와 호출어 감지 여부를 보여 준다.

입력: 마이크, 같은 폴더의 wakeword.yaml, .venv-voice에 설치한 faster-whisper.
출력: 화면. GPU를 사용한다. 음성을 저장하거나 외부로 보내지 않으며 ROS를 사용하지 않는다.
"""
import ctypes
import os
import re
import sys
import time
from pathlib import Path

import numpy as np
import yaml

ROOT = Path(__file__).resolve().parents[3]
LIBRARIES = ROOT / '.venv-voice'
sys.path.insert(0, str(LIBRARIES))
os.environ['HF_HUB_OFFLINE'] = '1'  # 실행 중에는 네트워크를 쓰지 않는다


def load_model(name):
    """시작할 때 호출한다. GPU 라이브러리를 먼저 연 뒤 Whisper 모델을 반환한다."""
    for path in sorted(LIBRARIES.glob('nvidia/cu*/lib/*.so*')):
        ctypes.CDLL(str(path), mode=ctypes.RTLD_GLOBAL)
    from faster_whisper import WhisperModel
    return WhisperModel(name, device='cuda', compute_type='int8_float16')


def split_speech(audio, config):
    """소리가 쌓일 때마다 호출한다. (끝난 말소리 또는 None, 남길 소리)를 반환한다."""
    from faster_whisper.vad import VadOptions, get_speech_timestamps
    rate = config['sample_rate']
    silence, pad = config['end_silence_seconds'], config['speech_pad_seconds']
    spans = get_speech_timestamps(audio, VadOptions(
        threshold=config['speech_threshold'], min_silence_duration_ms=int(silence * 1000),
        speech_pad_ms=int(pad * 1000)), sampling_rate=rate)
    if not spans:
        return None, audio[-rate // 2:]  # 말의 첫머리가 잘리지 않게 0.5초를 남긴다
    end = spans[0]['end']
    if len(spans) > 1 or len(audio) - end >= (silence - pad) * rate:
        return audio[spans[0]['start']:end], audio[end:]
    if len(audio) >= config['max_seconds'] * rate:
        return audio[spans[0]['start']:], audio[:0]
    return None, audio


def transcribe(model, speech, wake_word):
    """끝난 말소리 한 마디를 받아 인식한 글자를 반환한다."""
    segments, _ = model.transcribe(speech, language='ko', beam_size=5, hotwords=wake_word,
                                   condition_on_previous_text=False)
    return ''.join(segment.text for segment in segments).strip()


def judge(text, wake_word):
    """인식한 글자를 판정한다. 호출어만이면 ★, 문장에 포함되면 ☆, 없으면 빈칸을 반환한다."""
    rest = re.sub(r'[\W_]', '', text)
    if wake_word not in rest:
        return ' '
    return '☆' if rest.replace(wake_word, '') else '★'


def main():
    """명령행 진입점. Ctrl+C까지 듣고 결과를 출력하며 끝날 때 ★ 횟수를 보여 준다."""
    import sounddevice as sd
    config = yaml.safe_load(Path(__file__).with_name('wakeword.yaml').read_text())
    print('모델을 불러오는 중...')
    model = load_model(config['model'])
    transcribe(model, np.zeros(config['sample_rate'], np.float32), config['wake_word'])
    block = int(config['sample_rate'] * config['block_seconds'])
    audio = np.zeros(0, np.float32)
    begin, wakes = time.time(), 0
    print('말해 보세요. ★ 깨어남 · ☆ 문장 속 호출어(깨어나지 않음) · 끝내기 Ctrl+C')
    try:
        with sd.InputStream(samplerate=config['sample_rate'], channels=1, dtype='float32',
                            blocksize=block, device=config['device']) as stream:
            while True:
                data, overflowed = stream.read(block)
                if overflowed:
                    print('소리 일부를 놓쳤습니다.')
                speech, audio = split_speech(np.concatenate([audio, data[:, 0]]), config)
                if speech is None:
                    continue
                start = time.time()
                text = transcribe(model, speech, config['wake_word'])
                mark = judge(text, config['wake_word'])
                wakes += mark == '★'
                print(f'{mark} {text}  (인식 {time.time() - start:.2f}초)', flush=True)
    except KeyboardInterrupt:
        print(f'\n종료 · {(time.time() - begin) / 60:.1f}분 동안 ★ {wakes}번')


if __name__ == '__main__':
    main()
