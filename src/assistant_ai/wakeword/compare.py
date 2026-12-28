#!/usr/bin/env python3
"""녹음한 음성으로 Vosk와 Whisper의 호출어 인식을 비교해 표로 출력한다.

입력: wakeword.yaml, config/ai.yaml, record.py로 만든 positive·similar 녹음.
출력: 화면. GPU를 사용한다. 파일을 저장하거나 음성을 외부로 보내지 않으며 ROS를 사용하지 않는다.
"""
import json
import sys
import time
import wave
from pathlib import Path

import numpy as np
import yaml

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path[:0] = [str(HERE.parent), str(ROOT / '.venv-voice')]
from assistant_ai.speech import load_model, split_speech, transcribe  # noqa: E402


def read(path):
    """녹음 파일 하나를 -1~1 범위의 배열로 읽어 반환한다."""
    with wave.open(str(path)) as file:
        return np.frombuffer(file.readframes(file.getnframes()), np.int16).astype(np.float32) / 32768


def with_silence(audio, rate):
    """실시간 조건을 흉내 낼 때 호출한다. 앞뒤에 아주 작은 잡음 1초씩을 붙여 반환한다."""
    noise = np.random.default_rng(0).normal(0, 0.0005, (2, rate)).astype(np.float32)
    return np.concatenate([noise[0], audio, noise[1]])


def vosk_methods(config, rate):
    """비교를 시작할 때 호출한다. Vosk 방식의 이름과 전사 함수를 dict로 반환한다."""
    from vosk import KaldiRecognizer, Model, SetLogLevel
    SetLogLevel(-1)
    model = Model(str(Path(config['vosk_model']).expanduser()))

    def run(audio, *words):
        """음성 하나를 받아쓴다. words가 있으면 그 단어들 안에서만 고른다."""
        recognizer = KaldiRecognizer(model, rate, *words)
        recognizer.AcceptWaveform((audio * 32767).astype(np.int16).tobytes())
        return json.loads(recognizer.FinalResult())['text']

    run(np.zeros(rate, np.float32))  # 첫 실행의 준비 시간을 빼고 잰다
    words = json.dumps(config['vosk_words'], ensure_ascii=False)
    return {'Vosk 소형, 자유': run, 'Vosk 소형, 단어 제한': lambda audio: run(audio, words)}


def whisper_methods(name, config, voice):
    """Whisper 모델마다 호출한다. 녹음 전체와 실시간 조건의 전사 함수를 dict로 반환한다."""
    model = load_model(name)
    rate, wake = voice['sample_rate'], voice['wake_word']
    transcribe(model, np.zeros(rate, np.float32), wake)  # 첫 실행의 준비 시간을 빼고 잰다

    def whole(audio, hint):
        """말소리 검출을 켜고 녹음 전체를 한 번에 받아쓴다."""
        segments, _ = model.transcribe(audio, language='ko', beam_size=5, hotwords=hint,
                                       condition_on_previous_text=False, vad_filter=True)
        return ''.join(segment.text for segment in segments)

    def live(audio, threshold):
        """live_test.py처럼 조금씩 들으며 말소리만 잘라 받아쓴다."""
        settings = {**voice, 'speech_threshold': threshold}
        block, buffer, texts = int(rate * voice['block_seconds']), audio[:0], []
        audio = with_silence(audio, rate)
        for start in range(0, len(audio), block):
            speech, buffer = split_speech(
                np.concatenate([buffer, audio[start:start + block]]), settings)
            if speech is not None:
                texts.append(transcribe(model, speech, wake))
        return ' / '.join(texts)

    methods = {f'Whisper {name}': lambda audio: whole(audio, None),
               f'Whisper {name} + 힌트': lambda audio: whole(audio, wake)}
    for value in config['speech_thresholds']:
        methods[f'Whisper {name} 실시간, 기준 {value}'] = lambda audio, value=value: live(audio, value)
    return methods


def main():
    """명령행 진입점. 방식마다 인식 개수·시간을 표로, 파일별 받아쓴 글을 그 아래에 출력한다."""
    config = yaml.safe_load((HERE / 'wakeword.yaml').read_text())
    voice = yaml.safe_load((HERE.parent / 'config/ai.yaml').read_text())['/**']['ros__parameters']
    data = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / config['data_dir']
    clips = {label: sorted((data / label).glob('*.wav')) for label in ('positive', 'similar')}
    if not all(clips.values()):
        sys.exit(f'{data}에 positive와 similar 녹음이 모두 있어야 합니다.')
    audio = {path: read(path) for paths in clips.values() for path in paths}
    print(f'| 방식 | "{voice["wake_word"]}" 인식 | 다른 말에 잘못 반응 | 평균 시간 |\n| --- | --- | --- | --- |')
    details = []
    loaders = [lambda: vosk_methods(config, voice['sample_rate'])]
    loaders += [lambda name=name: whisper_methods(name, config, voice)
                for name in config['whisper_models']]
    for load in loaders:
        for name, method in load().items():
            start = time.monotonic()
            texts = {path: method(sound).strip() for path, sound in audio.items()}
            seconds = (time.monotonic() - start) / len(audio)
            hits = [f'{sum(voice["wake_word"] in texts[p].replace(" ", "") for p in paths)}/{len(paths)}'
                    for paths in clips.values()]
            print(f'| {name} | {hits[0]} | {hits[1]} | {seconds:.2f}초 |', flush=True)
            details.append((name, texts))
    for name, texts in details:
        print(f'\n[{name}]')
        for path, text in texts.items():
            print(f'  {path.parent.name}/{path.name}  {text or "(없음)"}')


if __name__ == '__main__':
    main()
