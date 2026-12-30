"""선명한 사진을 고르고 읽은 글로 투표하는 계산을 OCR 없이 확인한다."""
from pathlib import Path

import cv2
import numpy as np
import pytest
import yaml

from assistant_ai.problems import Problem
from assistant_ai.vote import Shot, make_shot, pick_shots, read_shots, tidy, vote


@pytest.fixture
def config():
    """실제 설정 파일을 읽는다."""
    return yaml.safe_load((Path(__file__).parents[1] / 'vision/problems.yaml').read_text())


def shots(*sharps, wide=26):
    """선명도만 다른 사진 목록을 만든다."""
    return [Shot(None, 20, wide, sharp, str(sharp)) for sharp in sharps]


def read_all(taken, texts, config):
    """선명한 순서로 texts가 읽힌다고 하고 (결과, 읽은 횟수)를 반환한다."""
    calls = []
    return read_shots(taken, 12, lambda *_: calls.append(1) or texts[len(calls) - 1], config), len(calls)


def test_sharp_photo_first(config):
    """흐린 사진과 옆에서 찍혀 폭이 눌린 사진을 뒤로 미루거나 빼는지 확인한다."""
    paper = np.full((60, 400, 3), 200, np.uint8)
    cv2.putText(paper, '12 (-2) x 3', (10, 35), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (60, 60, 60), 2)
    problem = Problem(12, 0, (100, 100, 500, 160), (110, 120, 136, 137), True)
    blurred = cv2.GaussianBlur(paper, (0, 0), 2)
    dark = (paper * 0.6).astype(np.uint8)
    clear, blur, shade = (make_shot(problem, image, '') for image in (paper, blurred, dark))
    assert clear.sharp > 1.5 * blur.sharp and abs(shade.sharp / clear.sharp - 1) < 0.1
    squeezed = Shot(None, 20, 20, 99, 'squeezed')
    assert [shot.sharp for shot in pick_shots([*shots(20, 30, 25), squeezed], config)] == [30, 25, 20]


@pytest.mark.parametrize('number,raw,expected', [
    (12, r'12 \(\left(-\frac{3}{10}\right) \times (-2)^{3} \div \left(+\frac{6}{5}\right)\)', '(-3/10)×(-2)^3÷(+6/5)'),
    (5, '[05~08] 다음 일차방정식을 푸시오\n05 7x-6=4x', '7x-6=4x'),
    (4, '04 -x(x+5)=5-x² ( )\n[05~08] 다음 일차방정식을 푸시오', '-x(x+5)=5-x^2'),
    (5, '053', '3'), (19, r'197-\frac{9}{16}\)', '7-9/16'),
    (16, '16 13+2 ___\n80 \\(\\quad\\) \\(\\underline{\\text{Ⅱ. 정수}}\\)', '13+2'),
    (15, r'15 \(\frac{x+6}{4}=\frac{7x-3}{8}\)', '(x+6)/4=(7x-3)/8'),
    (12, r'12 \frac{6}{5}x=\frac{1}{2}x+7', '(6/5)x=(1/2)x+7'),
    (20, '20 상수 a의 값을 구하시오.\n맞힌 개수 개', '상수 a의 값을 구하시오.')])
def test_tidy(number, raw, expected):
    """번호, 안내문, 답 쓰는 칸, 쪽 번호를 지우고 표기를 통일하는지 확인한다."""
    assert tidy(raw, number) == expected


def test_vote():
    """많이 나온 글을 고르고, 모두 다르면 자리마다 투표하고, 정할 수 없으면 None인지 확인한다."""
    assert vote(['(-2)^3', '(-2)^2', '(-2) ^3']) == '(-2)^3'
    assert vote(['3/10×2^3÷6/5', '3/10×2^2÷6/5', '3/10×2^3÷8/5', ]) == '3/10×2^3÷6/5'
    assert vote(['2^3', '2^2']) is vote(['2^3']) is vote([]) is vote(['1', '2', '3']) is vote(['1', '22', '333']) is None


def test_read_more_when_split(config):
    """세 장이 같으면 멈추고, 갈리면 다섯 장까지 읽는지 확인한다."""
    taken = shots(30, 29, 28, 27, 26, 25)
    assert read_all(taken, ['12 1+2'] * 6, config) == (('1+2', ''), 3)
    assert read_all(taken, ['12 1+2', '12 1', '12 1+23', '12 1+2', '12 1+2'], config) == (('1+2', ''), 5)
    assert read_all(taken, ['12 1', '12 22', '12 333', '12 4444', '12 5'], config)[0][1] == '사진마다 다르게 읽힘'


@pytest.mark.parametrize('sharps,texts,reason', [
    ((30, 29, 28), ['12 2^3'] * 3, ''), ((20, 19, 18), ['12 2^2'] * 3, '지수가 흐림'),
    ((20, 19, 18), ['12 2+3'] * 3, ''), ((30, 29, 28), ['12 ((1+2)'] * 3, '괄호 짝이 안 맞음'),
    ((30,), ['12 2+3'], '읽은 사진이 모자람'), ((30, 29), ['12 2+3', ''], '읽은 사진이 모자람')])
def test_reason(config, sharps, texts, reason):
    """모두 같게 읽었어도 흐린 지수나 짝이 안 맞는 괄호, 모자란 사진은 다시 확인하게 하는지 확인한다."""
    assert read_all(shots(*sharps), texts, config)[0][1] == reason
