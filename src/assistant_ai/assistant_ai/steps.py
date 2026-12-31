"""방정식을 풀 때 필요한 일을 차례로 구하고, 학생이 쓴 줄에서 어디까지 맞게 풀었는지 찾는다. ROS와 OCR 모델을 부르지 않는다.

학생의 줄은 직접 풀어 보고 해가 정답과 같을 때만 맞은 줄로 본다. 틀린 줄은 글씨를 잘못 읽은 것일 수 있어 틀렸다고 하지 않는다.
"""
import re
from collections import Counter, namedtuple
from fractions import Fraction
from math import lcm

from assistant_ai.equation import EQUATION, find_phases, gap, parse, root

# name은 할 일(hint.STEPS의 이름), letter는 그때 구하는 문자, value는 넣거나 곱할 수(없으면 빈 글)
Need = namedtuple('Need', 'name letter value', defaults=[''])


def split_terms(side):
    """식을 괄호 밖의 +와 -에서 나눈다. 예: '3(x-4)+5' → ['3(x-4)', '+5']"""
    terms, depth = [''], 0
    for place, mark in enumerate(side):
        depth += (mark == '(') - (mark == ')')
        if mark in '+-' and not depth and terms[-1] and side[place - 1] not in '×÷/':
            terms.append('')
        terms[-1] += mark
    return terms


def opens_bracket(equation, letter, times):
    """양변에 times를 곱한 뒤에도 괄호 앞에 1이 아닌 수가 남아 분배법칙을 써야 하는지 판단한다."""
    for term in [term for side in equation.split('=') for term in split_terms(side)]:
        inside = next((found for found in re.findall(r'\(([^()]*)\)', term) if letter in found and len(split_terms(found)) > 1), '')
        if inside and parse(term).get(letter, 0) * times != parse(inside).get(letter, 0):
            return True
    return False


def find_needs(equation, letter):
    """등식을 'x=수' 꼴로 만들 때까지 할 일을 차례로 반환한다. 다 풀었으면 빈 목록이고, 일차방정식이 아니면 ValueError다."""
    total = gap(equation)
    root(total, letter)
    sides = [[parse(term) for term in split_terms(side)] for side in equation.split('=')]
    letters, numbers = ([sum(key in term for term in side) for side in sides] for key in (letter, ''))
    apart = any(letters[side] and not numbers[side] and not letters[1 - side] for side in (0, 1))
    brackets = any(letter in inside and len(split_terms(inside)) > 1 for inside in re.findall(r'\(([^()]*)\)', equation))
    if apart and not brackets and sum(letters) == 1 and sum(numbers) <= 1:
        alone = next(term[letter] for side in sides for term in side if letter in term)
        return [] if alone == 1 else [Need('divide', letter)]
    bottoms, decimals = [int(number) for number in re.findall(r'[/÷](\d+)', equation)], re.findall(r'\d+\.\d+', equation)
    needs, times = [], 1
    if bottoms:
        times = lcm(*bottoms, *(Fraction(number).denominator for number in decimals))
        needs.append(Need('mixed' if decimals else 'fraction', letter, str(times)))
    elif decimals:
        times = 10 ** max(len(number.split('.')[1]) for number in decimals)
        needs.append(Need('decimal', letter, str(times)))
    if brackets and (times == 1 or opens_bracket(equation, letter, times)):  # (x-4)/3=-2는 3을 곱하면 풀 괄호가 없다
        needs.append(Need('expand', letter))
    if not apart:
        needs.append(Need('transpose', letter))
    elif sum(letters) > 1 or sum(numbers) > 1:
        needs.append(Need('collect', letter))
    return needs + ([Need('divide', letter)] if abs(total[letter] * times) != 1 else [])


def find_plan(text):
    """값을 구하는 문제를 [(구할 문자, 등식, 할 일 목록)]으로 나눈다. text는 띄어쓰기를 뺀 문제이고 모르는 꼴이면 ValueError다."""
    given = re.search(r'해가x=(.+?)일때', text)
    return [(letter, equation, ([Need(lead, letter, given[1] if given else '')] if lead else []) + find_needs(equation, letter))
            for lead, letter, equation in find_phases(text)]


def read_lines(works):
    """사진마다 읽은 풀이에서 두 장 이상이 똑같이 읽은 등식을 적힌 차례대로 반환한다. 손글씨 등호는 쌍점으로 읽히기도 한다."""
    papers = [[re.sub(r'\s', '', line).replace(':', '=') for line in re.split(r'[\n,]', work)] for work in works]
    counts = Counter(line for paper in papers for line in set(paper))
    return [line for line in dict.fromkeys(line for paper in papers for line in paper)
            if counts[line] > 1 and re.fullmatch(EQUATION, line)]


def find_rest(text, plan, lines):
    """학생이 맞게 쓴 가장 나아간 줄에서 (마지막으로 마친 일, 남은 일 목록)을 반환한다. 맞은 줄이 없거나 답까지 맞으면 None이다.

    문제를 그대로 옮겨 적은 줄은 푼 것으로 보지 않는다.
    """
    def left_over(rest):
        """덜 남은 줄을 고르는 기준이다. 항을 옮기고 계산만 안 한 줄(collect)은 옮긴 것으로 센다."""
        return sum(need.name != 'collect' for need in rest), len(rest)
    everything, best = [need for _, _, needs in plan for need in needs], None
    for line in lines:
        for index, (letter, equation, _) in enumerate(plan):
            try:
                if line in text or root(gap(line), letter) != root(gap(equation), letter):
                    continue
                rest = find_needs(line, letter) + [need for _, _, needs in plan[index + 1:] for need in needs]
            except (ValueError, ZeroDivisionError):
                continue  # 다른 문자의 식이거나 읽을 수 없는 줄이다
            if best is None or left_over(rest) < left_over(best):
                best = rest
    left = {(need.name, need.letter) for need in best or []}
    finished = [need for need in everything if need.name != 'pair' and (need.name, need.letter) not in left]
    return (finished[-1], best) if best and finished else None
