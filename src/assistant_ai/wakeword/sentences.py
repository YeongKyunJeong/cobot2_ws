#!/usr/bin/env python3
"""정해진 문장을 차례로 녹음하고, 음성 노드와 같은 방법으로 알아들어 정답과 비교한다.

입력: sentences.yaml, wakeword.yaml, config/ai.yaml, 마이크(record) 또는 녹음 파일(score).
출력: <저장소>/<data_dir>/s<회차>_<문장>.wav(record), 화면의 채점표(score).
score는 GPU를 사용한다. 음성을 외부로 보내지 않으며 LLM, ROS, 로봇을 사용하지 않는다.
"""
import argparse
import sys
import time
from pathlib import Path

import numpy as np
import yaml

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path[:0] = [str(HERE), str(HERE.parent)]
from assistant_ai.intent import KEYWORDS, choose, find_number, interpret  # noqa: E402
from assistant_ai.speech import load_model, split_speech, transcribe  # noqa: E402
from assistant_ai.voice import Dialog  # noqa: E402
from compare import read, with_silence  # noqa: E402
from record import level, record, save  # noqa: E402

GROUPS = ('commands', 'answers', 'numbers')


def record_all(clips, session, config):
    """record 명령에서 호출한다. 아직 녹음하지 않은 문장을 차례로 녹음한다. r은 방금 문장을 다시 한다."""
    waiting = [clip for clip in clips if not clip[0].exists()]
    print(f'{session}회차 · 남은 문장 {len(waiting)}개')
    index = 0
    while index < len(waiting):
        path, sentence, _, seconds = waiting[index]
        print(f'\n[{index + 1}/{len(waiting)}]  {sentence}')
        key = input('Enter 녹음 · r 앞 문장 다시 · q 종료 > ').strip().lower()
        if key == 'q':
            return
        if key == 'r':
            index = max(index - 1, 0)
        if key:
            continue
        time.sleep(0.2)  # Enter 키 소리가 녹음에 들어가지 않게 한다
        print(f'● 녹음 중 ({seconds:.0f}초)')
        audio = record({**config, 'clip_seconds': seconds})
        save(path, audio, config['sample_rate'])
        print(f'저장 · {level(audio, config)}')
        index += 1
    print('\n모두 녹음했습니다.')


def split_all(audio, voice):
    """녹음 하나를 실시간처럼 조금씩 넣어 말소리 구간 목록으로 나눈다."""
    rate = voice['sample_rate']
    block, buffer, found = int(rate * voice['block_seconds']), audio[:0], []
    audio = with_silence(audio, rate)
    for start in range(0, len(audio), block):
        speech, buffer = split_speech(np.concatenate([buffer, audio[start:start + block]]), voice)
        if speech is not None:
            found.append(speech)
    return found


def hear_command(speeches, listening, write, voice, keywords):
    """명령 문장 하나를 채점할 때 호출한다. (받아쓴 글, 알아들은 명령)을 반환한다.

    listening은 "네. 부르셨어요?" 뒤에 한 말인지다. 명령으로 받지 않으면 UNKNOWN이다.
    """
    dialog = Dialog(voice['wake_word'], voice['listen_seconds'],
                    lambda text: interpret(text, keywords)[0] != 'UNKNOWN',
                    phantoms=voice['phantoms'])
    if listening:
        dialog.wait('called')
    texts = []
    for speech in speeches:
        texts.append(write(speech, dialog.hint(voice['call_hint'], voice['listen_hint'])))
        _, command = dialog.hear(texts[-1])
        dialog.wait('retry') if listening else None  # 채점에서는 되물은 뒤에도 끝까지 듣는다
        if command:
            intent, _, number, items = interpret(command, keywords)
            return ' / '.join(texts), ' '.join(filter(None, [intent, number, *items]))
    return ' / '.join(texts), 'UNKNOWN'


def hear_answer(speeches, write, voice):
    """대답 하나를 채점할 때 호출한다. (받아쓴 글, 긍정 True·부정 False·모름 None)을 반환한다."""
    texts = [write(speech, None) for speech in speeches]
    found = [choose(text, [(True, '맞아요'), (False, '아니에요')],
                    voice['yes_words'], voice['no_words']) for text in texts]
    return ' / '.join(texts), next((answer for answer in found if answer is not None), None)


def hear_number(speeches, write):
    """번호 대답 하나를 채점할 때 호출한다. (받아쓴 글, 문항 번호)를 반환한다. 모르면 번호가 None이다."""
    texts = [write(speech, None) for speech in speeches]
    return ' / '.join(texts), next(filter(None, (find_number(text)[0] for text in texts)), None)


def judge(expected, actual):
    """정답과 결과를 비교해 '맞음', '못 알아들음', '잘못 알아들음' 중 하나를 반환한다."""
    if actual == expected:
        return '맞음'
    return '못 알아들음' if actual in ('UNKNOWN', None) else '잘못 알아들음'


def score(clips, voice, write):
    """score 명령에서 호출한다. 문장마다 결과를 출력하고 종류별 개수를 반환한다."""
    keywords = {key: voice[f'{key.lower()}_keywords'] for key in KEYWORDS}
    counts = {}
    print('| 결과 | 읽은 문장 | 받아쓴 글 | 알아들은 뜻 |\n| --- | --- | --- | --- |')
    for path, sentence, expected, _ in clips:
        if not path.exists():
            continue
        speeches = split_all(read(path), voice)
        if isinstance(expected, bool):
            text, actual = hear_answer(speeches, write, voice)
        elif expected.isdigit():
            text, actual = hear_number(speeches, write)
        else:
            text, actual = hear_command(speeches, not sentence.startswith(voice['wake_word']),
                                        write, voice, keywords)
        result = judge(expected, actual)
        counts[result] = counts.get(result, 0) + 1
        shown = {True: '긍정', False: '부정', None: '모름', 'UNKNOWN': '명령 아님'}.get(actual, actual)
        print(f'| {result} | {sentence} | {text or "(없음)"} | {shown} |', flush=True)
    return counts


def main():
    """명령행 진입점. record는 녹음을, score는 채점을 한다."""
    parser = argparse.ArgumentParser(description='문장 녹음과 정확도 측정')
    parser.add_argument('action', choices=('record', 'score'))
    parser.add_argument('session', type=int, help='회차. 말투나 사람을 바꿔 다시 녹음할 때 늘린다')
    args = parser.parse_args()
    config = yaml.safe_load((HERE / 'wakeword.yaml').read_text())
    lists = yaml.safe_load((HERE / 'sentences.yaml').read_text())
    folder = ROOT / lists['data_dir']
    folder.mkdir(parents=True, exist_ok=True)
    clips = [(folder / f's{args.session}_{sentence}.wav', sentence, expected, lists[group]['seconds'])
             for group in GROUPS for sentence, expected in lists[group]['sentences'].items()]
    if args.action == 'record':
        try:
            record_all(clips, args.session, config)
        except (KeyboardInterrupt, EOFError):
            print('\n종료 · 다시 실행하면 이어서 녹음합니다.')
        return
    if not any(clip[0].exists() for clip in clips):
        sys.exit(f'{args.session}회차 녹음이 없습니다.')
    voice = yaml.safe_load((HERE.parent / 'config/ai.yaml').read_text())['/**']['ros__parameters']
    model = load_model(voice['whisper_model'])
    counts = score(clips, voice, lambda speech, hint: transcribe(model, speech, hint, voice))
    print(f'\n전체 {sum(counts.values())}개 ·', ', '.join(f'{k} {v}개' for k, v in counts.items()))


if __name__ == '__main__':
    main()
