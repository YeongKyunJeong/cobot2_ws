"""선택지가 빠졌는지 세고 다시 읽는 계산을 OCR 없이 확인한다."""
from pathlib import Path

import cv2
import numpy as np
import pytest
import yaml

from assistant_ai.choices import read_problem, split_choices

ALL = '① 1 ② 2 ③ 3\n④ 4 ⑤ 5'


@pytest.fixture
def config():
    """실제 설정 파일을 읽는다."""
    return yaml.safe_load((Path(__file__).parents[1] / 'vision/problems.yaml').read_text())


@pytest.fixture
def image():
    """왼쪽 끝에 글씨가 네 줄 있는 문제 사진이다."""
    paper = np.full((300, 400, 3), 200, np.uint8)
    for y in (50, 110, 170, 230):
        cv2.putText(paper, 'abcd', (15, y), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (60, 60, 60), 2)
    return paper


def read_with(image, config, *texts):
    """차례로 texts가 읽힌다고 하고 (결과, 읽은 횟수)를 반환한다."""
    calls = []
    result = read_problem(image, 20, lambda part: calls.append(part) or texts[len(calls) - 1], config)
    return result, len(calls)


def test_split_choices():
    """끝에 이어진 선택지만 나누고, 문제 중간의 동그라미 숫자는 문제 글로 두는지 확인한다."""
    assert split_choices('07\n② 법칙\n값은?\n' + ALL) == ('07\n② 법칙\n값은?', ALL)
    assert split_choices(r'\(\textcircled{1}-3\)') == ('', r'\(①-3\)')
    assert split_choices('78-02 (-3)+5') == ('78-02 (-3)+5', '')


def test_read_once_when_complete(image, config):
    """선택지가 다 있거나 없는 문제는 한 번만 읽는지 확인한다."""
    assert read_with(image, config, '06\n' + ALL) == (('06\n' + ALL, True), 1)
    assert read_with(image, config, '02 3+4') == (('02 3+4', True), 1)


def test_read_missing_choice_again(image, config):
    """빠진 선택지가 있으면 아래 줄부터 넓혀 읽고, 문제 글은 처음 읽은 것을 쓰는지 확인한다."""
    result, count = read_with(image, config, '06 값은?\n② 2 ③ 3\n④ 4 ⑤ 5', '④ 4 ⑤ 5', ALL)
    assert result == ('06 값은?\n' + ALL, True) and count == 3


def test_still_missing(image, config):
    """다시 읽어도 빠져 있으면 온전하지 않다고 알리는지 확인한다."""
    (text, whole), count = read_with(image, config, *['06\n② 2 ③ 3'] * 9)
    assert text == '06\n② 2 ③ 3' and not whole and count <= 1 + config['choice_rows']
