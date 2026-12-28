#!/usr/bin/env python3
"""호출어 "선생님" 학습용 음성을 녹음한다.

입력: 마이크, 같은 폴더의 wakeword.yaml.
출력: <저장소>/<data_dir>/<종류>/s<회차>_<번호>.wav (모노 16비트).
마이크를 사용하고 파일을 만들거나 지운다. ROS와 네트워크는 사용하지 않는다.
"""
import argparse
import time
import wave
from pathlib import Path

import numpy as np
import yaml

ROOT = Path(__file__).resolve().parents[3]
GUIDE = {'positive': '"선생님"을 한 번 말하세요.',
         'similar': '비슷한 말(선생, 선수님, 손님, 생선, 고객님 등)을 한 번 말하세요.',
         'noise': '"선생님"을 뺀 대화나 주변 소리를 이어서 녹음합니다.'}


def next_path(folder, session):
    """저장 직전에 호출한다. 해당 회차의 마지막 번호 다음 파일 경로를 반환한다."""
    numbers = [int(p.stem.split('_')[1]) for p in folder.glob(f's{session}_*.wav')]
    return folder / f's{session}_{max(numbers, default=0) + 1:04d}.wav'


def save(path, audio, rate):
    """int16 모노 배열을 WAV 파일로 쓴다. 반환값은 없다."""
    with wave.open(str(path), 'wb') as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(rate)
        file.writeframes(audio.tobytes())


def level(audio, config):
    """저장 뒤 화면에 보여 줄 최대 음량과 경고 문구를 반환한다."""
    peak = np.abs(audio.astype(np.int32)).max() / 32768
    warning = ''
    if peak < config['quiet_peak']:
        warning = ' · 소리가 너무 작습니다'
    elif peak >= config['clip_peak']:
        warning = ' · 소리가 깨졌을 수 있습니다'
    return f'최대 음량 {peak:.0%}{warning}'


def record(config):
    """마이크로 clip_seconds만큼 녹음해 int16 모노 배열을 반환한다."""
    import sounddevice as sd
    audio = sd.rec(int(config['sample_rate'] * config['clip_seconds']),
                   samplerate=config['sample_rate'], channels=1, dtype='int16',
                   device=config['device'])
    sd.wait()
    return audio


def run(label, session, folder, config):
    """main에서 호출한다. q 또는 Ctrl+C까지 녹음과 삭제를 반복한다."""
    last = None
    while True:
        if label != 'noise':
            command = input('\nEnter 녹음 · d 방금 것 삭제 · q 종료 > ').strip().lower()
            if command == 'q':
                return
            if command == 'd':
                if last:
                    last.unlink()
                    print(f'삭제 {last.name}')
                    last = None
                else:
                    print('삭제할 녹음이 없습니다.')
                continue
            if command:
                continue
            time.sleep(0.2)  # Enter 키 소리가 녹음에 들어가지 않게 한다
            print('● 녹음 중')
        audio = record(config)
        last = next_path(folder, session)
        save(last, audio, config['sample_rate'])
        count = len(list(folder.glob(f's{session}_*.wav')))
        print(f'저장 {last.name} · {level(audio, config)} · 이번 회차 {count}개')


def main():
    """명령행 진입점. 종류와 회차를 받아 녹음하고 종료할 때 종류별 개수를 출력한다."""
    parser = argparse.ArgumentParser(description='호출어 학습용 음성 녹음')
    parser.add_argument('label', choices=GUIDE, help='녹음 종류')
    parser.add_argument('session', type=int, help='회차. 1은 학습용, 2는 평가용')
    args = parser.parse_args()
    config = yaml.safe_load(Path(__file__).with_name('wakeword.yaml').read_text())
    data = ROOT / config['data_dir']
    folder = data / args.label
    folder.mkdir(parents=True, exist_ok=True)
    print(f'{GUIDE[args.label]}\n저장 위치: {folder}')
    try:
        run(args.label, args.session, folder, config)
    except (KeyboardInterrupt, EOFError):
        print()
    print('종료 ·', ', '.join(f'{name} {len(list((data / name).glob("*.wav")))}개'
                            for name in GUIDE))


if __name__ == '__main__':
    main()
