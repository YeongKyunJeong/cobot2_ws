"""선명한 사진을 고르고 읽은 글로 투표하는 계산을 OCR 없이 확인한다."""
from pathlib import Path

import cv2
import numpy as np
import pytest
import yaml

from assistant_ai.answer import find_answer
from assistant_ai.multiple import split_multiple
from assistant_ai.problems import Problem
from assistant_ai.vote import (
    UNREAD, Reading, Shot, is_settled, make_shot, pick_shots, read_shots, tidy, vote, vote_answer, vote_solved, vote_text, vote_words)

# 시험용으로 지은 문장 문제와 객관식 문제
STORY = '농장에 오리와 염소가 모두 10마리 있는데 다리의 수를 세어 보니 모두 28개였다. 염소는 몇 마리인지 구하시오.'
CHOICES = '다음 중 해가 가장 큰 것은?\n①x+1=3\n②2x=8\n③x-1=4\n④3x=9\n⑤x=1'


@pytest.fixture
def config():
    """실제 설정 파일을 읽는다."""
    return yaml.safe_load((Path(__file__).parents[1] / 'vision/problems.yaml').read_text())


def shots(*sharps, wide=26):
    """선명도만 다른 사진 목록을 만든다."""
    return [Shot(np.zeros((60, 400, 3), np.uint8), 20, wide, sharp, str(sharp)) for sharp in sharps]


def read_all(taken, texts, config):
    """선명한 순서로 texts가 읽힌다고 하고 (결과, 읽은 횟수)를 반환한다."""
    calls = []
    reading = read_shots(taken, 12, lambda *_: calls.append(1) or texts[len(calls) - 1], config)
    return reading._replace(pairs=(), works=()), len(calls)


def test_sharp_photo_first(config):
    """흐린 사진과 옆에서 찍혀 폭이 눌린 사진, 오른쪽이 잘린 사진을 뒤로 미루거나 빼는지 확인한다."""
    paper = np.full((60, 400, 3), 200, np.uint8)
    cv2.putText(paper, '12 (-2) x 3', (10, 35), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (60, 60, 60), 2)
    problem = Problem(12, 0, (100, 100, 500, 160), (110, 120, 136, 137), True)
    blurred = cv2.GaussianBlur(paper, (0, 0), 2)
    dark = (paper * 0.6).astype(np.uint8)
    clear, blur, shade = (make_shot(problem, image, '') for image in (paper, blurred, dark))
    assert clear.sharp > 1.5 * blur.sharp and abs(shade.sharp / clear.sharp - 1) < 0.1
    squeezed, halved = Shot(paper, 20, 20, 99, 'squeezed'), Shot(paper[:, :200], 20, 34, 98, 'halved')
    assert [shot.sharp for shot in pick_shots([*shots(20, 30, 25), squeezed, halved], config)] == [30, 25, 20]


@pytest.mark.parametrize('number,raw,expected', [
    (12, r'12 \(\left(-\frac{3}{10}\right) \times (-2)^{3} \div \left(+\frac{6}{5}\right)\)', '(-3/10)×(-2)^3÷(+6/5)'),
    (5, '[05~08] 다음 일차방정식을 푸시오\n05 7x-6=4x', '7x-6=4x'),
    (4, '04 -x(x+5)=5-x² ( )\n[05~08] 다음 일차방정식을 푸시오', '-x(x+5)=5-x^2'),
    (5, '053', '3'), (19, r'197-\frac{9}{16}\)', '7-9/16'),
    (16, '16 13+2 ___\n80 \\(\\quad\\) \\(\\underline{\\text{Ⅱ. 정수}}\\)', '13+2'),
    (15, r'15 \(\frac{x+6}{4}=\frac{7x-3}{8}\)', '(x+6)/4=(7x-3)/8'),
    (12, r'12 \frac{6}{5}x=\frac{1}{2}x+7', '(6/5)x=(1/2)x+7'),
    (4, r'04 \(3x+5=2 \quad [-1]\) （ ）', '3x+5=2 [-1]'), (5, r'05 8x-6=-3 \left[\frac{1}{4}\right]', '8x-6=-3 [1/4]'),
    (6, r'06 2\left[3-(-1)\right]\times[-2]^2', '2(3-(-1))×(-2)^2'),
    (1, r'01 2a=\(\boxed{12}\) a=\(\boxed{ }\)', '2a=12\na=□'), (1, r'01 -2×\boxed{}+1=9', '-2×□+1=9'),
    (20, '20 일차방정식 2(x-4)=a-3x의 해가 x=1일^d\n상수 a의 값을 구하시오.', '일차방정식 2(x-4)=a-3x의 해가 x=1일 때,\n상수 a의 값을 구하시오.'),
    (17, r'17 \frac{a}{5}=\frac{b}{6}이면 5a=6b이다.', 'a/5=b/6이면 5a=6b이다.'),
    (8, r'08 \(\begin{array}{l} 3x - 1 = x + 9 \\ 2x = 10 \end{array} \quad \begin{array}{l} a = 4 \end{array}\)', '3x-1=x+9\n2x=10\na=4'),
    (2, '02 5x=1\nx=1 a=-4', '5x=1\nx=1\na=-4'), (2, '02 5x=1\nx=1 a: -4 b: 5\n(5+a)x=3', '5x=1\nx=1\na:-4\nb:5\n(5+a)x=3'), (6, r'06 a=\(\underline{7}\)', 'a=7'),
    (20, '20 상수 a의 값을 구하시오.\n맞힌 개수 개', '상수 a의 값을 구하시오.'),
    (13, '13 해가 x=5이고. 해가 y=1일 때.\n값을 구하시오.', '해가 x=5이고, 해가 y=1일 때,\n값을 구하시오.'),
    (15, r'15 \(7-(-2)\)' + '\n' + r'\(16\)', '7-(-2)\n16'),
    (4, '04 다음 중 옮지 않은 것은?', '다음 중 옳지 않은 것은?'), (4, '04 절맞았어 5인 수', '절댓값이 5인 수'), (4, r'04 \(a=b\)이고 \(c \neq 0\)이면', 'a=b이고 c≠0이면'), (4, r'04 \(-2 \leq x\)인 정수', '-2≤x인 정수')])
def test_tidy(number, raw, expected):
    """번호, 안내문, 답 쓰는 칸, 쪽 번호를 지우고 표기를 통일하는지 확인한다."""
    assert tidy(raw, number) == expected


@pytest.mark.parametrize('beside', ['x=3', '2=-6', '3x+3=30-6x 9x=27 x=3', '-9x=-27  x=3', '3', '1/2'])
@pytest.mark.parametrize('raw', ['11 0.3(x+1)=3-0.6x {}', '11 0.3(x+1) = 3 - 0.6x  {}', '11 \\(0.3(x+1)=3-0.6x\\) \\({}\\)', '11 \\(0.3(x+1)=3-0.6x\\)\\({}\\)'])
def test_beside(raw, beside):
    """식 오른쪽에 나란히 쓴 풀이는 식에 붙이지 않고 다음 줄로 내리는지 확인한다. 132쪽 11번에서 찾았다."""
    assert tidy(raw.format(beside), 11) == '0.3(x+1)=3-0.6x\n' + '\n'.join(beside.split())


@pytest.mark.parametrize('beside', ['답: 3', '답 x=3', '∴ x=3', '따라서 x=3', r'\(\lambda=3\)', r'\(\chi = 3\)', r'\(\boxed{x=3}\)', r'\boxed{x=3}', '2=3'])
def test_beside_words(beside):
    """식 옆에 '답'이나 '∴'를 붙이거나 네모를 친 답, x가 다른 글자로 읽힌 답도 찾는지 확인한다."""
    assert find_answer(tidy('11 0.3(x+1)=3-0.6x ' + beside, 11)) == ('0.3(x+1)=3-0.6x', '3')


@pytest.mark.parametrize('text', ['3x-1=x+9, 2x+a=4x-6', '일차방정식 7x+6=3x-4의 해가 x=a이고, x-3=2일 때', '①x-2=6 [4]', '(5x-1):3=(3x+1):2', 'A=3×6, B=-24÷8'])
def test_not_beside(text):
    """쉼표나 한글로 이어진 식, 대괄호 안의 수, 비례식은 줄을 바꾸지 않는지 확인한다."""
    assert '\n' not in tidy('03 ' + text, 3)


def test_vote():
    """많이 나온 글을 고르고, 모두 다르면 자리마다 투표하고, 정할 수 없으면 None인지 확인한다."""
    assert vote(['(-2)^3', '(-2)^2', '(-2) ^3']) == '(-2)^3'
    assert vote(['3/10×2^3÷6/5', '3/10×2^2÷6/5', '3/10×2^3÷8/5', ]) == '3/10×2^3÷6/5'
    assert vote(['2^3', '2^2']) is vote(['2^3']) is vote([]) is vote(['1', '2', '3']) is vote(['1', '22', '333']) is None


def test_vote_solved():
    """한글 옆의 글자만 다르게 읽히면 계산기가 푸는 글로 정하고, 푸는 글이 하나뿐이거나 식이 갈리면 None인지 확인한다. 132쪽 19번에서 찾았다."""
    good = '비례식 (x-1):3=(x+2):6을 만족시키는 x의 값을 구하시오.'
    bad = [good.replace('x의', 'r의'), good.replace('x의', 't씩'), good.replace('x의 ', '것\n')]
    assert vote_solved([bad[0], good, bad[1], good]) == vote_solved([*bad, good, good]) == good
    assert vote_solved([*bad, good]) is vote_solved(bad) is vote_solved([good]) is None
    assert vote_solved([good, good, bad[0].replace('3', '8'), bad[1].replace('6', '5')]) is None
    assert vote_solved(['2x=8', '2x=3', '2x=81']) is None and vote_solved(['2x=8', '2x=3', '2x=8']) == '2x=8'


def test_vote_words():
    """한글이 조금 다르게 읽혀도 수와 식이 같으면 띄어쓰기가 있는 글에서 고르고, 수가 다르거나 글이 많이 다르면 None인지 확인한다."""
    one, two, three = STORY, STORY.replace('염소가', '엽소가'), STORY.replace('세어', '셰어')
    assert vote_words([two, one, three]) == one and vote_words([one.replace('28', '26'), two, three]) == two
    assert vote_words([one, one.replace('28', '26'), one]) == one
    assert vote_words([one.replace('28', '26'), two.replace('28', '2'), three.replace('10', '1')]) is None
    assert vote_words(['가나다라 10마리', '전혀 다른 글이다 10', '아무 관계가 없는 문장 10']) is None


def test_vote_text():
    """객관식은 본문과 선택지를 따로 투표해 합치고, 정하지 못한 선택지는 하나까지만 비워 두는지 확인한다."""
    assert vote_text([CHOICES.replace('2x=8', '2x=6'), CHOICES.replace('3x=9', '3x=0'), CHOICES]) == CHOICES
    split = [CHOICES.replace('2x=8', '2x=6'), CHOICES.replace('2x=8', '2x=3'), CHOICES]
    assert split_multiple(vote_text(split)).choices == ('x+1=3', '', 'x-1=4', '3x=9', 'x=1')
    assert vote_text([text.replace('3x=9', f'3x={index}') for index, text in enumerate(split)]) is None


@pytest.mark.parametrize('text,answer,settled', [
    (None, '3', False), ('2x=8', '4', True), ('2x=8', None, False), (STORY, None, True), (CHOICES, None, True), (CHOICES.replace('2x=8', ''), None, False)])
def test_is_settled(text, answer, settled):
    """답을 사진에서 따로 찾는 문제는 글만 정해지면 멈추고, 못 읽은 선택지가 있으면 더 읽는지 확인한다."""
    assert is_settled(text, answer) == settled


def test_long_problem(config):
    """문장 문제와 객관식은 글만 정하고 답은 남겨 두며, 지수가 있는 흐린 객관식은 다시 확인하게 하는지 확인한다."""
    assert read_all(shots(30, 29, 28), [f'12 {STORY}'] * 3, config) == (Reading(STORY, None, UNREAD), 3)
    assert read_all(shots(30, 29, 28), [f'12 {CHOICES}'] * 3, config) == (Reading(CHOICES, None, UNREAD), 3)
    assert read_all(shots(20, 19, 18), ['12 ' + CHOICES.replace('2x', 'x^2')] * 3, config)[0].reason == '지수가 흐림'


def test_erased_number(config):
    """객관식만 답 번호를 지운 사진으로 읽고, 지울 것이 없으면 한 번만 읽으며, 선택지까지 지워졌으면 그대로 읽은 글을 쓰는지 확인한다. 139쪽 02번에서 찾았다."""
    def read(taken, plain, erased, clean=lambda shot: shot.image + 1):
        """그대로의 사진과 지운 사진에서 읽힐 글을 정해 (문제 글, 읽은 횟수)를 반환한다."""
        calls = []
        text = read_shots(taken, 12, lambda image, _: calls.append(1) or '12 ' + (erased if image.any() else plain), config, clean).text
        return text, len(calls)

    taken, stuck, lost = shots(30, 29, 28), CHOICES.replace('x=1', 'x=12'), CHOICES.replace('②2x=8\n', '')
    assert read(taken, stuck, CHOICES) == (CHOICES, 4)
    assert read(taken, CHOICES, '', lambda shot: shot.image) == (CHOICES, 3) and read(taken, '2x=8\nx=4', '') == ('2x=8', 3)
    assert read(taken, CHOICES, lost) == (CHOICES, 6)


def test_read_more_when_split(config):
    """세 장이 같으면 멈추고, 갈리면 다섯 장까지 읽는지 확인한다."""
    taken = shots(30, 29, 28, 27, 26, 25)
    good, bad = '12 2x=8\nx=4', '12 2x=\nx=4'
    assert read_all(taken, [good] * 6, config) == (Reading('2x=8', '4', ''), 3)
    assert read_all(taken, [good, '12 2x=3\nx=4', '12 2x=81\nx=4', good, good], config) == (Reading('2x=8', '4', ''), 5)
    assert read_all(taken, [bad, bad, good, good, good], config) == (Reading('2x=8', '4', ''), 4)  # 끊긴 식은 뺀다
    assert read_all(taken, ['12 1', '12 22', '12 333', '12 4444', '12 5'], config)[0].reason == '사진마다 다르게 읽힘'


def test_blank_needs_every_photo(config):
    """연필 답이 일부 사진에서만 읽히면 그 답을 쓰고, 다섯 장 모두 비었을 때만 안 풂으로 정하는지 확인한다."""
    taken, empty, written = shots(30, 29, 28, 27, 26, 25), '12 x+5=3 ( )', '12 x+5=3 (0)'
    assert read_all(taken, [empty] * 6, config) == (Reading('x+5=3', '', ''), 5)
    assert read_all(taken, [empty, empty, empty, written, written], config) == (Reading('x+5=3', 'O', ''), 5)
    assert read_all(taken[:3], [empty] * 3, config)[0].answer is None  # 세 장만으로는 안 풂으로 정하지 않는다
    assert read_all(taken, [empty] * 4 + [written], config)[0] == Reading('x+5=3', None, '답을 정하지 못함')


@pytest.mark.parametrize('answers,last,expected', [
    (['6', '6', '7'], False, '6'), (['6', '7'], True, None), (['6', None, '6'], False, '6'), ([None, None], True, None),
    (['', '', ''], False, None), (['', ''], True, ''), ([''], True, None), (['', '', None], True, None)])
def test_vote_answer(answers, last, expected):
    """두 장 이상에서 같게 읽힌 답만 쓰고, 못 읽은 것과 안 푼 것을 구분하는지 확인한다."""
    assert vote_answer(answers, last) == expected

@pytest.mark.parametrize('sharps,texts,reason', [
    ((30, 29, 28, 27), ['12 2^3'] * 4, ''), ((20, 19, 18, 17), ['12 2^2'] * 4, '지수가 흐림'), ((30, 29, 28), ['12 2+3'] * 3, '답을 정하지 못함'),
    ((20, 19, 18, 17), ['12 2+3'] * 4, ''), ((30, 29, 28, 27), ['12 13-4'] * 4, ''), ((30, 29, 28), ['12 ((1+2)'] * 3, '괄호 짝이 안 맞음'),
    ((30, 29, 28), ['12 2+3\n\n13-(x+2)'] * 3, '읽은 사진이 모자람'), ((30,), ['12 2+3'], '읽은 사진이 모자람'), ((30, 29), ['12 2+3', ''], '읽은 사진이 모자람')])
def test_reason(config, sharps, texts, reason):
    """모두 같게 읽었어도 흐린 지수나 짝이 안 맞는 괄호, 섞인 다음 문제, 모자란 사진은 다시 확인하게 하는지 확인한다."""
    assert read_all(shots(*sharps), texts, config)[0].reason == reason


def test_keeps_work(config):
    """사진마다 읽은 학생 풀이를 남기고, 인쇄된 설명이 섞인 풀이는 비우는지 확인한다."""
    written, printed = '12 2x+1=9\n2x=8\nx=4', '12 2x+1=9\n양변에서 1을 빼면\n2x=8'
    assert read_shots(shots(30, 29, 28), 12, lambda *_: written, config).works == ['2x=8\nx=4'] * 3
    assert read_shots(shots(30, 29, 28), 12, lambda *_: printed, config).works == [''] * 3


def test_long_sentence():
    """묻는 말이 없는 긴 문장도 수와 식이 같으면 한글 한두 글자가 다르게 읽힌 사진끼리 정하는지 확인한다."""
    texts = ['어떤 수 x의 3배에서 5를 뻗 값은 x의 2배에 1을 더한 값과 같다.', '어떤 수 x의 3배에서 5를 뺀 값은 x의 2배에 1을 더한 값과 같다.', '어떤 수 x의 3배에서 5를 뺀 값은 x의 2매에 1을 더한 값과 같다.']
    assert vote_text(texts) == texts[1] and vote_text([texts[0], texts[1].replace('5', '6'), texts[2].replace('5', '7')]) is None


def test_enough(config):
    """더 읽지 않아도 된다고 하면 두 장만 읽고, 무언가 쓰여 있었는지를 답에 남기는지 확인한다."""
    def stop(texts):
        """두 장부터 멈추라고 하고 (읽은 횟수, 문제, 답, 이유)를 반환한다."""
        calls = []
        reading = read_shots(shots(30, 29, 28, 27), 12, lambda *_: calls.append(1) or texts[len(calls) - 1], config, enough=lambda pairs: True)
        return len(calls), reading.text, reading.answer, reading.reason
    assert stop(['12 3+4'] * 4) == (2, '3+4', '', UNREAD) and stop(['12 3+4', '12 3+4\n7', '', ''])[2] is None
