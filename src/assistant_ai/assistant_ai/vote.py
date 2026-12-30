"""같은 문제를 찍은 사진 중 선명한 것을 고르고, 읽은 글을 비교해 하나로 정한다. ROS와 OCR 모델을 직접 부르지 않는다."""
import re
from collections import Counter, namedtuple

import cv2
import numpy as np

# image는 자른 문제 사진, digit은 번호 글자의 높이, wide는 번호의 폭(픽셀), sharp는 식의 선명도, name은 사진 이름
Shot = namedtuple('Shot', 'image digit wide sharp name')
SYMBOLS = {'²': '^2', '³': '^3', '−': '-', '–': '-', r'\div': '÷', r'\times': '×', r'\{': '(', r'\}': ')', '[': '(', ']': ')'}


def make_shot(problem, cut, name):
    """자른 문제 하나의 선명도를 재어 Shot을 반환한다. problem과 cut은 cut_problems의 결과다.

    번호 옆 한 줄에서 글씨 경계가 얼마나 급하게 바뀌는지를 글씨의 진하기로 나눈다. 그늘에서 찍혀도 비교할 수 있다.
    """
    left, top, right, bottom = problem.mark
    digit = bottom - top
    gray = cv2.cvtColor(cut, cv2.COLOR_BGR2GRAY).astype(np.float32)
    row, start = top - problem.box[1], right - problem.box[0] + 3
    line = gray[max(int(row - 0.2 * digit), 0):int(row + 1.2 * digit), start:start + int(16 * digit)]
    if not line.size:
        return Shot(cut, digit, right - left, 0.0, name)
    dark = max(float(np.percentile(line, 95) - np.percentile(line, 1)), 1.0)
    return Shot(cut, digit, right - left, 100 * float(cv2.Laplacian(line, cv2.CV_32F).std()) / dark, name)


def pick_shots(shots, config):
    """같은 문제의 Shot 목록에서 읽을 것을 선명한 순서로 반환한다. 옆에서 찍혀 폭이 눌린 사진은 뺀다."""
    widest = max(shot.wide for shot in shots)
    kept = [shot for shot in shots if shot.wide >= config['min_wide'] * widest]
    return sorted(kept, key=lambda shot: -shot.sharp)


def tidy(text, number):
    """문제 하나를 읽은 글에서 문제 번호, 안내문, 답 쓰는 칸을 지우고 표기를 통일한다. 예: '(-9/20)÷(-6)^2'."""
    text = re.sub(r'\\(?:left|right|quad|underline|text|[Bb]igg?[lr]?)(?![a-zA-Z])|\\[,;! ()\[\]]|\$|_{2,}', '', text)
    lines = [line.strip() for line in text.strip().split('\n')]
    mark = rf'{number:02}(?!\s*[~-]\s*\d\d\s*\])[.\s]*'  # "[05~08]"의 05는 번호가 아니다
    first = next((index for index, line in enumerate(lines) if re.match(mark, line)), 0)
    # 다음 문제들의 안내([05~08] …), 페이지 끝의 점수 칸과 쪽 번호(80 Ⅱ. …)부터는 이 문제가 아니다
    last = next((index for index in range(first + 1, len(lines)) if re.match(
        r'\[?\s*\d\d\s*[~-]\s*\d\d\s*\]|맞힌|\d+[\s{]*[ⅠⅡⅢⅣI]+\.', lines[index])), len(lines))
    text = re.sub(rf'^{mark}', '', '\n'.join(lines[first:last]))
    for symbol, plain in SYMBOLS.items():
        text = text.replace(symbol, plain)
    text = re.sub(r'\\[dt]?frac\{\s*(\d+)\s*\}\{\s*(\d+)\s*\}(\s*[a-z(])', r'(\1/\2)\3', text)
    text = re.sub(r'\\[dt]?frac\{\s*(\d+)\s*\}\{\s*(\d+)\s*\}', r'\1/\2', text)
    text = re.sub(r'\\[dt]?frac\{([^{}]*)\}\{([^{}]*)\}', r'(\1)/\2', text)
    text = re.sub(r'\^\s*\{\s*(\w+)\s*\}', r'^\1', text).replace('{', '(').replace('}', ')')
    return re.sub(r' +', ' ', re.sub(r'\(\s*\)|(?<=[^가-힣,.?]) (?=[^가-힣])', '', text)).strip()


def vote(texts):
    """tidy한 글 목록을 비교해 절반 넘는 사진이 뒷받침하는 글을 반환한다. 두 장보다 적거나 정할 수 없으면 None이다.

    띄어쓰기는 비교하지 않는다. 세 장이 모두 다르면 글자 자리마다 투표한다. 한 장씩 서로 다른 글자를 틀렸을 때 고친다.
    """
    keys = [re.sub(r'\s', '', text) for text in texts]
    if len(keys) < 2:
        return None
    key, count = Counter(keys).most_common(1)[0]
    if count > len(keys) / 2:
        return texts[keys.index(key)]
    if len(set(map(len, keys))) > 1:
        return None
    letters = [Counter(place).most_common(1)[0] for place in zip(*keys)]
    return ''.join(letter for letter, _ in letters) if all(count > len(keys) / 2 for _, count in letters) else None


def read_shots(shots, number, read, config):
    """같은 문제의 Shot 목록을 읽어 (글, 이유)를 반환한다. 믿을 수 있으면 이유가 빈 글이고, 아니면 다시 확인할 이유다.

    read는 (사진, 번호 글자의 높이)를 받아 글을 돌려주는 함수다. 온전히 읽지 못했으면 빈 글을 돌려주며 투표에서 뺀다.
    결과가 갈리면 다음으로 선명한 사진을 두 장씩 max_photos까지 더 읽는다.
    작은 지수는 흐리면 여러 장이 똑같이 틀리므로 투표로 거를 수 없다. 그래서 지수가 있으면 선명도도 본다.
    """
    picked, texts, text = pick_shots(shots, config)[:config['max_photos']], [], None
    for index, shot in enumerate(picked):
        texts += filter(None, [tidy(read(shot.image, shot.digit), number)])
        enough = index + 1 >= config['read_photos'] and (index + 1 - config['read_photos']) % 2 == 0
        if (enough or shot is picked[-1]) and (text := vote(texts)) is not None:
            break
    if text is None:
        return max(texts, key=texts.count, default=''), '사진마다 다르게 읽힘' if len(texts) > 1 else '읽은 사진이 모자람'
    if text.count('(') != text.count(')'):
        return text, '괄호 짝이 안 맞음'
    if '^' in text and picked[1].sharp < config['min_power_sharp']:
        return text, '지수가 흐림'
    return text, ''
