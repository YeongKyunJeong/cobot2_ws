"""문제 글에서 물음만 떼고, 보기와 선택지까지 있는 글을 보관했다가 찾는지 확인한다."""
import pytest

from assistant_ai import problem_store
from assistant_ai.equation import split_ask
from assistant_ai.problem_store import ProblemStore, add_notice, cut_printed, cut_question


@pytest.mark.parametrize('text,question', [
    ('다음 중 짝수는?\n①1\n②2\n③3\n④5\n⑤7', '다음 중 짝수는?'),
    ('다음 보기 중 짝수의 개수는?\n• 보기 •\n4, 7\n①1\n②2\n③3\n④4\n⑤5', '다음 보기 중 짝수의 개수는?'),
    ('다음 중 옳은 것을 모두 고르시오.\nㄱ. 2는 소수이다.\nㄴ. 9는 소수이다.', '다음 중 옳은 것을 모두 고르시오.'),
    ('ㄱ. 3x=6 ㄴ. 2+3=5', 'ㄱ. 3x=6 ㄴ. 2+3=5'), ('자음 ㄱ. 하나만 있는 글', '자음 ㄱ. 하나만 있는 글'),
    ('x+5=8', 'x+5=8'), ('두 수의 합이 9일 때, 두 수를 구하시오.', '두 수의 합이 9일 때, 두 수를 구하시오.')])
def test_cut_question(text, question):
    """선택지와 보기 상자만 빠지고 다른 문제는 그대로인지 확인한다."""
    assert cut_question(text) == question


def test_cut_printed():
    """소문항 뒤에 학생이 쓴 줄은 빠지는지 확인한다."""
    text = '어떤 수의 2배가 8이다. 물음에 답하시오.\n(1) 식을 세우시오.\n2x=8\n(2) 어떤 수를 구하시오.\n4'
    assert '2x=8' not in cut_printed(text) and cut_printed(text).endswith('(2) 어떤 수를 구하시오.')


def test_add_notice():
    """모르는 안내문은 인쇄된 글을, 아는 안내문은 정해 둔 말을 붙이고, 안내문이 없으면 그대로인지 확인한다."""
    assert add_notice('-3', 'other', '다음 수의 절댓값을 구하시오') == '-3 (다음 수의 절댓값을 구하시오)' and add_notice('-3', '', '') == '-3'
    assert split_ask(add_notice('84', 'factor', '다음 수를 소인수분해하시오')) == ('84', 'factor')


def make_row(candidate_id, number, question, full):
    """보관할 한 줄을 만든다."""
    return {'id': candidate_id, 'page': '9', 'number': number, 'question': question, 'full': full}


def test_store(tmp_path, monkeypatch):
    """채점 번호로 찾고, 예전 문제는 번호와 물음으로 찾으며, 오래된 것부터 버리는지 확인한다."""
    store = ProblemStore(tmp_path / 'runs/texts.json')
    assert store.load() == [] and store.find('a/1', '1', '물음') == '물음'
    store.save([make_row('a/1', '1', '짝수는?', '짝수는? ①1'), make_row('a/2', '2', '홀수는?', '홀수는? ①2')])
    assert store.find('a/1', '1', '짝수는?') == '짝수는? ①1' and store.find('', '2', '홀수는?') == '홀수는? ①2'
    assert store.find('', '1', '소수는?') == '소수는?'  # 못 찾으면 받은 물음 그대로다
    monkeypatch.setattr(problem_store, 'MOST', 2)
    store.save([make_row('b/1', '1', '소수는?', '소수는? ①3')])
    assert [row['id'] for row in store.load()] == ['a/2', 'b/1']
    (tmp_path / 'runs/texts.json').write_text('{깨진')
    assert store.load() == []
