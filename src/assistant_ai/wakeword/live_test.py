#!/usr/bin/env python3
"""마이크에 말하면 Vosk가 알아들은 글자와 호출어 감지 여부를 바로 보여 준다.

입력: 마이크, 같은 폴더의 wakeword.yaml, .venv-voice에 설치한 Vosk.
출력: 화면. 음성을 저장하거나 외부로 보내지 않으며 ROS를 사용하지 않는다.
"""
import json
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / '.venv-voice'))
from vosk import KaldiRecognizer, Model, SetLogLevel  # noqa: E402


def make_recognizers(config):
    """시작할 때 호출한다. 자유 받아쓰기와 단어 제한 방식의 인식기를 dict로 반환한다."""
    SetLogLevel(-1)
    model = Model(str(Path(config['model_dir']).expanduser()))
    words = json.dumps([config['wake_word'], *config['similar_words']], ensure_ascii=False)
    return {'자유': KaldiRecognizer(model, config['sample_rate']),
            '제한': KaldiRecognizer(model, config['sample_rate'], words)}


def feed(recognizers, data, wake_word):
    """소리 조각마다 호출한다. 한 마디가 끝난 방식의 결과 문장 목록을 반환한다."""
    lines = []
    for name, recognizer in recognizers.items():
        if recognizer.AcceptWaveform(data):
            text = json.loads(recognizer.Result())['text']
            if text:
                mark = '★ 감지' if wake_word in text.replace(' ', '') else '      '
                lines.append(f'{mark} [{name}] {text}')
    return lines


def main():
    """명령행 진입점. Ctrl+C까지 마이크 소리를 인식해 출력한다."""
    import sounddevice as sd
    config = yaml.safe_load(Path(__file__).with_name('wakeword.yaml').read_text())
    recognizers = make_recognizers(config)
    block = int(config['sample_rate'] * config['block_seconds'])
    print(f'"{config["wake_word"]}"과 다른 말을 해 보세요. 말한 뒤 잠깐 쉬면 결과가 나옵니다. 끝내기 Ctrl+C')
    try:
        with sd.RawInputStream(samplerate=config['sample_rate'], channels=1, dtype='int16',
                               blocksize=block, device=config['device']) as stream:
            while True:
                data, overflowed = stream.read(block)
                if overflowed:
                    print('소리 일부를 놓쳤습니다.')
                for line in feed(recognizers, bytes(data), config['wake_word']):
                    print(line, flush=True)
    except KeyboardInterrupt:
        print('\n종료')


if __name__ == '__main__':
    main()
