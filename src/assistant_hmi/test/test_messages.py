"""상태를 학생과 관리자에게 보일 말로 바꾸는 규칙과, 물건 요청의 흐름을 시험한다."""
import pytest

from assistant_hmi.messages import error_source, item_statuses, student_message
from assistant_hmi.mock_manager import STATE_FIELDS, read_items
from assistant_hmi.operator_view import guide, task_steps
from helpers import ask, login, wait


def state(**changes):
    """시험할 항목만 바꾼 작업 상태를 만든다."""
    return {**STATE_FIELDS, 'phase': 'EXECUTING', 'intent': 'FETCH', **changes}


@pytest.mark.parametrize('changes, words', [
    ({'phase': 'BLOCKED', 'code': 'ROBOT_LOST'}, '가까이 가지 말고 관리자에게'),
    ({'phase': 'BLOCKED', 'code': 'NOT_FOUND'}, '가까이 가지 말고 관리자에게'),      # 보류가 오류보다 먼저다.
    ({'phase': 'FAILED', 'code': 'SERVER_LOST', 'stage': 'TRANSFER'}, '로봇이 일을 마치지 못했어요'),
    ({'phase': 'FAILED', 'code': 'SERVER_LOST', 'stage': 'LOCATE'}, '카메라가 보이지 않아요'),
    ({'phase': 'FAILED', 'code': 'SERVER_LOST', 'stage': 'SOLVE', 'intent': 'SOLVE'}, 'AI 선생님과'),
    ({'phase': 'FAILED', 'code': 'NOT_FOUND', 'current_object_id': 'pen'}, '펜을 찾지 못했어요'),
    ({'phase': 'FAILED', 'code': 'NOT_FOUND', 'intent': 'SOLVE'}, '교재에서 문제를'),
    ({'phase': 'FAILED', 'code': 'NOT_FOUND', 'intent': ''}, '무엇을 도와드릴지'),
    ({'phase': 'FAILED', 'code': 'ZONE_OCCUPIED'}, '다른 물건이 있어요'),
    ({'phase': 'WAITING_USER', 'stage': 'WAIT_ROBOT_READY'}, '안전 확인을 기다리고'),
    ({'stage': 'RETREATING'}, '물러나고 있어요'),
    ({'current_object_id': 'pen', 'stage': 'TRANSFER'}, '펜 옮기는 중'),
    ({'phase': 'SUCCEEDED', 'completed_ids': ['pen', 'eraser']}, '펜, 지우개를 가져왔어요'),
    ({'phase': 'SUCCEEDED', 'intent': 'RETURN', 'completed_ids': ['pen']}, '펜을 정리했어요')])
def test_student_message(changes, words):
    """멈춤을 가장 먼저 알리고, 같은 오류도 난 곳에 따라 다르게 말한다."""
    assert words in student_message(state(**changes))


@pytest.mark.parametrize('stage, source, words', [
    ('TRANSFER', 'ROBOT', '로봇 제어'), ('VERIFY', 'CAMERA', '비전'), ('INTERPRET', 'AI', 'API 키')])
def test_operator_sees_which_side_failed(stage, source, words):
    """서버 오류의 원인과 할 일을 로봇, 카메라, AI로 나눈다."""
    failed = state(phase='FAILED', code='SERVER_UNAVAILABLE', stage=stage,
                   intent='' if stage == 'INTERPRET' else 'FETCH')
    assert error_source(failed) == source and words in guide(failed)


def test_only_confirmed_items():
    """알려 온 물건만 말한 순서대로 보이고, 끝나면 확인하지 못한 물건을 미확인으로 남긴다."""
    working = state(completed_ids=['pen'], current_object_id='eraser')
    assert [(item['name'], item['status']) for item in item_statuses(working)] == [
        ('펜', 'DONE'), ('지우개', 'ACTIVE')]
    failed = {**working, 'phase': 'FAILED', 'unresolved_ids': ['eraser', 'math_book']}
    assert [item['status'] for item in item_statuses(failed)] == ['DONE', 'UNRESOLVED', 'UNRESOLVED']
    assert item_statuses(state(phase='INTERPRETING', intent='')) == []
    assert task_steps(working, 'EXECUTING')[0]['name'] == '요청 접수'
    assert read_items('지우개랑 수학책이랑 펜 주세요') == ['eraser', 'math_book', 'pen']


def test_fetch_return_and_cleanup(env):
    """요청한 물건만 가져오고, 일부만 정리해도 세션이 이어지며, 전체 정리로 끝난다."""
    client, store, prefix = env
    login(client, prefix + 'a')
    page = client.get('/').text
    assert all(f'data-ask="{text}"' in page for text in ('수학책 주세요', '정리해 주세요'))

    def run(text, phase='SUCCEEDED'):
        """요청을 끝까지 진행하고 저장된 작업을 반환한다."""
        task = ask(client, text).json()['task_id']
        wait(client, phase, storage='SAVED')
        return store.get_task(task)
    assert '정리할 것이 없어요' in (run('정리해 주세요', 'FAILED') and wait(client, 'FAILED')['message'])
    first = run('펜과 지우개 주세요')
    assert (first['intent'], first['completed_ids']) == ('FETCH', ['pen', 'eraser'])
    assert (row := run('펜 정리해 주세요'))['intent'] == 'RETURN' and row['completed_ids'] == ['pen']
    assert run('수학책 정리해 주세요', 'FAILED')['events'][-1]['code'] == 'NO_RECORD'
    last = run('정리해 주세요')
    assert (last['completed_ids'], last['session_id']) == (['eraser'], first['session_id'])
    assert run('수학책 주세요')['session_id'] != first['session_id']
