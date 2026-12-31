"""풀이 과정에 붙은 기호 (가), (나), ㉠, ㉡을 다룬다. 등식의 성질을 이용한 곳을 고르는 객관식(140쪽 06번)은 직접 푼다. ROS와 OCR 모델을 부르지 않는다.

과정 옆과 선택지에 폭이 좁게 인쇄된 (가), (나), (다)는 글자를 읽는 모델이 (7), (4), (14)처럼 사진마다 다르게 읽는다. 그래서 기호는 읽지 않고
자리만 세어, 몇 번째 단계인지로 정한다. 정할 수 없으면 지어내지 않고 None을 반환한다.
"""
import re
from itertools import combinations
from math import comb

from assistant_ai.equation import gap, parse
from assistant_ai.reading import add_particle

NAMES = '가나다라마'
LABEL = r'\(\s*(?:\d{1,2}|[가-하ㄱ-ㅎ]|[^\w\s()=+\-×÷/^.,])\s*\)'
ASKED = re.compile(r'과정이다[\s\S]*이용한\s*곳')
MARK = r'(?:\(\s*[가나다라마ㄱ-ㅁ]\s*\)|[①-⑳㉠-㉻ⓐ-ⓩ◯⓪])'  # 풀이 과정의 빈칸에 인쇄된 기호. ㉠은 ⑦이나 ①로 읽히기도 한다
NAMED = re.compile(rf'[①-⑤] *{MARK}? *[:;] *([^①-⑤\n]+)')  # 기호가 붙은 선택지 하나('②㉡: +4')
FILL = re.compile(rf'{MARK}\s*[~～∼]\s*{MARK}(?=\s*에\s*(?:들어갈|알맞은))')
BROKEN = (ValueError, ZeroDivisionError, KeyError, IndexError)


def hide_labels(text):
    """그런 문제의 글에서 잘못 읽힌 기호를 모두 (?)로 바꿔, 사진마다 같은 글이 되게 한다. 다른 문제는 그대로 둔다."""
    if not ASKED.search(text) or '①' not in text:
        return text
    place = text.index('①')
    body = re.sub(rf'{LABEL}\s*[~～∼]\s*{LABEL}\s*중', '(?)~(?) 중', text[:place])
    body = re.sub(r'(성질)[^가-힣]{1,12}?=\s*b[\s.]*(?=이?고)', r'\1 a=b', body)  # 성질을 묶은 꺾쇠(「」)도 '(a=b'나 'r_(a)=b'처럼 읽힌다
    body = re.sub(r'(이다\.?)[^가-힣]{0,3}(?=를\s*이용한)', r'\1', body)
    return body + re.sub(r'\(\?\)\s*[.,]\s*(?=\(\?\))', '(?), ', re.sub(LABEL, '(?)', text[place:]))


def name_labels(text):
    """'㉠~㉤에 알맞은 것은?'의 빈칸과 선택지에 붙은 기호를 차례대로 (ㄱ), (ㄴ), …으로 고친다(84쪽 07번). 다른 문제나 수가 안 맞는 글은 그대로다.

    동그라미 안의 글자는 사진마다 다르게 읽히지만, 책에서는 빈칸에도 선택지에도 언제나 순서대로 놓인다.
    """
    if not (found := FILL.search(text)):
        return text
    choices = list(NAMED.finditer(text, found.end()))
    if len(choices) != 5 or len(re.findall(MARK, text[found.end():choices[0].start()])) != 5:
        return text
    names = iter('ㄱㄴㄷㄹㅁ')
    body = re.sub(rf'\(\s*{MARK}\s*\)|{MARK}', lambda _: f'({next(names)})', text[found.end():choices[0].start()])
    return f'{text[:found.start()]}(ㄱ)~(ㅁ){body.rstrip()}\n' + '\n'.join(f'{mark}({name}): {choice[1].strip()}' for mark, name, choice in zip('①②③④⑤', 'ㄱㄴㄷㄹㅁ', choices))


def find_lines(body):
    """본문에서 식 하나로 된 줄을 차례로 반환한다."""
    lines = [re.sub(r'[\s∴]', '', line) for line in body.split('\n')]
    return [line for line in lines if re.fullmatch(r'[-+\dx()/.×]+=[-+\dx()/.×]+', line)]


def show_labels(text):
    """hide_labels가 가린 '(?)~(?)'를 화면에 보일 때 책에 인쇄된 이름으로 되돌린다. 식이 네 줄이면 단계가 셋이므로 '(가)~(다)'다. 단계를 셀 수 없으면 그대로다."""
    steps = len(find_lines(text)) - 1
    return text.replace('(?)~(?)', f'(가)~({NAMES[steps - 1]})') if 1 < steps <= len(NAMES) else text


def find_acts(body):
    """과정의 식들을 차례로 견주어 단계마다 한 일을 반환한다. ('divide', -5)는 양변을 -5로 나눈 것, ('move', 0)은 이항, ('collect', 0)은 계산이다."""
    lines, acts = find_lines(body), []
    for before, after in zip(lines, lines[1:]):
        one, other = gap(before), gap(after)
        rates = {other.get(key, 0) / one[key] for key in one}
        if len(rates) != 1 or set(one) != set(other):
            raise ValueError('이어지지 않는 식')
        rate = rates.pop()
        same = all(parse(first) == parse(second) for first, second in zip(before.split('='), after.split('=')))
        acts.append(('collect' if same else 'move', 0) if rate == 1 else ('divide', 1 / rate) if abs(rate) < 1 or rate == -1 else ('multiply', rate))
    return acts


def find_used(body):
    """물은 성질을 이용한 단계의 자리 목록과 단계마다 한 일을 반환한다. 나누는 성질과 곱하는 성질만 안다. 모르면 (None, [])이다."""
    text = re.sub(r'\s', '', body)
    kind = 'divide' if re.search(r'a/c=b/c', text) else 'multiply' if re.search(r'ac=bc', text) else ''
    if not kind or not ASKED.search(body):
        return None, []
    try:
        acts = find_acts(body)
    except BROKEN:
        return None, []
    return [place for place, (act, _) in enumerate(acts) if act == kind] or None, acts


def pick_used(body, choices):
    """맞는 선택지를 표시한 목록을 반환한다. 모르면 빈 목록이다.

    기호를 k개 든 선택지가 만들 수 있는 짝의 수만큼 모두 있으면 책의 순서대로 놓인 것이므로, 그 차례로 어느 짝인지 안다.
    """
    used, acts = find_used(body)
    if not used:
        return []
    sizes, wanted = [choice.count('(?)') for choice in choices], comb(len(acts), len(used))
    if sizes.count(0) == 1 and sizes.count(len(used)) == wanted - 1:
        sizes[sizes.index(0)] = len(used)  # 체크에 가려 안 읽힌 선택지가 모자란 하나다
    same = [place for place, size in enumerate(sizes) if size == len(used)]
    if 0 in sizes or len(same) != wanted:
        return []
    right = same[list(combinations(range(len(acts)), len(used))).index(tuple(used))]
    return [place == right for place in range(len(choices))]


def explain_used(body):
    """그런 문제의 (해설 문장, 보드 줄)을 만든다. 모르면 None이다."""
    used, acts = find_used(body)
    if not used:
        return None
    said = {'move': '이항한 것', 'collect': '양변을 계산한 것'}
    others = [f'({NAMES[place]})는 {said[act]}' for place, (act, _) in enumerate(acts) if act in said]
    works = [f'({NAMES[place]})는 양변{"을 " + add_particle(str(number), "으로", "로") + " 나눈" if act == "divide" else "에 " + add_particle(str(number), "을", "를") + " 곱한"} 것입니다.' for place, (act, number) in enumerate(acts) if place in used]
    lines = find_lines(body)
    return ['단계마다 한 일을 살펴봅니다.', *([', '.join(others) + '입니다.'] if others else []), *works[:2]], [lines[used[0]], lines[used[0] + 1]]
