#!/usr/bin/env python3
"""호출어 대화를 마이크와 스피커로 시험한다. 명령은 화면에 표시만 하고 로봇에 보내지 않는다.

입력: 마이크, config/ai.yaml, sounds/*.wav. 출력: 화면과 스피커.
GPU를 사용한다. 음성을 저장하거나 외부로 보내지 않으며 ROS를 사용하지 않는다.
"""
import argparse
import sys
import time
from pathlib import Path

import numpy as np
import yaml

PACKAGE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PACKAGE))
from assistant_ai.intent import KEYWORDS, interpret  # noqa: E402
from assistant_ai.speaker import play, read_sound  # noqa: E402
from assistant_ai.speech import load_model, split_speech, transcribe  # noqa: E402
from assistant_ai.voice import Dialog  # noqa: E402


def main():
    """명령행 진입점. Ctrl+C까지 듣고 대답한다."""
    import sounddevice as sd
    parser = argparse.ArgumentParser(description='호출어 대화 시험')
    parser.add_argument('--busy', action='store_true', help='로봇이 작업 중인 상황을 시험')
    busy = parser.parse_args().busy
    config = yaml.safe_load((PACKAGE / 'config/ai.yaml').read_text())['/**']['ros__parameters']
    keywords = {key: config[f'{key.lower()}_keywords'] for key in KEYWORDS}
    phrases = yaml.safe_load((PACKAGE / 'sounds/sounds.yaml').read_text())['phrases']
    dialog = Dialog(config['wake_word'], config['listen_seconds'],
                    lambda text: interpret(text, keywords)[0] != 'UNKNOWN')
    print('모델을 불러오는 중...')
    model = load_model(config['whisper_model'])
    empty = np.zeros(0, np.float32)
    transcribe(model, np.zeros(config['sample_rate'], np.float32), config['wake_word'])
    block = int(config['sample_rate'] * config['block_seconds'])
    stream = sd.InputStream(samplerate=config['sample_rate'], channels=1, dtype='float32',
                            blocksize=block, device=config['microphone'] or None)
    print(f'"{config["wake_word"]}"이라고 불러 보세요. 끝내기 Ctrl+C')
    audio = empty
    stream.start()
    try:
        while True:
            speech, audio = split_speech(np.concatenate([audio, stream.read(block)[0][:, 0]]),
                                         config)
            if speech is None:
                sound = dialog.check_timeout(time.monotonic(),
                                             len(audio) > config['sample_rate'] // 2)
            else:
                hint = config['wake_word'] if dialog.deadline is None else None
                text = transcribe(model, speech, hint)
                sound, command = dialog.hear(text, busy)
                print(f'들은 말  {text}')
                if command:
                    intent, _, number, items = interpret(command, keywords)
                    print('  ▶ 명령 ', ' '.join([intent, number and f'{number}번', *items]))
            if sound:
                stream.stop()  # 로봇의 목소리를 듣지 않게 한다
                print(f'  로봇  {phrases[sound]}')
                play(*read_sound(PACKAGE / 'sounds' / f'{sound}.wav'))
                audio = empty
                stream.start()
                dialog.start_timer(time.monotonic())
    except KeyboardInterrupt:
        print('\n종료')
    finally:
        stream.close()


if __name__ == '__main__':
    main()
