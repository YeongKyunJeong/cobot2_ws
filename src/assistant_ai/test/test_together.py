"""여러 문제를 동시에 처리하면서 읽을 사진을 묶는지 확인한다. 모델은 가짜로 바꾼다."""
import pytest

from assistant_ai.together import Together


def make(size=4):
    """받은 묶음을 적어 두고 '사진:길이'를 돌려주는 Together와 그 기록을 반환한다."""
    batches = []

    def read_many(images, length):
        """묶음 하나를 읽은 셈 친다."""
        batches.append((list(images), length))
        if 'bad' in images:
            raise RuntimeError('bad')
        return [f'{image}:{length}' for image in images]
    return Together(read_many, size), batches


@pytest.mark.parametrize('count', [0, 1, 3, 4, 9])
def test_same_as_map(count):
    """일마다 읽는 횟수가 달라도 하나씩 처리한 것과 결과와 순서가 같은지 확인한다."""
    together, _ = make()
    assert together.each(lambda item: [together.read(f'{item}-{turn}', 5) for turn in range(item % 3)], range(count)) == [
        [f'{item}-{turn}:5' for turn in range(item % 3)] for item in range(count)]


def test_batches_repeat():
    """묶음이 size를 넘지 않고, 최대 글자 수가 같은 것끼리 묶이며, 다시 실행해도 똑같이 묶이는지 확인한다."""
    seen = []
    for _ in range(20):
        together, batches = make()
        together.each(lambda item: (together.read(item, 5 + item % 2), together.read(item + 10, 7)), range(4))
        seen.append(batches)
    assert seen[0] == [([0, 2], 5), ([1, 3], 6), ([10, 11, 12, 13], 7)] and all(one == seen[0] for one in seen)


def test_read_list():
    """한 일이 사진 목록을 주면 다른 일의 사진과 이어 size장씩 읽고, 일마다 자기 글만 순서대로 받는지 확인한다."""
    together, batches = make()
    assert together.each(lambda item: together.read([f'{item}{part}' for part in range(item)], 5), [3, 1, 2]) == [['30:5', '31:5', '32:5'], ['10:5'], ['20:5', '21:5']]
    assert batches == [(['30', '31', '32', '10'], 5), (['20', '21'], 5)]


def test_read_alone():
    """each 밖에서 부르면 바로 읽는지 확인한다. 사진 목록은 size장씩 나누어 읽는다."""
    together, batches = make(2)
    assert together.read('a', 3) == 'a:3' and together.read(['a', 'b', 'c'], 3) == ['a:3', 'b:3', 'c:3']
    assert batches == [(['a'], 3), (['a', 'b'], 3), (['c'], 3)]


@pytest.mark.parametrize('work', [lambda together, item: together.read('bad' if item == 2 else item, 5), lambda together, item: 1 // (item - 2)])
def test_error(work):
    """읽기나 일에서 예외가 나면 멈추지 않고 그 예외를 내며, 다음 일은 정상으로 처리하는지 확인한다."""
    together, _ = make()
    with pytest.raises((RuntimeError, ZeroDivisionError)):
        together.each(lambda item: work(together, item), range(30))
    assert together.each(lambda item: together.read(item, 1), 'ab') == ['a:1', 'b:1']
