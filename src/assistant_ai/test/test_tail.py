"""문장 문제의 마지막 답만 잘라 읽는 계산을 OCR 없이 확인한다."""
from pathlib import Path

import cv2
import numpy as np
import pytest
import yaml

from assistant_ai.tail import find_top, read_final, read_tail
from assistant_ai.vote import Shot


@pytest.fixture
def config():
    """실제 설정 파일을 읽는다."""
    return yaml.safe_load((Path(__file__).parents[1] / 'vision/problems.yaml').read_text())


def shots(count=5, floor=400):
    """글씨가 네 줄 있는 문제 사진 count장을 만든다. 문제 칸은 y=60~220이고 floor는 아래 문제가 시작하는 줄이다."""
    photo = np.full((400, 500, 3), 200, np.uint8)
    for y in (90, 130, 170, 205):
        cv2.putText(photo, 'abcd abcd', (65, y), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (60, 60, 60), 2)
    return [Shot(photo[60:220, 50:450], 20, 26, 40 - index, str(index), None, photo, (50, 60, 450, 220), (60, 70, 86, 90), floor) for index in range(count)]


def test_read_tail(config):
    """맨 아래 줄부터 거슬러 올라가 마지막 물음이 나올 때까지 읽고, 그 뒤에 쓴 글만 주는지 확인한다."""
    sizes, texts = [], iter(['x=3', '(2) 어떤 수를 구하시오.\nx=3'])
    assert read_tail(shots()[0], lambda part: sizes.append(part.shape[0]) or next(texts), config) == 'x=3'
    assert len(sizes) == 2 and sizes[0] < sizes[1]
    assert read_tail(shots()[0], lambda _: '알 수 없는 글', config) is None
    assert read_tail(shots()[0], lambda _: '어떤 수를 구하시오.\n일의 자리의 숫자가 5인 두 자리의 자연수가 있다.', config) is None  # 아래 문제의 글


def test_room_below(config):
    """아래에 다른 문제가 없을 때만 문제 칸보다 더 아래까지 보는지 확인한다."""
    seen = []
    for floor in (400, 225):
        read_tail(shots(floor=floor)[0], lambda part: seen.append(part.shape[0]) or '구하시오.', config)
    assert seen[0] - seen[1] == (config['tail_room'] * 20 - 5) * config['tail_scale']


def test_find_top(config):
    """자르는 선에 글씨가 걸리면 그 위의 빈 곳까지 올리는지 확인한다. 141쪽 18번에서 물음 옆에 크게 쓴 '소:8마리'가 빠졌다."""
    low, high = config['tail_top']
    ink = np.zeros((300, 400), np.uint8)
    ink[200:216, 10:100:4] = 1  # 읽을 줄
    ink[100:299, 390:392] = ink[184:187, 180:350] = 1  # 상자의 테두리는 걸려도 올리지 않는다
    assert find_top(ink, 200, 20, config) == 200 - low * 20
    ink[180:210, 150:160] = 1  # 옆에 크게 쓴 답이 선에 걸렸다
    assert find_top(ink, 200, 20, config) == 180 - config['tail_gap'] * 20
    ink[165:176, 200:210] = 1  # 올린 선에 윗줄이 걸리면 그 위까지 올리되 끝없이 올리지는 않는다
    assert find_top(ink, 200, 20, config) == 200 - high * 20


def test_read_final(config):
    """세 장이 같으면 멈추고, 쓴 것이 없으면 '', 읽을 수 없으면 None을 사진마다 남기는지 확인한다. 쓴 글도 그대로 준다."""
    def values(text):
        """사진마다 답으로 본 수만 모은다."""
        return [answer for answer, _ in read_final(shots(), text, config)]

    assert values(lambda _: '각각 몇 마리인지 구하시오.\n소: 8마리\n닭: 5마리') == ['소 8, 닭 5'] * 3
    assert values(lambda _: '구하시오.') == [''] * 5
    texts = iter(['구하시오. 3', '구하시오. 가나', '구하시오. 3', '구하시오. 24 26 28', '구하시오. 3'])
    assert values(lambda _: next(texts)) == ['3', None, '3', '24, 26, 28', '3']
    assert [final for _, final in read_final(shots(), lambda _: '몇 사분면인지 구하시오. 제2사분면', config)] == ['제2사분면'] * 3


def test_below_question(config):
    """물음 아래에 인쇄된 수는 답에서 빼고, 어디까지 인쇄된 것인지 모르면 읽지 못한 것으로 두는지 확인한다."""
    question = '다음 수 중 정수의 개수를 구하시오.\n-3, 2.5, 0, 7/2, 4'
    for below, answer in (('-3, 2.5, 0, 7/2, 4\n3', '3'), ('-3, 2.5, 0, 7/2, 4', ''), ('-3, 25, 0, 7/2, 4\n3', '3'), ('3', None)):
        assert read_final(shots(), lambda _, below=below: f'정수의 개수를 구하시오.\n{below}', config, question)[0][0] == answer
