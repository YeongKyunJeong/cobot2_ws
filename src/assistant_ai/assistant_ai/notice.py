"""여러 문제에 함께 걸리는 안내문("[01~04] 다음 중 일차방정식인 것에는 ○표 …")을 읽어 무엇을 묻는지 정한다.

같은 '3x+5=2 ( )'라도 안내문에 따라 정답이 다르므로 ○×문제와 역수 문제를 채점할 때 쓴다. ROS와 OCR 모델을 직접 부르지 않는다.
"""
import re

from assistant_ai.equation import INVERSE, OMIT, OTHER, SIMPLIFY
from assistant_ai.vote import pick_shots

# 안내문에서 ○표를 하라고 한 것과 equation.solve_problem에 넘기는 이름
KINDS = {'일차방정식인것': 'linear', '항등식인것': 'identity', '해인것': 'solution', '옳은것': 'true'}

# 자연수 문제의 안내문. '소인수분해를 이용하여 최대공약수를 구하시오'도 있으므로 소인수분해는 맨 뒤에 찾는다
NUMBERS = {'거듭제곱으로나타내': 'power', '거듭제곱을사용하여나타내': 'power', '최대공약수를': 'gcd', '최소공배수를': 'lcm', '약수의개수를': 'count', '소인수분해하': 'factor'}


def cut_notice(image, problem, config):
    """문제 번호 바로 위를 잘라 반환한다. 사진 위쪽이 모자라면 None이다."""
    top = problem.mark[1]
    height = int(config['notice_height'] * (problem.mark[3] - top))
    return image[top - height:top, problem.box[0]:problem.box[2]] if top >= height else None


def parse_notice(text, first):
    """first번 바로 위를 읽은 글에서 (끝 번호, 묻는 것)을 반환한다. first번부터 시작하는 안내문이 없으면 None이다.

    묻는 것은 KINDS와 NUMBERS의 이름, INVERSE, SIMPLIFY, OMIT, 식의 값을 구할 조건('x=3') 가운데 하나다. '방정식을 푸시오', '값을 구하시오'처럼
    문제 글만 보고 풀면 되는 안내문이면 빈 글이고, 그 밖의 안내문('절댓값을 구하시오')이나 거꾸로 묻는 안내문('옳지 않은 것에는 ○표')이면 OTHER다.
    """
    text = re.sub(r'\s|\\[()\[\]]|\$', '', text.replace(r'\sim', '~').replace(r'\times', '×'))
    found = re.search(rf'{first:02}[~\-–](\d\d)(?!\d)(.*)', text)
    if not found or int(found[1]) <= first:
        return None
    asked = [kind for words, kind in KINDS.items() if re.search(rf'^(?:(?!아닌|않은).)*{words}에는?(?![×xX])', found[2])]
    if values := re.match(r'((?:[a-z]=[-+]?[\d./]+,?)+)일때,?다음식의값을구하', re.sub(r'\\[dt]?frac\{(\d+)\}\{(\d+)\}', r'\1/\2', found[2].lstrip('].'))):
        return int(found[1]), values[1].rstrip(',')
    number = next((kind for words, kind in NUMBERS.items() if words in found[2]), '')
    asked += [number] if number else [OMIT] if re.search('기호를생략하', found[2]) else [SIMPLIFY] if re.search('(?:계산|간단히)하[시여]', found[2]) and not asked else []
    asked += [INVERSE] if re.match('다음(?:수|유리수)의역수를구하', found[2].lstrip('].')) else []
    plain = re.search('푸시[오요]|풀어|해를구하|(?<!절댓)값을(?:각각|모두)?구하', found[2]) and not re.search('[○◯표]', found[2])
    return int(found[1]), asked[0] if len(asked) == 1 else '' if plain and not asked else OTHER


def read_notice(shots, first, read, config):
    """first번을 찍은 사진들에서 바로 위의 안내문을 읽는다. 두 장이 같게 읽혀야 믿는다. 없거나 정할 수 없으면 None이다."""
    seen = []
    for shot in [shot for shot in pick_shots(shots, config) if shot.notice is not None][:config['read_photos']] if shots else []:
        one = parse_notice(read(shot.notice, shot.digit), first)
        if one in seen:
            return one
        seen.append(one)
    return None


def find_notices(shots, numbers, read, config):
    """{번호: [Shot]}에서 numbers의 문제에 걸리는 안내문을 찾아 {번호: 묻는 것}을 반환한다. 안내문을 못 찾은 번호는 넣지 않는다.

    안내문은 묶음의 첫 문제 바로 위에 있으므로 번호를 거슬러 올라가며 읽고, 가장 가까운 안내문만 본다.
    """
    notices, asked = {}, {}
    for number in sorted(numbers):
        # 이미 읽은 안내문의 범위에 드는 번호는 사진을 더 읽지 않는다. '[05~16]'처럼 긴 묶음의 뒷번호도 이렇게 찾는다
        found = next((kind for first, (last, kind) in ((first, one) for first, one in notices.items() if one) if first <= number <= last), None)
        if found is not None:
            asked[number] = found
            continue
        for first in range(number, max(number - config['notice_back'], 0), -1):
            if first not in notices:
                notices[first] = read_notice(shots.get(first), first, read, config)
            if notices[first]:
                last, kind = notices[first]
                if number <= last:
                    asked[number] = kind
                break
    return asked
