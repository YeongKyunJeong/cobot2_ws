"""“N번 힌트 주세요”에 채점할 때 받아 둔 힌트로 답하는지 검사한다. 로봇, 카메라, GPU, 마이크를 사용하지 않는다."""
import pytest
from assistant_interfaces.msg import GradeResult
from support import reply, settle
from test_grade_flow import SUMMARY, Desk, room  # noqa: F401  (room은 시험이 쓰는 fixture다)

from assistant_manager.grade_flow import STEP_ASIDE
from assistant_manager.hint_flow import CONFIRM_GRADE, SELECT_HINT
from assistant_manager.question import GRADE_WAIT

LEFT, RIGHT = 'left/20261230_180541', 'right/20261230_180704'


def results(page, **hints):
    """{'n7': '힌트'}처럼 적은 문항의 채점 결과를 만든다. 힌트가 비면 맞은 문제, '?'이면 읽지 못한 문제다."""
    states = {'': 'CORRECT', '?': 'UNCERTAIN'}
    return [GradeResult(candidate_id=f'{page}/{name[1:]}', problem_number=name[1:], problem_text='2x=8', hint=hint.strip('?'),
                        grade_state=states.get(hint, 'INCORRECT')) for name, hint in hints.items()]


@pytest.fixture
def desk():
    """로봇 없이 순서만 보는 작업대를 만든다."""
    return Desk()


def grade(desk, page, **hints):
    """한 쪽의 채점을 끝까지 진행한다."""
    desk.text = '왼쪽 페이지 다 풀었어요' if page == LEFT else '오른쪽 페이지 다 풀었어요'
    start(desk, 'GRADE')
    desk.finish()
    desk.finish(data={'observation_id': page})
    desk.finish(detail=SUMMARY, data={'results': results(page, **hints)})
    assert desk.state.phase == 'SUCCEEDED'


def start(desk, intent, number=''):
    """새 요청을 내고 해석 결과를 넣는다."""
    desk.logic.submit(f'r{len(desk.worker.started)}', 'VOICE', desk.text)
    desk.finish(data={'intent': intent, 'problem_number': number})


def ask(desk, number):
    """힌트를 요청하고 말하게 한 문장을 반환한다. 말하는 단계까지 가지 않았으면 빈 글이다."""
    count = len(desk.steps)
    desk.text = f'{number}번 힌트 주세요'
    start(desk, 'HINT', number)
    return desk.worker.problems[-1] if desk.steps[count:] == ['interpret', 'say'] else ''


def test_hint_is_hidden_until_asked(desk):
    """채점 결과에는 힌트를 싣지 않고, 요청하면 그 문항의 힌트만 화면과 음성으로 알려 주는지 확인한다."""
    grade(desk, LEFT, n2='', n7='이항해 보세요.', n8='나눠 보세요.')
    assert [item.hint for item in desk.state.grades] == ['', '', '']
    assert ask(desk, '7') == '7번 힌트예요. 이항해 보세요.'
    assert (desk.state.phase, desk.state.stage, desk.state.code) == ('GRADING', 'SPEAKING', 'OK')
    assert [(item.problem_number, item.hint) for item in desk.state.grades] == [('7', '이항해 보세요.')]
    assert (desk.state.observation_id, desk.state.problem_number, desk.state.problem_text) == (LEFT, '7', '2x=8')
    desk.finish()
    assert (desk.state.phase, desk.state.code, len(desk.state.grades)) == ('SUCCEEDED', 'OK', 1)


def test_repeated_hint(desk):
    """같은 힌트를 또 부탁하면 다시 말하고 HINT_REPEATED로 구분하는지 확인한다. 끝까지 말하지 못한 힌트는 새 힌트다."""
    grade(desk, LEFT, n7='이항해 보세요.')
    for status, code in (('ABORTED', 'OK'), ('SUCCEEDED', 'OK'), ('SUCCEEDED', 'HINT_REPEATED')):
        assert ask(desk, '7') and desk.state.code == code
        desk.finish(status=status, code='OK' if status == 'SUCCEEDED' else 'SPEAK_FAILED')
    assert (desk.state.phase, desk.state.code) == ('SUCCEEDED', 'HINT_REPEATED')


@pytest.mark.parametrize('number,detail', [('2', '이미 맞은 문제'), ('3', '준비하지 못했어요')])
def test_no_hint(desk, number, detail):
    """맞은 문제와 힌트가 없는 문제를 구분해 알리고 지어내지 않는지 확인한다."""
    grade(desk, LEFT, n2='', n3='?', n7='이항해 보세요.')
    assert not ask(desk, number)
    assert (desk.state.phase, desk.state.code) == ('FAILED', 'NO_HINT') and detail in desk.state.detail


def test_latest_page_first(desk):
    """두 쪽에 같은 번호가 있으면 최근에 채점한 쪽, 한쪽에만 있으면 그 쪽의 힌트인지 확인한다. 다시 채점하면 새 힌트를 쓴다."""
    grade(desk, LEFT, n7='왼쪽 7번', n9='왼쪽 9번')
    grade(desk, RIGHT, n7='오른쪽 7번')
    for number, said in (('7', '오른쪽 7번'), ('9', '왼쪽 9번')):
        assert said in ask(desk, number)
        desk.finish()
    grade(desk, LEFT, n7='다시 푼 7번')
    assert '다시 푼 7번' in ask(desk, '7')


@pytest.mark.parametrize('number', ['', '15'])
def test_asks_number(desk, number):
    """번호가 없거나 채점하지 않은 번호면 힌트가 있는 번호 가운데 고르게 하는지 확인한다."""
    grade(desk, LEFT, n2='', n7='이항해 보세요.', n8='나눠 보세요.')
    assert not ask(desk, number)
    assert desk.state.question == SELECT_HINT and [c.label for c in desk.state.choices] == ['7번', '8번']
    desk.logic.answer(desk.state.task_id, desk.state.prompt_id, '8')
    assert '나눠 보세요.' in desk.worker.problems[-1] and desk.state.problem_number == '8'


def test_all_correct(desk):
    """줄 힌트가 하나도 없는데 번호를 모르면 묻지 않고 알리는지 확인한다."""
    grade(desk, LEFT, n1='')
    ask(desk, '')
    assert (desk.state.phase, desk.state.code) == ('FAILED', 'NO_HINT')


@pytest.mark.parametrize('choice,phase', [('confirm', 'WAITING_USER'), ('cancel', 'CANCELED')])
def test_before_grading(desk, choice, phase):
    """채점 전이면 먼저 채점할지 묻고, 채점하기로 하면 어느 쪽인지 묻는지 확인한다."""
    ask(desk, '7')
    assert desk.state.question == CONFIRM_GRADE
    desk.logic.answer(desk.state.task_id, desk.state.prompt_id, choice)
    assert desk.state.phase == phase and 'scan' not in desk.steps
    assert choice == 'cancel' or (desk.state.intent, desk.state.stage, desk.state.problem_number) == ('GRADE', 'SELECT_PAGE', '')


def test_new_session_forgets(desk):
    """학습 세션이 바뀌면 이전 세션의 힌트를 말하지 않는지 확인한다."""
    grade(desk, LEFT, n7='이항해 보세요.')
    desk.logic.session_id = ''  # 정리를 마치면 세션이 닫힌다
    ask(desk, '7')
    assert desk.state.question == CONFIRM_GRADE


def test_spoken(room):  # noqa: F811
    """실제 통신에서 채점 결과 뒤에 힌트를 한 번 읽고, 없는 힌트는 이유를 읽고, 다시 촬영하지 않는지 확인한다."""
    test = room()
    test.ai.results['grade'] = {'code': 'OK', 'detail': SUMMARY, 'results': results(LEFT, n2='', n7='이항해 보세요.')}
    first = test.end(test.send())
    assert not any(item.hint for item in first.grades)
    for number, said, code in (('7', '7번 힌트예요. 이항해 보세요.', 'OK'), ('2', '2번은 이미 맞은 문제예요.', 'NO_HINT')):
        test.ai.results['interpret'] = {'code': 'OK', 'intent': 'HINT', 'problem_number': number}
        assert test.end(test.send(f'{number}번 힌트 주세요')).code == code and test.spoken[-1] == said
    assert len(test.scans) == len(test.ai.goals['grade']) == 1
    assert test.spoken == [STEP_ASIDE, GRADE_WAIT, SUMMARY, '7번 힌트예요. 이항해 보세요.', '2번은 이미 맞은 문제예요.']


def test_grade_first_by_voice(room):  # noqa: F811
    """채점 전에 힌트를 부탁하면 음성으로 묻고, 네라고 하면 쪽을 물은 뒤 채점하는지 확인한다."""
    test = room()
    test.ai.results['interpret'] = {'code': 'OK', 'intent': 'HINT', 'problem_number': '7'}
    asked = test.client.reach(test.send('7번 힌트 주세요'), 'WAITING_USER')
    assert reply(test.client, asked, 'confirm') == 'OK'
    test.client.until(lambda: test.client.states[-1].stage == 'SELECT_PAGE')
    assert reply(test.client, test.client.states[-1], 'left') == 'OK'
    state = test.end(asked.task_id)
    settle(test.client)
    assert (state.phase, state.intent) == ('SUCCEEDED', 'GRADE') and test.spoken[0] == CONFIRM_GRADE and test.scans == ['left']
