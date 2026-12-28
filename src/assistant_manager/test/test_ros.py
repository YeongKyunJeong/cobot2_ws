"""설치된 launch로 노드를 띄워 서비스 3개와 상태 토픽을 실제 ROS 2 통신으로 검사한다.

실제 로봇과 섞이지 않도록 이 PC 안에서만 통하는 별도 ROS 도메인을 사용한다.
"""
import pytest
from assistant_interfaces.srv import AnswerPrompt, CancelTask
from rclpy.qos import DurabilityPolicy, ReliabilityPolicy
from support import Client, launched_manager, submit


@pytest.fixture(params=['true'])
def client(request, context):
    """작업 관리자를 띄우고 시험용 노드를 반환한다. params는 mock 인자 값이다."""
    with launched_manager(context, 'mock:=' + request.param) as client:
        yield client


def test_scenarios(client, context):
    """풀이, 늦은 접속, 재발행, 취소, 검산 실패를 한 노드에서 이어서 검사한다."""
    assert client.states[-1].phase == 'IDLE' and not client.states[-1].task_id
    info, = client.node.get_publishers_info_by_topic('/assistant/task/state')
    assert info.topic_type == 'assistant_interfaces/msg/TaskState'
    assert info.qos_profile.reliability == ReliabilityPolicy.RELIABLE
    assert info.qos_profile.durability == DurabilityPolicy.TRANSIENT_LOCAL

    # 풀이 요청과 확인 질문. 늦게 접속한 화면도 같은 질문을 받는다.
    first = submit(client, 'r1')
    asked = client.reach(first.task_id, 'WAITING_USER')
    late = Client(context)
    assert late.states[0].prompt_id == asked.prompt_id
    late.close()

    # 재발행은 시각만 바꾸고 작업을 다시 만들지 않는다.
    count = len(client.states)
    client.until(lambda: len(client.states) >= count + 2)
    again = client.states[-1]
    assert (again.task_id, again.step_id, again.prompt_id) == (
        asked.task_id, asked.step_id, asked.prompt_id)
    assert again.stamp != asked.stamp
    assert submit(client, 'r1').task_id == first.task_id
    assert submit(client, 'r2', source='VOICE').code == 'BUSY'

    # 웹과 음성이 같은 질문에 함께 답하면 한 건만 반영한다.
    answer = AnswerPrompt.Request(
        task_id=asked.task_id, prompt_id=asked.prompt_id, choice_id='confirm')
    futures = [client.clients[AnswerPrompt].call_async(answer) for _ in range(2)]
    client.until(lambda: all(future.done() for future in futures))
    assert sorted(future.result().code for future in futures) == ['OK', 'STALE_PROMPT']
    done = client.reach(first.task_id, 'PREVIEWED')
    assert (done.code, done.answer) == ('PREVIEW_ONLY', 'x=4')
    assert list(done.board_lines) == ['2x+3=11', '2x=8', 'x=4'] and '모의' in done.detail
    phases = [state.phase for state in client.states]
    assert list(dict.fromkeys(phases)) == [
        'IDLE', 'INTERPRETING', 'OBSERVING', 'WAITING_USER', 'SOLVING', 'EXECUTING', 'PREVIEWED']

    # 진행 중 취소는 멈춤을 확인한 뒤 끝나고 다시 진행되지 않는다.
    second = submit(client, 'r3')
    assert second.accepted and second.task_id != first.task_id
    assert client.call(CancelTask, task_id='other').code == 'NOT_FOUND'
    assert client.call(CancelTask, task_id=second.task_id).accepted
    client.reach(second.task_id, 'CANCELING')
    assert client.call(CancelTask, task_id=second.task_id).accepted
    client.reach(second.task_id, 'CANCELED')
    count = len(client.states)
    client.until(lambda: len(client.states) >= count + 2)
    assert client.states[-1].phase == 'CANCELED'

    # 문항 선택, 재확인, 검산 실패.
    third = submit(client, 'r4', '이 문제 풀어 줘')
    state = client.reach(third.task_id, 'WAITING_USER')
    choice = next(item.choice_id for item in state.choices if item.label == '4번')
    client.call(AnswerPrompt, task_id=third.task_id, prompt_id=state.prompt_id, choice_id=choice)
    client.until(lambda: client.states[-1].stage == 'CONFIRM_PROBLEM')
    client.call(AnswerPrompt, task_id=third.task_id, choice_id='confirm',
                prompt_id=client.states[-1].prompt_id)
    failed = client.reach(third.task_id, 'FAILED')
    assert (failed.code, failed.check_state) == ('CHECK_FAILED', 'FAILED')
    assert not failed.answer and not failed.board_lines


@pytest.mark.parametrize('client', ['false'], indirect=True)
def test_without_mock(client):
    """모의 모드가 아니면 접수한 뒤 미구현으로 끝나는지 확인한다."""
    response = submit(client, 'r1')
    assert response.accepted
    assert client.reach(response.task_id, 'FAILED').code == 'NOT_IMPLEMENTED'
