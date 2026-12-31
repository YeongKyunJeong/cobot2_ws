"""채점 결과를 들려줄 문장과, 사진에서 못 찾은 번호의 처리를 확인한다."""
from pathlib import Path

import numpy as np
import pytest
import yaml

from assistant_ai import page_grader
from assistant_ai.grade import UNFINISHED, Grade
from assistant_ai.page_grader import MISSING, PageGrader
from assistant_ai.page_number import Foot
from assistant_ai.problems import Problem
from assistant_ai.reading import to_speech
from assistant_ai.report import count_problems, feedback, list_numbers, summarize

STATES = {'O': ('CORRECT', ''), 'X': ('INCORRECT', ''), '_': ('BLANK', ''), '?': ('UNCERTAIN', '사진마다 다르게 읽힘'),
          '!': ('UNCERTAIN', '풀 수 없는 문제'), '-': ('UNCERTAIN', MISSING), '~': ('UNCERTAIN', UNFINISHED)}


def page(marks):
    """'OX_?!-'처럼 적은 결과를 1번부터의 {번호: Grade}로 바꾼다."""
    return {number: Grade(state, '비밀', reason) for number, (state, reason) in enumerate((STATES[mark] for mark in marks), 1)}


@pytest.mark.parametrize('count,expected', [
    (1, '한 문제'), (9, '아홉 문제'), (10, '열 문제'), (11, '열한 문제'), (20, '스무 문제'), (21, '스물한 문제'), (30, '서른 문제')])
def test_count_problems(count, expected):
    """문제 수를 우리말로 세는지 확인한다."""
    assert count_problems(count) == expected


@pytest.mark.parametrize('numbers,expected', [
    ([7], '7번은'), ([6, 1], '1번과 6번은'), ([1, 3, 6], '1번, 3번, 6번은'), ([4, 5, 6], '4번부터 6번까지는'),
    ([1, 5, 6, 7, 9], '1번, 5번부터 7번까지, 9번은'), ([1, 5, 6, 7], '1번, 5번부터 7번까지는'), ([1, 2, 5, 6], '1번, 2번, 5번, 6번은')])
def test_list_numbers(numbers, expected):
    """이어진 번호를 묶고 조사를 맞게 붙이는지 확인한다."""
    assert list_numbers(numbers) == expected


@pytest.mark.parametrize('marks,expected', [
    ('?O_OO?XOO', '채점했어요. 아홉 문제 중 다섯 문제를 맞았어요. 7번은 틀렸고, 3번은 안 풀었어요. 1번과 6번은 글씨를 확실히 못 읽었어요. 다시 확인해 주세요.'),
    ('O' * 20, '채점했어요. 스무 문제를 모두 맞았어요.'),
    ('XXX', '채점했어요. 세 문제 중 맞은 문제가 없어요. 1번부터 3번까지는 틀렸어요.'),
    ('OO__', '채점했어요. 네 문제 중 두 문제를 맞았어요. 3번과 4번은 안 풀었어요.'),
    ('O!-', '채점했어요. 세 문제 중 한 문제를 맞았어요. 2번과 3번은 채점하지 못했어요.'),
    ('O~!', '채점했어요. 세 문제 중 한 문제를 맞았어요. 2번은 아직 답을 안 썼어요. 3번은 채점하지 못했어요.')])
def test_summarize(marks, expected):
    """정한 문장으로 요약하고 정답을 말하지 않는지 확인한다."""
    text = summarize(page(marks))
    assert text == expected and '비밀' not in to_speech(text)


def test_spoken():
    """음성으로 바꿨을 때 번호는 한자어, 개수는 우리말로 읽는지 확인한다."""
    assert to_speech(summarize(page('OX' + 'O' * 8))) == '채점했어요. 열 문제 중 아홉 문제를 맞았어요. 이번은 틀렸어요.'


def test_feedback():
    """문항마다 이유에 맞는 말을 하고 정답은 넣지 않는지 확인한다."""
    said = [feedback(grade) for grade in page('OX_?!-~').values()]
    assert len(set(said)) == 7 and not any('비밀' in text for text in said)


@pytest.fixture
def config():
    """실제 설정 파일을 읽는다."""
    return yaml.safe_load((Path(__file__).parents[1] / 'vision/problems.yaml').read_text())


def collect(monkeypatch, config, photos, side='left'):
    """photos에 적은 (쪽, 번호, 온전한지) 목록이 사진마다 보인 것처럼 PageGrader에 넣는다."""
    def find(image, read, settings, given, read_marks):
        """사진 대신 정해 둔 문제를 돌려준다."""
        assert given == side
        return [(Problem(number, page, (0, 0, 400, 60), (10, 10, 36, 30), whole), np.zeros((60, 400, 3), np.uint8))
                for page, number, whole in next(taken)]
    taken = iter(photos)
    monkeypatch.setattr(page_grader, 'cut_problems', find)
    grader = PageGrader(lambda image, length: 'x+1=3 x=2', config, side)
    for index in range(len(photos)):
        grader.add(np.zeros((720, 1280, 3), np.uint8), str(index))
    return grader


def test_numbers(monkeypatch, config):
    """한 장에서만 보인 번호와 옆쪽 번호는 버리고, 중간에 빠졌거나 잘리기만 한 번호는 남기는지 확인한다."""
    usual = [(0, 1, True), (0, 2, True), (0, 4, True), (0, 5, False), (1, 7, True)]
    grader = collect(monkeypatch, config, [usual + [(0, 27, True)]] + [usual] * 4)
    assert list(grader.numbers(0)) == [1, 2, 3, 4, 5] and not grader.numbers(1)
    graded = {number: (grade.state, grade.reason) for number, (_, grade) in grader.grade(0).items()}
    assert graded == {**dict.fromkeys((1, 2, 4), ('CORRECT', '')), **dict.fromkeys((3, 5), ('UNCERTAIN', MISSING))}


@pytest.mark.parametrize('fake, last', [(52, 9), (36, 9), (13, 9), (11, 11)])
def test_written_number(monkeypatch, config, fake, last):
    """풀이에 쓴 수가 여러 장에서 번호로 읽혀도(130쪽의 52, 132쪽의 36) 그 쪽의 마지막 번호로 보지 않는지 확인한다.

    번호가 이어지면 적게 보였어도 진짜로 본다. 페이지 끝의 문제는 원래 몇 장에만 나온다.
    """
    usual = [(0, number, True) for number in range(1, 10)]
    grader = collect(monkeypatch, config, [usual + [(0, fake, True)]] * 4 + [usual] * 12)
    assert list(grader.numbers(0)) == list(range(1, last + 1))


def test_far_numbers_seen_often(monkeypatch, config):
    """사이의 번호를 여럿 놓쳤어도, 떨어진 번호가 다른 번호만큼 자주 보였으면 진짜로 보는지 확인한다."""
    grader = collect(monkeypatch, config, [[(0, 1, True), (0, 2, True), (0, 8, True)]] * 5)
    assert list(grader.numbers(0)) == list(range(1, 9))


def test_read_ahead(monkeypatch, config):
    """로봇이 지나간 문제만 미리 읽고, 채점할 때 같은 사진을 다시 읽지 않으며 결과가 같은지 확인한다."""
    photos = [[(0, 1, True)]] * 3 + [[(0, 2, True)]] * 3
    plain, grader, read = collect(monkeypatch, config, photos), collect(monkeypatch, config, photos), []
    for index in range(6):  # 가짜 사진이 모두 같으면 처음부터 한 번만 읽으므로 다르게 만든다
        for one in (plain, grader):
            shots = one.shots[0, 1 + index // 3]
            shots[index % 3] = shots[index % 3]._replace(image=np.full((60, 400, 3), index, np.uint8))
    grader.read = lambda image, length: read.append(length) or 'x+1=3 x=2'
    assert grader.read_ahead() and grader.ahead == {(0, 1): 3} and len(read) == 3
    assert not grader.read_ahead() and len(read) == 3
    assert grader.grade(0) == plain.grade(0) and read.count(600) == 6


def test_read_once(config):
    """사진 하나를 주면 글 하나, 목록을 주면 글 목록을 받고, 이미 읽은 사진은 다시 읽지 않는지 확인한다."""
    calls = []
    grader = PageGrader(lambda image, length: calls.append(image) or ([str(one[0, 0, 0]) for one in image] if isinstance(image, list) else str(image[0, 0, 0])), config)
    one, two, three = (np.full((4, 4, 3), value, np.uint8) for value in (1, 2, 3))
    assert grader.read_once(one, 200) == '1' and grader.read_once([two, one, three, two], 200) == ['2', '1', '3', '2']
    assert grader.read_once([one, two], 200) == ['1', '2'] and grader.read_once([], 200) == []
    assert [len(call) if isinstance(call, list) else 1 for call in calls] == [1, 2]


def test_foot(monkeypatch, config):
    """쪽 번호가 보인 사진에는 그 줄의 자리를 적어 두고, 읽기 전에 그 줄을 지우는지 확인한다."""
    line, wiped = (0, 50, 300, 64), []
    monkeypatch.setattr(page_grader, 'cut_foot', lambda image, side, name, config, marks: Foot(image, 1, name, line) if name == '1' else None)
    monkeypatch.setattr(page_grader, 'wipe_feet', lambda shots, config: wiped.append([shot.foot for shot in shots]) or shots)
    grader = collect(monkeypatch, config, [[(0, 1, True)]] * 3)
    grader.grade(0)
    assert wiped == [[None, line, None]]


def test_floor(monkeypatch, config):
    """문장 문제의 답을 찾을 때 아래 문제까지 내려가지 않도록, 같은 단에서 바로 아래 번호가 시작하는 줄을 남기는지 확인한다."""
    boxes = {1: (0, 0, 400, 200), 2: (0, 190, 400, 400), 3: (420, 0, 800, 300)}
    problems = [(Problem(number, 0, box, (box[0] + 10, box[1] + 20, box[0] + 36, box[1] + 40), True), np.zeros((box[3] - box[1], 400, 3), np.uint8))
                for number, box in boxes.items()]
    monkeypatch.setattr(page_grader, 'cut_problems', lambda *_: problems)
    grader = PageGrader(lambda *_: '', config)
    grader.add(np.zeros((720, 1280, 3), np.uint8), '0')
    assert {number: shots[0].floor for (_, number), shots in grader.shots.items()} == {1: 210, 2: 720, 3: 720}


def test_empty_page(monkeypatch, config):
    """문제가 하나도 안 보이면 빈 결과를 반환하는지 확인한다."""
    assert collect(monkeypatch, config, [[]] * 5).grade(0) == {}
