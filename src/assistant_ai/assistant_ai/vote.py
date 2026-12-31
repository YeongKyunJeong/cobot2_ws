"""같은 문제를 찍은 사진 중 선명한 것을 고르고, 읽은 글을 비교해 하나로 정한다. ROS와 OCR 모델을 직접 부르지 않는다."""
import re
from collections import Counter, namedtuple

import cv2
import numpy as np

from assistant_ai.answer import find_answer, find_work

# image는 자른 문제 사진, digit은 번호 글자의 높이, wide는 번호의 폭(픽셀), sharp는 식의 선명도, name은 사진 이름, notice는 번호 바로 위 사진(없으면 None)
Shot = namedtuple('Shot', 'image digit wide sharp name notice', defaults=[None])
# text는 인쇄된 문제, answer는 학생 답(''은 안 풂, None은 정할 수 없음), reason은 다시 확인할 이유(믿을 수 있으면 빈 글),
# pairs는 투표에 쓴 사진마다의 (문제, 답), works는 그 사진마다의 학생 풀이
Reading = namedtuple('Reading', 'text answer reason pairs works', defaults=[(), ()])
UNREAD = '답을 정하지 못함'  # 답은 못 정했지만 인쇄된 문제는 믿을 수 있을 때의 이유
SYMBOLS = {'²': '^2', '³': '^3', '−': '-', '–': '-', r'\div': '÷', r'\times': '×', r'\square': '□', r'\Box': '□', r'\{': '(', r'\}': ')', '[': '(', ']': ')', '（': '(', '）': ')'}


def make_shot(problem, cut, name, notice=None):
    """자른 문제 하나의 선명도를 재어 Shot을 반환한다. problem과 cut은 cut_problems, notice는 notice.cut_notice의 결과다.

    번호 옆 한 줄에서 글씨 경계가 얼마나 급하게 바뀌는지를 글씨의 진하기로 나눈다. 그늘에서 찍혀도 비교할 수 있다.
    """
    left, top, right, bottom = problem.mark
    digit = bottom - top
    gray = cv2.cvtColor(cut, cv2.COLOR_BGR2GRAY).astype(np.float32)
    row, start = top - problem.box[1], right - problem.box[0] + 3
    line = gray[max(int(row - 0.2 * digit), 0):int(row + 1.2 * digit), start:start + int(16 * digit)]
    if not line.size:
        return Shot(cut, digit, right - left, 0.0, name, notice)
    dark = max(float(np.percentile(line, 95) - np.percentile(line, 1)), 1.0)
    return Shot(cut, digit, right - left, 100 * float(cv2.Laplacian(line, cv2.CV_32F).std()) / dark, name, notice)


def pick_shots(shots, config):
    """같은 문제의 Shot 목록에서 읽을 것을 선명한 순서로 반환한다. 옆에서 찍혀 폭이 눌린 사진과 오른쪽이 잘린 사진은 뺀다.

    지운 자국을 번호로 읽으면 거기서 새 단이 시작된다고 보아 문제의 오른쪽을 잘라낸다. 그런 사진은 다른 사진보다 폭이 훨씬 좁다.
    """
    usual = float(np.median([shot.image.shape[1] for shot in shots]))
    kept = [shot for shot in shots if shot.image.shape[1] >= config['min_cut'] * usual]
    widest = max(shot.wide for shot in kept)
    kept = [shot for shot in kept if shot.wide >= config['min_wide'] * widest]
    return sorted(kept, key=lambda shot: -shot.sharp)


def tidy(text, number):
    """문제 하나를 읽은 글에서 문제 번호, 안내문, 답 쓰는 칸을 지우고 표기를 통일한다. 예: '(-9/20)÷(-6)^2'.

    식 뒤에 따로 적힌 수는 곱하기로 보이지 않게 띄우고 대괄호를 남긴다. 예: '3x+5=2 [-1]'.
    """
    text = re.sub(r'\\begin\{array\}(?:\{\w*\})?', '', text)
    text = re.sub(r'\\end\{array\}|\\\\', '\n', re.sub(r'\\underline\{([^{}]*)\}', r'\1', text))
    text = re.sub(r'\\(?:left|right|quad|underline|text|therefore|[Bb]igg?[lr]?)(?![a-zA-Z])|\\[,;! ()\[\]]|\$|_{2,}', '', text)
    lines = [line.strip() for line in text.strip().split('\n')]
    mark = rf'{number:02}(?!\s*[~-]\s*\d\d\s*\])[.\s]*'  # "[05~08]"의 05는 번호가 아니다
    first = next((index for index, line in enumerate(lines) if re.match(mark, line)), 0)
    # 다음 문제들의 안내([05~08] …), 페이지 끝의 점수 칸과 쪽 번호(80 Ⅱ. …)부터는 이 문제가 아니다
    last = next((index for index in range(first + 1, len(lines)) if re.match(
        r'\[?\s*\d\d\s*[~-]\s*\d\d\s*\]|맞.{0,2}\s*개수|\d+[\s{]*[ⅠⅡⅢⅣI]+\.', lines[index])), len(lines))
    text = re.sub(rf'^{mark}', '', '\n'.join(lines[first:last]))
    value = r'(?:[-+−–]?(?:[\d./]+|\\[dt]?frac\{\s*\d+\s*\}\{\s*\d+\s*\}))'
    text = re.sub(rf'(?<=[\w)}}])\s*\[\s*({value})\s*\](?!\s*\^)', ' \x01\\1\x02', text)
    for symbol, plain in SYMBOLS.items():
        text = text.replace(symbol, plain)
    text = text.replace('\x01', '[').replace('\x02', ']')
    text = re.sub(r'\^\s*\{\s*(\w+)\s*\}', r'^\1', text)
    # 분모가 6x나 x+y이면 '5/6x', '(x-y)/x+y'처럼 다른 식이 되지 않게 괄호로 묶는다
    text = re.sub(r'(\\[dt]?frac\{[^{}]*\})\{\s*(?=[^{}]*[a-z])(?!\w\^\d\s*\})([^{}]*[^{}\s][^{}]*[^{}\s])\s*\}', r'\1{(\2)}', text)
    text = re.sub(r'\\[dt]?frac\{\s*(\w+)\s*\}\{\s*(\w+)\s*\}(\s*[a-z(])', r'(\1/\2)\3', text)
    text = re.sub(r'\\[dt]?frac\{\s*(\w+)\s*\}\{\s*(\w+)\s*\}', r'\1/\2', text)
    text = re.sub(r'\\[dt]?frac\{\s*(\w+)\s*\}\{([^{}]*)\}', r'\1/\2', text)
    text = re.sub(r'\\[dt]?frac\{([^{}]*)\}\{([^{}]*)\}', r'(\1)/\2', text)
    text = text.replace('{', '(').replace('}', ')')
    text = re.sub(r'(=[^=\n]*\d)\s+(?=[a-z]\s*[=:])', r'\1\n', text)  # 나란히 쓴 풀이 'x=1  a=-4'가 붙지 않게 한다
    return re.sub(r' +', ' ', re.sub(r'\(\s*\)|(?<=[^가-힣,.?]) (?=[^가-힣\[])', '', text)).strip()


def vote(texts):
    """tidy한 글 목록을 비교해 절반 넘는 사진이 뒷받침하는 글을 반환한다. 두 장보다 적거나 정할 수 없으면 None이다.

    띄어쓰기와 한글 뒤의 쉼표, 마침표는 비교하지 않는다. 세 장이 모두 다르면 글자 자리마다 투표한다. 한 장씩 서로 다른 글자를 틀렸을 때 고친다.
    """
    keys = [re.sub(r'\s|(?<=[가-힣])[.,]', '', text) for text in texts]
    if len(keys) < 2:
        return None
    key, count = Counter(keys).most_common(1)[0]
    if count > len(keys) / 2:
        return texts[keys.index(key)]
    if len(set(map(len, keys))) > 1:
        return None
    letters = [Counter(place).most_common(1)[0] for place in zip(*keys)]
    return ''.join(letter for letter, _ in letters) if all(count > len(keys) / 2 for _, count in letters) else None


def vote_answer(answers, last):
    """학생 답 목록에서 하나를 반환한다. ''은 안 풂, None은 정할 수 없음이다. last는 안 풂으로 정해도 될 만큼 다 읽었는지다.

    연필 글씨는 사진에 따라 아예 안 읽히기도 한다. 그래서 읽힌 답끼리만 비교하고, 안 풂은 끝까지 모두 비었을 때만 정한다.
    """
    if not any(answer != '' for answer in answers):
        return '' if last and len(answers) > 1 else None
    found = [answer for answer in answers if answer]
    key, count = Counter(found).most_common(1)[0] if found else (None, 0)
    return key if count > 1 and count > len(found) / 2 else None


def read_shots(shots, number, read, config):
    """같은 문제의 Shot 목록을 읽어 Reading(문제, 답, 이유)을 반환한다. 믿을 수 있으면 이유가 빈 글이다.

    read는 (사진, 번호 글자의 높이)를 받아 글을 돌려주는 함수다. 온전히 읽지 못했으면 빈 글을 돌려주며 투표에서 뺀다.
    인쇄된 문제와 학생 답은 따로 투표한다. 정해지지 않으면 다음으로 선명한 사진을 max_photos까지 더 읽는다.
    작은 지수는 흐리면 여러 장이 똑같이 틀리므로 투표로 거를 수 없다. 그래서 지수가 있으면 선명도도 본다.
    """
    picked, pairs, works, text, answer = pick_shots(shots, config)[:config['max_photos']], [], [], None, None
    for index, shot in enumerate(picked, 1):
        one = tidy(read(shot.image, shot.digit), number)
        # 둘째 줄부터 다음 번호로 시작하는 줄이 있으면 다음 문제가 섞인 것이다. 첫 줄은 식이 그 수로 시작할 수 있다(14번 15-48÷…)
        if one and not re.search(rf'\n\s*{number + 1:02}(?!\d)', one):
            pair = find_answer(one)
            if not re.search(r'[-=+×÷(]$', pair[0]):  # 식을 읽다가 끊긴 것이다
                pairs.append(pair)
                works.append(find_work(one))
        if index >= min(config['read_photos'], len(picked)):
            done = index == len(picked) and len(pairs) >= config['blank_photos']
            text, answer = vote([pair[0] for pair in pairs]), vote_answer([pair[1] for pair in pairs], done)
            if text is not None and answer is not None:
                break
    if text is None:
        texts = [pair[0] for pair in pairs]
        return Reading(max(texts, key=texts.count, default=''), answer, '사진마다 다르게 읽힘' if len(texts) > 1 else '읽은 사진이 모자람', pairs, works)
    if text.count('(') != text.count(')'):
        return Reading(text, answer, '괄호 짝이 안 맞음', pairs, works)
    if '^' in text and picked[1].sharp < config['min_power_sharp']:
        return Reading(text, answer, '지수가 흐림', pairs, works)
    return Reading(text, answer, '' if answer is not None else UNREAD, pairs, works)
