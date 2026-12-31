"""같은 문제를 찍은 사진 중 선명한 것을 고르고, 읽은 글을 비교해 하나로 정한다. ROS와 OCR 모델을 직접 부르지 않는다."""
import re
from collections import Counter, namedtuple
from difflib import SequenceMatcher

import cv2
import numpy as np

from assistant_ai.answer import find_answer, find_work, is_long
from assistant_ai.equation import solve_problem
from assistant_ai.multiple import join_multiple, split_multiple
from assistant_ai.process import hide_labels, name_labels
from assistant_ai.written import split_story

# image는 자른 문제 사진, digit은 번호 글자의 높이, wide는 번호의 폭(픽셀), sharp는 식의 선명도, name은 사진 이름, notice는 번호 바로 위 사진(없으면 None),
# photo는 자르기 전 사진, box와 mark는 그 사진에서 문제와 번호가 있는 곳(problems.Problem과 같다), floor는 같은 단에서 바로 아래 문제가 시작하는 줄,
# foot은 쪽 번호와 단원 이름이 인쇄된 줄이 있는 곳(x0, y0, x1, y1)이다. 못 찾았으면 None이다
Shot = namedtuple('Shot', 'image digit wide sharp name notice photo box mark floor foot', defaults=[None] * 6)
# text는 인쇄된 문제, answer는 학생 답(''은 안 풂, None은 정할 수 없음), reason은 다시 확인할 이유(믿을 수 있으면 빈 글),
# pairs는 투표에 쓴 사진마다의 (문제, 답), works는 그 사진마다의 학생 풀이, blanks는 네모 칸을 채우는 문제의 칸마다의 blank.Blank,
# finals는 답의 꼴이 정해져 있지 않은 문제에서 식과 글씨를 따로 읽은 사진마다의 (인쇄된 글, 학생이 쓴 글),
# fills는 인쇄된 풀이의 칸을 채우는 문제에서 칸마다 쓴 fill.Entry다. blanks와 달리 칸에 들어갈 값을 아직 모른다
Reading = namedtuple('Reading', 'text answer reason pairs works blanks finals fills', defaults=[(), (), (), (), ()])
LONG_WORDS = 15  # '어떤 수 x의 4배에서 5를 뺀 값은 …과 같다.'처럼 한글이 이만큼 있으면 수와 식이 같은지로 투표한다. 'a=b이면 a+7=b+7이다.'는 4자다
UNREAD = '답을 정하지 못함'  # 답은 못 정했지만 인쇄된 문제는 믿을 수 있을 때의 이유
# 책에 없는 말로 잘못 읽히는 것. 읽은 글은 화면에 그대로 나오고, 처음 보는 문제는 이 글로 푼다
TYPOS = {'옮지': '옳지', '옮은': '옳은', '동식': '등식', '절맞았어': '절댓값이', '제산 결과': '계산 결과', '볼멘': '볼펜', '방정식을 주시': '방정식을 푸시',
         '특점': '득점', '짜리 숫': '짜리 슛', '을 펜 수': '을 뺀 수'}
SYMBOLS = {'²': '^2', '³': '^3', '−': '-', '–': '-', r'\div': '÷', r'\times': '×', r'\square': '□', r'\Box': '□', r'\{': '(', r'\}': ')', '[': '(', ']': ')', '（': '(', '）': ')',
           r'\leqslant': '≤', r'\geqslant': '≥', r'\leq': '≤', r'\geq': '≥', r'\neq': '≠', r'\cdots': '…', r'\ldots': '…', r'\pi': 'π',
           r'\lambda': 'x', r'\chi': 'x', 'λ': 'x', 'χ': 'x'}  # 손글씨 x가 λ, χ로도 읽힌다. 교재에는 λ와 χ가 없다


def make_shot(problem, cut, name, notice=None, photo=None, floor=None, foot=None):
    """자른 문제 하나의 선명도를 재어 Shot을 반환한다. problem과 cut은 cut_problems, notice는 notice.cut_notice의 결과이고 나머지는 Shot과 같다.

    번호 옆 한 줄에서 글씨 경계가 얼마나 급하게 바뀌는지를 글씨의 진하기로 나눈다. 그늘에서 찍혀도 비교할 수 있다.
    """
    left, top, right, bottom = problem.mark
    digit = bottom - top
    gray = cv2.cvtColor(cut, cv2.COLOR_BGR2GRAY).astype(np.float32)
    row, start = top - problem.box[1], right - problem.box[0] + 3
    line = gray[max(int(row - 0.2 * digit), 0):int(row + 1.2 * digit), start:start + int(16 * digit)]
    dark = max(float(np.percentile(line, 95) - np.percentile(line, 1)), 1.0) if line.size else 1.0
    sharp = 100 * float(cv2.Laplacian(line, cv2.CV_32F).std()) / dark if line.size else 0.0
    return Shot(cut, digit, right - left, sharp, name, notice, photo, problem.box, problem.mark, floor, foot)


def pick_shots(shots, config):
    """같은 문제의 Shot 목록에서 읽을 것을 선명한 순서로 반환한다. 옆에서 찍혀 폭이 눌린 사진과 오른쪽이 잘린 사진은 뺀다.

    지운 자국을 번호로 읽으면 거기서 새 단이 시작된다고 보아 문제의 오른쪽을 잘라낸다. 그런 사진은 다른 사진보다 폭이 훨씬 좁다.
    """
    usual = float(np.median([shot.image.shape[1] for shot in shots]))
    kept = [shot for shot in shots if shot.image.shape[1] >= config['min_cut'] * usual]
    widest = max(shot.wide for shot in kept)
    kept = [shot for shot in kept if shot.wide >= config['min_wide'] * widest]
    return sorted(kept, key=lambda shot: -shot.sharp)


def fix_typos(text):
    """책에 없는 말로 잘못 읽힌 곳을 고친다. 예: '동식의 성질' → '등식의 성질'"""
    for wrong, right in TYPOS.items():
        text = text.replace(wrong, right)
    return text


def split_beside(text):
    """식 오른쪽에 나란히 쓴 풀이를 다음 줄로 내린다. 예: '3x+5=2x x=-5' → '3x+5=2x\\nx=-5'.

    식 하나에는 등호가 하나뿐이다. 같은 줄에 등호나 쌍점이 또 있거나 끝에 수가 따로 있으면 그 앞의 빈칸부터 학생이 쓴 것이다.
    그대로 두면 빈칸을 지울 때 '3-0.6x x=3'이 '3-0.6xx=3'이라는 한 식이 되어 안 푼 것으로 본다.
    """
    text = re.sub(r'(=[^=\n가-힣]*[\da-z)])[ \t]*(?=(?:∴|정?답|따라서|그러므로)\s*[:=]?\s*[-+\da-z(])', r'\1\n', text)
    before = None
    while before != text:  # 한 번에 줄마다 가장 오른쪽 한 곳만 나뉘므로 더 나눌 곳이 없을 때까지 한다
        before, text = text, re.sub(r'(=[^=\n가-힣]*[\da-z)□])[ \t]+(?=[a-z]\s*:|[\da-zA-Z(□-][^=\n가-힣]*=|\d+(?:[./]\d+)?$)', r'\1\n', text, flags=re.M)
    return text


def tidy(text, number):
    """문제 하나를 읽은 글에서 문제 번호, 안내문, 답 쓰는 칸을 지우고 표기를 통일한다. 예: '(-9/20)÷(-6)^2'.

    식 뒤에 따로 적힌 수는 곱하기로 보이지 않게 띄우고 대괄호를 남긴다. 예: '3x+5=2 [-1]'.
    """
    text = re.sub(r'\\begin\{array\}(?:\{\w*\})?', '', text)
    text = re.sub(r'\\\)[ \t]*\\\(', r'\) \(', text)  # 한 줄에 나란히 읽은 두 식 사이는 띄운다
    text = re.sub(r'\\text\{([^{}]*)\}', r'\1', text)
    text = re.sub(r'\\underset\{[^{}]*\}\{([^{}]*)\}', r'\1', text)  # 글자 위에 찍은 강조 점
    text = re.sub(r'\\(?:[Rr]ight|long[Rr]ight)arrow', '→', text)
    text = re.sub(r'\\(?:up|down)arrow|\\circ(?![a-z])', '', text)  # 식 아래에 계산 순서를 그린 화살표와 동그라미
    text = re.sub(r'\\end\{array\}|\\\\', '\n', re.sub(r'\\underline\{([^{}]*)\}', r'\1', text))
    text = re.sub(r'\\(?:left|right|quad|underline|text|therefore|[Bb]igg?[lr]?)(?![a-zA-Z])|\\[,;! ()\[\]]|\$|_{2,}', '', text)
    text = re.sub(r'\\boxed\{([^{}]*=[^{}]*)\}', r' \1 ', text)  # 네모를 친 답. 인쇄된 빈칸 상자에는 등호가 없다
    text = re.sub(r'\\boxed\{\s*([^{}]*?)\s*\}', lambda found: found[1] or '□', text)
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
    text = fix_typos(text)
    text = text.replace('\x01', '[').replace('\x02', ']')
    text = re.sub(r'(때|이고)\s*\.', r'\1,', text)  # '일 때,'의 쉼표가 마침표로 읽히면 계산기가 풀지 못한다
    text = re.sub(r'\^\s*\{\s*(\w+)\s*\}', r'^\1', text)
    # 분모가 6x나 x+y이면 '5/6x', '(x-y)/x+y'처럼 다른 식이 되지 않게 괄호로 묶는다
    text = re.sub(r'(\\[dt]?frac\{[^{}]*\})\{\s*(?=[^{}]*[a-z])(?!\w\^\d\s*\})([^{}]*[^{}\s][^{}]*[^{}\s])\s*\}', r'\1{(\2)}', text)
    text = re.sub(r'\\[dt]?frac\{\s*(\w+)\s*\}\{\s*(\w+)\s*\}(\s*[a-z(])', r'(\1/\2)\3', text)
    text = re.sub(r'\\[dt]?frac\{\s*(\w+)\s*\}\{\s*(\w+)\s*\}', r'\1/\2', text)
    text = re.sub(r'\\[dt]?frac\{\s*(\w+)\s*\}\{([^{}]*)\}', r'\1/\2', text)
    text = re.sub(r'\\[dt]?frac\{([^{}]*)\}\{([^{}]*)\}', r'(\1)/\2', text)
    text = text.replace('{', '(').replace('}', ')')
    # 줄 끝의 '때'가 책이 접힌 곳이나 사진 끝에 걸리면 빠지거나 '^d'로 읽힌다(132쪽 20번)
    text = re.sub(r'(해가\s*x\s*=[^\n가-힣]*\d\s*일)(?!\s*때)[^\n가-힣]*\n\s*(?=상수)', r'\1 때,\n', text)
    text = split_beside(text)
    return name_labels(hide_labels(re.sub(r' +', ' ', re.sub(r'\(\s*\)|(?<=[^가-힣,.?]) (?=[^가-힣\[])', '', text)).strip()))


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


def vote_solved(texts):
    """계산 문제의 투표. 글이 갈려도 식이 같은 글이 절반을 넘고, 그중 두 장 이상을 계산기가 같은 답으로 풀면 그 글을 반환한다.

    식은 똑같아도 'x의 값을'이 'r의 값을'이나 't씩 값을'로 읽히기도 한다. 계산기는 책에 인쇄된 꼴만 풀므로 그런 글은 풀지 못한다.
    """
    same = vote(texts)
    if same is not None or len(texts) < 2:
        return same
    keys = [tuple(found for found in re.findall(r'[0-9a-zA-Z+\-×÷=/^():□.]+', text) if len(found) > 1 or found.isdigit()) for text in texts]
    key, count = Counter(keys).most_common(1)[0]
    solved = [(answer, text) for text, one in zip(texts, keys) if one == key and (answer := solve_problem(text)) is not None]
    return solved[0][1] if count > len(keys) / 2 and len(solved) >= 2 and len({answer for answer, _ in solved}) == 1 else None


def vote_words(texts):
    """한글이 긴 글의 투표. 똑같이 읽힌 글이 절반을 넘지 않아도 수와 식이 같은 글이 절반을 넘으면 그중 나머지와 가장 닮은 것을 반환한다.

    긴 글은 사진마다 한글 한두 글자가 다르게 읽힌다. 답을 바꾸는 것은 수와 식이므로 그것이 똑같은지를 본다. 글이 많이 다르면 vote로 정한다.
    """
    same = vote(texts)
    if len(texts) < 2 or same in texts:
        return same
    keys = [''.join(re.findall(r'(?<=\d)\.(?=\d)|[0-9a-zA-Z+\-×÷=/^()\[\]□→①-⑤]', text)) for text in texts]
    key, count = Counter(keys).most_common(1)[0]
    alike = [text for text, one in zip(texts, keys) if one == key]
    if count < 2 or count <= len(keys) / 2:
        return same
    scores = [np.mean([SequenceMatcher(None, text, other).ratio() for place, other in enumerate(alike) if place != index]) for index, text in enumerate(alike)]
    return alike[int(np.argmax(scores))] if max(scores) >= 0.8 else same


def vote_text(texts):
    """인쇄된 문제를 하나로 정한다. 정할 수 없으면 None이다. 객관식은 본문과 선택지를 하나씩 투표해 합친다.

    선택지 하나까지는 정하지 못해도 비워 둔다. 체크에 가린 선택지는 사진마다 다르게 읽히거나 빠진다.
    """
    problems = [problem for text in texts if (problem := split_multiple(text))]
    if not texts or len(problems) <= len(texts) / 2:
        return (vote_words if sum(bool(split_story(text)) or len(re.findall('[가-힣]', text)) >= LONG_WORDS and '구하' not in text for text in texts) > len(texts) / 2 else vote_solved)(texts)
    body = vote_words([problem.body for problem in problems])
    choices = [vote_words([choice for choice in one if choice]) or '' for one in zip(*(problem.choices for problem in problems))]
    return None if body is None or choices.count('') > 1 else join_multiple(body, choices)


def is_settled(text, answer):
    """사진을 더 읽지 않아도 되는지 판단한다. 객관식과 문장 문제의 답은 여기서 정하지 않으므로 문제 글만 본다."""
    if text is None:
        return False
    return '' not in problem.choices if (problem := split_multiple(text)) else answer is not None or is_long(text)


def vote_answer(answers, last):
    """학생 답 목록에서 하나를 반환한다. ''은 안 풂, None은 정할 수 없음이다. last는 안 풂으로 정해도 될 만큼 다 읽었는지다.

    연필 글씨는 사진에 따라 아예 안 읽히기도 한다. 그래서 읽힌 답끼리만 비교하고, 안 풂은 끝까지 모두 비었을 때만 정한다.
    """
    if not any(answer != '' for answer in answers):
        return '' if last and len(answers) > 1 else None
    found = [answer for answer in answers if answer]
    key, count = Counter(found).most_common(1)[0] if found else (None, 0)
    return key if count > 1 and count > len(found) / 2 else None


def read_one(shot, number, read, clean, multiple):
    """사진 한 장에서 문제를 읽어 정리한 글을 반환한다. 객관식이면 빈 곳에 쓴 답 번호를 clean으로 지운 사진에서 읽는다.

    그 번호가 선택지에 붙어 읽히기 때문이다(139쪽 02번). 객관식인지는 처음 읽어 봐야 알므로 multiple이 거짓이면 그대로도 읽는다.
    지운 사진에서 선택지가 빠지면 체크한 번호까지 지운 것일 수 있어, 선택지가 더 많이 읽힌 글을 쓴다.
    """
    def count(text):
        """글에 있는 선택지 번호의 수다."""
        return len(set(re.findall('[①-⑤]', text)))

    image = clean(shot) if clean and multiple else shot.image
    text = tidy(read(image, shot.digit), number)
    if not clean or count(text) == 5 and image is not shot.image or not multiple and not split_multiple(text):
        return text
    other = shot.image if multiple else clean(shot)
    again = tidy(read(other, shot.digit), number) if other is not image else ''
    return max((text, again) if multiple else (again, text), key=count)


def read_shots(shots, number, read, config, clean=None, enough=None):
    """같은 문제의 Shot 목록을 읽어 Reading(문제, 답, 이유)을 반환한다. 믿을 수 있으면 이유가 빈 글이다.

    read는 (사진, 번호 글자의 높이)를 받아 글을 돌려주는 함수다. 온전히 읽지 못했으면 빈 글을 돌려주며 투표에서 뺀다.
    인쇄된 문제와 학생 답은 따로 투표한다. 정해지지 않으면 다음으로 선명한 사진을 max_photos까지 더 읽는다.
    작은 지수는 흐리면 여러 장이 똑같이 틀리므로 투표로 거를 수 없다. 그래서 지수가 있으면 선명도도 본다.
    객관식과 문장 문제(answer.is_long)는 문제 글만 정하고 답은 None으로 둔다. 답은 grade.fill_answer가 사진에서 찾는다.
    clean은 Shot에서 빈 곳에 쓴 답 번호를 지운 사진을 돌려주는 함수다(marking.wipe_written). 객관식일 때만 쓴다.
    enough는 [(문제, 답)]을 받아 더 읽지 않아도 되는지 정하는 함수다. 두 장부터 물어보고, 그렇다고 하면 이유를 UNREAD로 하여 바로 반환한다.
    """
    picked, pairs, works, text, answer = pick_shots(shots, config)[:config['max_photos']], [], [], None, None
    for index, shot in enumerate(picked, 1):
        one = read_one(shot, number, read, clean, any(split_multiple(problem) for problem, _ in pairs))
        # 둘째 줄부터 다음 번호로 시작하는 줄이 있으면 다음 문제가 섞인 것이다. 첫 줄은 식이 그 수로 시작할 수 있다(14번 15-48÷…)
        if one and not re.search(rf'\n\s*{number + 1:02}(?!\d)', one):
            pair = find_answer(one)
            if not re.search(r'[-=+×÷(]$', pair[0]):  # 식을 읽다가 끊긴 것이다
                pairs.append(pair)
                works.append(find_work(one))
                if enough and len(pairs) > 1 and '□' not in one and enough(pairs):
                    return Reading(pair[0], None if any(answer != '' for _, answer in pairs) else '', UNREAD, pairs, works)
        if index >= min(config['read_photos'], len(picked)):
            done = index == len(picked) and len(pairs) >= config['blank_photos']
            text, answer = vote_text([pair[0] for pair in pairs]), vote_answer([pair[1] for pair in pairs], done)
            if is_settled(text, answer):
                break
    if text is None:
        texts = [pair[0] for pair in pairs]
        return Reading(max(texts, key=texts.count, default=''), answer, '사진마다 다르게 읽힘' if len(texts) > 1 else '읽은 사진이 모자람', pairs, works)
    if is_long(text):
        blurred = '^' in text and split_multiple(text) and picked[1].sharp < config['min_power_sharp']
        return Reading(text, None, '지수가 흐림' if blurred else UNREAD, pairs, works)
    if text.count('(') != text.count(')'):
        return Reading(text, answer, '괄호 짝이 안 맞음', pairs, works)
    if '^' in text and picked[1].sharp < config['min_power_sharp']:
        return Reading(text, answer, '지수가 흐림', pairs, works)
    return Reading(text, answer, '' if answer is not None else UNREAD, pairs, works)
