"""여러 문제에 함께 걸리는 안내문("[01~04] 다음 중 일차방정식인 것에는 ○표 …", "✽ 다음을 계산하시오.")을 읽어 무엇을 묻는지 정한다.

같은 '3x+5=2 ( )'라도 안내문에 따라 정답이 다르므로 ○×문제와 역수 문제를 채점할 때 쓴다. ROS와 OCR 모델을 직접 부르지 않는다.
"""
import re
from collections import namedtuple

from assistant_ai.equation import INVERSE, OMIT, ORDER, OTHER, SIMPLIFY
from assistant_ai.vote import fix_typos, pick_shots

# last는 안내문이 걸리는 끝 번호(번호가 없는 안내문이면 0이고 다음 안내문 앞까지 걸린다), kind는 묻는 것(parse_notice), words는 인쇄된 글(say_notice)이다
Notice = namedtuple('Notice', 'last kind words')

# 번호가 없는 안내문. 앞의 별표는 글자를 읽는 모델이 거의 빠뜨려 찾지 않는다. 앞에 번호나 다른 말이 있거나 뒤에 글이나 선택지가 이어지면 바로 위 문제의 글이다
STARRED = re.compile(r'(?:^|\n)[^\w\n]*[다대](음[^①-⑤\d]{2,60}?[시지][오요])[^가-힣①-⑤]{0,8}$')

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
    """first번 바로 위를 읽은 글에서 (끝 번호, 묻는 것)을 반환한다. first번부터 시작하는 안내문이 없으면 None이다. 번호가 없는 안내문은 끝 번호가 0이다.

    묻는 것은 KINDS와 NUMBERS의 이름, INVERSE, SIMPLIFY, OMIT, ORDER, 식의 값을 구할 조건('x=3') 가운데 하나다. '방정식을 푸시오', '값을 구하시오'처럼
    문제 글만 보고 풀면 되는 안내문이면 빈 글이고, 그 밖의 안내문('절댓값을 구하시오')이나 거꾸로 묻는 안내문('옳지 않은 것에는 ○표')이면 OTHER다.
    """
    starred = STARRED.search(text.strip())
    text = re.sub(r'\s|\\[()\[\]]|\$', '', text.replace(r'\sim', '~').replace(r'\times', '×'))
    found = re.search(rf'{first:02}[~\-–](\d\d)(?!\d)(.*)', text)
    if found and int(found[1]) > first:
        last, asked = int(found[1]), found[2].lstrip('].')
    elif starred:
        last, asked = 0, re.sub(r'\s', '', f'다{starred[1]}')
    else:
        return None
    if values := re.match(r'((?:[a-z]=[-+]?[\d./]+,?)+)일때,?다음식의값을구하', re.sub(r'\\[dt]?frac\{(\d+)\}\{(\d+)\}', r'\1/\2', asked)):
        return last, values[1].rstrip(',')
    if '안에' in asked and re.search(r'부등호|[<>＜＞]|\\[lg](?:t|eq?)(?![a-z])', asked):
        return last, ORDER
    kinds = [kind for words, kind in KINDS.items() if re.search(rf'^(?:(?!아닌|않은).)*{words}에는?(?![×xX])', asked)]
    number = next((kind for words, kind in NUMBERS.items() if words in asked), '')
    kinds += [number] if number else [OMIT] if re.search('기호를생략하', asked) else [SIMPLIFY] if re.search('(?:계산|간단히)하[시여]', asked) and not kinds else []
    kinds += [INVERSE] if re.match('다음(?:수|유리수)의역수를구하', asked) else []
    plain = re.search('푸시[오요]|풀어|해를구하|물음에답하|(?<!절댓)값을(?:각각|모두)?구하', asked) and not re.search('[○◯표]', asked)
    return last, kinds[0] if len(kinds) == 1 else '' if plain and not kinds else OTHER


def say_notice(text, first):
    """안내문의 인쇄된 글을 한 줄로 반환한다. 처음 보는 문제를 풀 때 무엇을 묻는지 알려 준다. 예: '다음 수의 절댓값을 구하시오'

    문제 글 뒤에 괄호로 묶어 붙이므로 안에 있는 괄호는 뺀다. '시오'로 끝나지 않으면 덜 읽힌 것이므로 빈 글이다. '다음 물음에 답하시오'도 묻는 것이 없어 빈 글이다.
    """
    text = re.sub(r'\\[()\[\]]|\$', '', text)
    found = re.search(rf'{first:02}\s*(?:~|-|–|\\sim)\s*\d\d\W*(.*?[시지][오요])', text, re.S)
    starred = STARRED.search(text.strip())
    words = re.sub(r'\s+', ' ', re.sub(r'[()]', '', found[1] if found else f'다{starred[1]}' if starred else '')).strip()
    return '' if re.search('물음에 ?답하', words) else words


def read_notice(shots, first, read, config):
    """first번을 찍은 사진들에서 바로 위의 안내문을 읽어 Notice를 반환한다. 두 장이 같게 읽혀야 믿는다. 없거나 정할 수 없으면 None이다."""
    seen = []
    for shot in [shot for shot in pick_shots(shots, config) if shot.notice is not None][:config['read_photos']] if shots else []:
        text = fix_typos(read(shot.notice, shot.digit))
        one = parse_notice(text, first)
        if one in seen:
            return one and Notice(*one, say_notice(text, first))
        seen.append(one)
    return None


def find_notices(shots, numbers, read, config):
    """{번호: [Shot]}에서 numbers의 문제에 걸리는 안내문을 찾아 {번호: Notice}를 반환한다. 안내문을 못 찾은 번호는 넣지 않는다.

    안내문은 묶음의 첫 문제 바로 위에 있으므로 번호를 거슬러 올라가며 읽고, 가장 가까운 안내문만 본다. notice_back보다 먼 번호는 이미 읽은 것만 본다.
    """
    notices, asked = {}, {}
    for number in sorted(numbers):
        # 이미 읽은 안내문의 범위에 드는 번호는 사진을 더 읽지 않는다. '[05~16]'처럼 긴 묶음의 뒷번호도 이렇게 찾는다
        found = next((one for first, one in notices.items() if one and first <= number <= one.last), None)
        if found is not None:
            asked[number] = found
            continue
        for first in range(number, 0, -1):
            if first not in notices:
                if number - first >= config['notice_back']:
                    break
                notices[first] = read_notice(shots.get(first), first, read, config)
            if notice := notices[first]:
                if number <= notice.last or not notice.last and notice.words:  # 번호가 없는 안내문은 다음 안내문이 나올 때까지 걸린다
                    asked[number] = notice
                break
    return asked
