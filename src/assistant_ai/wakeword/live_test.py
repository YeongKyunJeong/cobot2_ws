#!/usr/bin/env python3
"""호출어 대화를 마이크와 스피커로 시험한다. 명령은 화면에 표시만 하고 로봇에 보내지 않는다.

입력: 마이크, config/ai.yaml, sounds/*.wav. 출력: 화면과 스피커.
GPU를 사용한다. 음성을 저장하거나 외부로 보내지 않으며 ROS를 사용하지 않는다.
--llm을 붙이면 호출어 뒤에 한 말을 규칙이 모를 때 받아쓴 글자를 OpenAI로 보낸다.
"""
import argparse
import sys
import time
from pathlib import Path

import numpy as np
import yaml

PACKAGE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PACKAGE))
from assistant_ai.clock import answer_time  # noqa: E402
from assistant_ai.intent import KEYWORDS, ask_number, ask_page, ask_tidy, choose, find_tidy, interpret  # noqa: E402
from assistant_ai.speaker import Voice, play, read_sound  # noqa: E402
from assistant_ai.speech import load_model, loudness, split_speech, transcribe  # noqa: E402
from assistant_ai.voice import Dialog  # noqa: E402


def main():
    """명령행 진입점. Ctrl+C까지 듣고 대답한다."""
    import sounddevice as sd
    parser = argparse.ArgumentParser(description='호출어 대화 시험')
    parser.add_argument('--busy', action='store_true', help='로봇이 작업 중인 상황을 시험')
    parser.add_argument('--llm', action='store_true', help='모르는 말을 GPT-4o로 추측해 되묻기')
    args = parser.parse_args()
    busy = args.busy
    config = yaml.safe_load((PACKAGE / 'config/ai.yaml').read_text())['/**']['ros__parameters']
    keywords = {key: config[f'{key.lower()}_keywords'] for key in KEYWORDS}
    sounds = yaml.safe_load((PACKAGE / 'sounds/sounds.yaml').read_text())
    phrases = sounds['phrases']
    guess = lambda text: None  # noqa: E731
    voice = Voice(sounds)
    if args.llm:
        from assistant_ai.llm import Guesser
        guess = Guesser(config['llm_model'], config['llm_timeout_seconds']).guess
    dialog = Dialog(config['wake_word'], config['listen_seconds'],
                    lambda text: interpret(text, keywords)[0] != 'UNKNOWN',
                    lambda text: ask_number(text, keywords) or guess(text),
                    lambda text: choose(text, [(True, '맞아요'), (False, '아니에요')],
                                        config['yes_words'], config['no_words']),
                    config['phantoms'], lambda text: ask_page(text, keywords) or ask_tidy(text, keywords),
                    lambda text: answer_time(text, config['time_sentences'], config['utc_offset_hours']),
                    lambda text: find_tidy(text, keywords))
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
                hint = dialog.hint(config['call_hint'], config['listen_hint'])
                text = transcribe(model, speech, hint, config)
                sound, command = dialog.hear(text, busy)
                print(f'들은 말  {text or "(작은 소리, 무시)"}  [{loudness(speech):.0f} dB]')
                if command:
                    intent, _, number, items = interpret(command, keywords)
                    print('  ▶ 명령 ', command, '→', intent, number and f'{number}번', *items)
            if sound:
                stream.stop()  # 로봇의 목소리를 듣지 않게 한다
                print(f'  로봇  {phrases.get(sound, sound)}')
                if sound in phrases:
                    play(*read_sound(PACKAGE / 'sounds' / f'{sound}.wav'))
                else:
                    play(voice.say(sound), voice.rate)
                audio = empty
                stream.start()
                dialog.start_timer(time.monotonic())
    except KeyboardInterrupt:
        print('\n종료')
    finally:
        stream.close()


if __name__ == '__main__':
    main()
