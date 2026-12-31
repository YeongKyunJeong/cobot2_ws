"""선택지가 빠졌는지 세고 다시 읽는 계산을 OCR 없이 확인한다."""
from pathlib import Path

import cv2
import numpy as np
import pytest
import yaml

from assistant_ai.choices import fix_marks, is_steps, read_problem, split_choices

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


@pytest.mark.parametrize('root', [r'\sqrt{\frac{7}{5}}', r'√\frac{7}{5}'])
def test_check_read_as_root(root):
    """체크가 겹쳐 제곱근으로 읽힌 번호를 되살리고, 빠진 번호가 없거나 어느 번호인지 모르면 그대로 두는지 확인한다."""
    assert fix_marks(f'① 1\n④ 4\n{root}\n③ 3 ⑤ 5') == '① 1\n④ 4\n②\\frac{7}{5}\n③ 3 ⑤ 5'
    for text in (f'{ALL}\n{root}', f'① 1 ③ 3\n{root} ⑤ 5', f'① 1 ③ 3\n{root} {root}\n④ 4 ⑤ 5'):
        assert fix_marks(text) == text


def test_read_once_when_complete(image, config):
    """선택지가 다 있거나 없는 문제는 한 번만 읽는지 확인한다."""
    assert read_with(image, config, '06 값은?\n' + ALL) == (('06 값은?\n' + ALL, True), 1)
    assert read_with(image, config, '02 3+4') == (('02 3+4', True), 1)


STEPS = '06\n\\(x-2=3x+4, x-a=4\\)\n①x-2=3x+4를 풀면\n-2x=6 ∴x=\\boxed{3}\n②\n①에서 구한 해 x=\\boxed{2}을 x-a=4에 대입하면'


def test_printed_steps(image, config):
    """풀이의 순서로 인쇄된 ①과 ②는 선택지로 보지 않아 한 번만 읽고 온전하다고 하는지 확인한다. 130쪽 06번이 이래서 버려졌다."""
    assert is_steps(STEPS) and read_with(image, config, STEPS) == ((STEPS, True), 1)
    assert not is_steps('02 3x+4=1과 해가 같은 것은?\n①3x+4=1 ②x=2') and not is_steps('06 x-2=3x+4\n①x=3 ②x=2') and not is_steps('06 ① -3')


def test_read_missing_choices_again(image, config):
    """선택지가 둘 이상 빠졌으면 아래 줄부터 넓혀 읽고, 문제 글은 처음 읽은 것을 쓰는지 확인한다."""
    result, count = read_with(image, config, '06 값은?\n③ 3\n④ 4 ⑤ 5', '④ 4 ⑤ 5', ALL)
    assert result == ('06 값은?\n' + ALL, True) and count == 3


def test_read_dropped_question_again(image, config):
    """객관식인데 물음표가 없으면 위쪽 줄부터 넓혀 다시 읽고, 끝내 없으면 온전하지 않다고 알리는지 확인한다. 141쪽 13번에서 생긴 일이다."""
    dropped, asked = '13 해가 x=3일 때.', '13 해가 x=3일 때.\n상수 a의 값은?'
    assert read_with(image, config, f'{dropped}\n{ALL}', '13 해가', f'{asked}\n① 1') == ((f'{asked}\n{ALL}', True), 3)
    result, count = read_with(image, config, *[f'{dropped}\n{ALL}'] * 9)
    assert result == (f'{dropped}\n{ALL}', False) and count <= 1 + config['choice_rows']


def test_one_covered_choice(image, config):
    """체크에 가려 하나만 빠졌으면 다시 읽지 않고 그대로 쓰는지 확인한다."""
    text = '06 값은?\n① 1 ② 2 ③ 3\n⑤ 5'
    assert read_with(image, config, text) == ((text, True), 1)


def test_still_missing(image, config):
    """다시 읽어도 빠져 있으면 온전하지 않다고 알리는지 확인한다."""
    (text, whole), count = read_with(image, config, *['06\n② 2 ③ 3'] * 9)
    assert text == '06\n② 2 ③ 3' and not whole and count <= 1 + config['choice_rows']
