#!/usr/bin/env python3
"""sounds.yaml의 문구를 Supertonic으로 합성해 같은 폴더에 WAV로 저장한다.

입력: sounds.yaml. 출력: <이름>.wav (기존 파일을 덮어쓴다).
이 PC에서 합성하며 문구를 외부로 보내지 않는다. 모델이 없으면 처음 한 번 내려받는다.
"""
import sys
from pathlib import Path

import numpy as np
import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from assistant_ai.speaker import Voice  # noqa: E402


def main():
    """명령행 진입점. 이름을 주면 그 문구만, 없으면 모든 문구를 합성해 파일로 쓰고 길이를 출력한다."""
    config = yaml.safe_load((HERE / 'sounds.yaml').read_text())
    voice = Voice(config, download=True)
    for name in sys.argv[1:] or config['phrases']:
        np.random.seed(config['seeds'][name])  # 다시 만들어도 같은 음성이 나온다
        audio = voice.say(config['phrases'][name])
        voice.tts.save_audio(audio[None], str(HERE / f'{name}.wav'))
        print(f'{name}.wav · {len(audio) / voice.rate:.1f}초 · {config["phrases"][name]}')


if __name__ == '__main__':
    main()
