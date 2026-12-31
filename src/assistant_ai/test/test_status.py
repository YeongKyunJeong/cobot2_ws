"""AI 기능별 상태가 자기 토픽으로 따로, 끊기지 않고 나가는지 실제 통신으로 확인한다. 카메라, 마이크, GPU를 쓰지 않는다."""
import os
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

pytest.importorskip('rclpy')
import rclpy  # noqa: E402
from assistant_interfaces.action import InterpretRequest, SolveProblem, Speak  # noqa: E402
from assistant_interfaces.msg import AiState, ProblemCandidate  # noqa: E402
from rclpy.executors import ExternalShutdownException, SingleThreadedExecutor  # noqa: E402
from rclpy.node import Node  # noqa: E402
from rclpy.parameter import Parameter  # noqa: E402
from rclpy.qos import qos_profile_sensor_data  # noqa: E402
from sensor_msgs.msg import CameraInfo  # noqa: E402

from assistant_ai import ai_node  # noqa: E402
from assistant_ai.status import LATCHED, Status  # noqa: E402

CONFIG = yaml.safe_load((Path(__file__).parents[1] / 'config/ai.yaml').read_text())['/**']['ros__parameters']
FAST = {'state_period_seconds': 0.1, 'camera_lost_seconds': 0.4}


def run(node, context):
    """별도 스레드에서 ROS가 닫힐 때까지 노드의 콜백을 처리한다."""
    executor = SingleThreadedExecutor(context=context)
    executor.add_node(node)

    def spin():
        """종료 신호까지 돈다."""
        try:
            executor.spin()
        except ExternalShutdownException:
            pass
    threading.Thread(target=spin, daemon=True).start()


def slow(function):
    """화면이 상태를 받을 수 있을 만큼 걸리는 함수로 바꾼다."""
    def work(*args):
        """잠시 기다린 뒤 원래 일을 한다."""
        time.sleep(0.2)
        return function(*args)
    return work


class Screen:
    """HMI처럼 기능별 토픽을 따로 받아 온 순서대로 보관하는 노드."""

    def __init__(self, context, *names):
        """names의 토픽을 듣기 시작한다."""
        self.node, self.got = Node('screen', context=context, namespace='assistant'), {name: [] for name in names}
        for name in names:
            self.node.create_subscription(AiState, f'ai/state/{name}', self.got[name].append, LATCHED)
        run(self.node, context)

    def states(self, name):
        """그 기능의 상태가 바뀐 순서를 반환한다. 되풀이해서 온 같은 상태는 하나로 센다."""
        found = [message.state for message in self.got[name]]
        return [state for index, state in enumerate(found) if not index or state != found[index - 1]]

    def until(self, check):
        """check()가 참이 될 때까지 기다린다."""
        end = time.monotonic() + 10
        while not check():
            assert time.monotonic() < end, {name: self.states(name) for name in self.got}
            time.sleep(0.01)


@pytest.fixture
def context(monkeypatch):
    """이 PC 안에서만 통신하는 격리된 ROS를 연다."""
    monkeypatch.setitem(os.environ, 'ROS_AUTOMATIC_DISCOVERY_RANGE', 'LOCALHOST')
    opened = rclpy.Context()
    opened.init(domain_id=59)
    yield opened
    opened.shutdown()


@pytest.fixture
def host(context):
    """상태만 보내는 노드를 만든다."""
    return Node('host', context=context, namespace='assistant', parameter_overrides=[
        Parameter('ai_state_topic', value='ai/state'), Parameter('state_period_seconds', value=0.1)],
        automatically_declare_parameters_from_overrides=True)


def test_loading_is_repeated_while_busy(context, host):
    """노드가 모델을 여느라 콜백을 처리하지 못해도 LOADING이 끊기지 않고, 준비되면 READY가 되는지 확인한다."""
    screen, status = Screen(context, 'grade'), Status(host, 'grade')
    screen.until(lambda: len(screen.got['grade']) > 5)  # host는 한 번도 spin하지 않았다
    status.ready(lambda: {'solver_ready': True})
    screen.until(lambda: screen.states('grade') == ['LOADING', 'READY'])
    assert screen.got['grade'][-1].solver_ready and not screen.got['grade'][0].solver_ready
    assert screen.got['grade'][-1].stamp.sec > 0


def test_doing_returns_to_ready(context, host):
    """일하는 동안의 상태와 작업 번호를 알리고, 도중에 실패해도 READY로 돌아가는지 확인한다."""
    screen, status = Screen(context, 'grade'), Status(host, 'grade')
    status.ready()
    screen.until(lambda: screen.states('grade')[-1:] == ['READY'])
    with pytest.raises(ValueError), status.doing('GRADING', SimpleNamespace(task_id='t', step_id='s'), observation_id='left/1'):
        screen.until(lambda: screen.states('grade')[-1] == 'GRADING')
        raise ValueError
    screen.until(lambda: screen.states('grade')[-1] == 'READY')
    busy = next(message for message in screen.got['grade'] if message.state == 'GRADING')
    assert (busy.task_id, busy.step_id, busy.observation_id) == ('t', 's', 'left/1') and not screen.got['grade'][-1].task_id


def test_late_screen_and_closed_node(context, host):
    """늦게 켠 화면도 바로 현재 상태를 받고, 노드가 닫히면 신호도 끊기는지 확인한다."""
    status = Status(host, 'voice')
    status.ready()
    screen = Screen(context, 'voice')
    screen.until(lambda: screen.states('voice') == ['READY'])
    host.destroy_node()
    time.sleep(0.3)
    count = len(screen.got['voice'])
    time.sleep(0.4)
    assert len(screen.got['voice']) == count


@pytest.fixture
def worker(context):
    """실제 설정(ai.yaml)으로 해석·풀이 노드를 띄운다. 기다리는 시간만 줄인다."""
    rows = {**CONFIG, **FAST}
    node = ai_node.AiNode(context=context, namespace='assistant', parameter_overrides=[
        Parameter(key, value=value) for key, value in rows.items() if not isinstance(value, dict)])
    run(node, context)
    return node


def test_functions_are_separate(context, worker, monkeypatch):
    """해석할 때는 해석의 상태만, 풀이할 때는 풀이의 상태만 바뀌는지 확인한다."""
    for name in ('interpret', 'solve'):
        monkeypatch.setattr(ai_node, name, slow(getattr(ai_node, name)))
    screen = Screen(context, 'interpret', 'solve', 'camera')
    screen.until(lambda: all(screen.got.values()))
    done = SimpleNamespace(succeed=lambda: None)
    done.request = InterpretRequest.Goal(task_id='a', text='수학책 주세요')
    result = worker.on_interpret(done)
    assert result.intent == 'FETCH' and result.page == ''
    screen.until(lambda: screen.states('interpret') == ['READY', 'INTERPRETING', 'READY'])
    assert screen.states('solve') == ['READY'] and screen.got['solve'][-1].solver_ready
    done.request = SolveProblem.Goal(task_id='b', problem=ProblemCandidate(problem_number='1', text='2x=8'))
    assert worker.on_solve(done).answer
    screen.until(lambda: screen.states('solve') == ['READY', 'SOLVING', 'READY'])
    assert screen.states('interpret') == ['READY', 'INTERPRETING', 'READY'] and screen.states('camera') == ['OFFLINE']


@pytest.mark.parametrize('topic', CONFIG['camera_info_topics'])
def test_camera(context, worker, topic):
    """두 카메라 이름 가운데 어느 것이든 오면 READY, 끊기면 OFFLINE인지 확인한다."""
    screen = Screen(context, 'camera')
    screen.until(lambda: screen.states('camera') == ['OFFLINE'])
    assert not screen.got['camera'][-1].camera_ready and screen.got['camera'][-1].code == 'CAMERA_UNAVAILABLE'
    lens = screen.node.create_publisher(CameraInfo, topic, qos_profile_sensor_data)

    def seen():
        """렌즈 값을 보내고 연결된 것으로 보이는지 반환한다."""
        lens.publish(CameraInfo())
        return screen.states('camera')[-1] == 'READY'
    screen.until(seen)
    assert screen.got['camera'][-1].camera_ready
    screen.until(lambda: screen.states('camera') == ['OFFLINE', 'READY', 'OFFLINE'])


def test_voice_speaking(context, host, monkeypatch):
    """말하는 동안 SPEAKING이고, 스피커가 고장 나면 다음 말하기가 될 때까지 ERROR인지 확인한다. 소리는 내지 않는다."""
    voice_node = pytest.importorskip('assistant_ai.voice_node')
    screen, status = Screen(context, 'voice'), Status(host, 'voice')
    status.ready()
    screen.until(lambda: screen.states('voice')[-1:] == ['READY'])
    node = SimpleNamespace(status=status, phrases={'busy': '잠시만요.'}, sounds=Path(), get_logger=host.get_logger,
                           voice=SimpleNamespace(rate=1, say=lambda text: text), ahead=SimpleNamespace(get=lambda text: text))

    def job():
        """작업 관리자가 보낸 읽을 문장 하나를 만든다."""
        return voice_node.Utterance(SimpleNamespace(
            request=Speak.Goal(task_id='t', text='안녕하세요'), publish_feedback=lambda _: None, is_cancel_requested=False))

    def broken(*_):
        """스피커가 없는 것처럼 실패한다."""
        raise OSError('스피커 없음')
    monkeypatch.setattr(voice_node, 'play', slow(lambda *_: True))
    voice_node.VoiceNode.speak(node, job())
    screen.until(lambda: screen.states('voice')[-3:] == ['READY', 'SPEAKING', 'READY'])
    monkeypatch.setattr(voice_node, 'play', broken)
    voice_node.VoiceNode.speak(node, job())
    screen.until(lambda: screen.states('voice')[-1] == 'ERROR' and len(screen.got['voice']) > 8)  # 되풀이해서 알린다
    assert screen.got['voice'][-1].code == 'AUDIO_ERROR' and screen.got['voice'][-1].detail == '스피커 없음'
    monkeypatch.setattr(voice_node, 'play', slow(lambda *_: True))
    voice_node.VoiceNode.speak(node, '무엇을 도와드릴까요?')
    screen.until(lambda: screen.states('voice')[-3:] == ['ERROR', 'SPEAKING', 'READY'])


@pytest.mark.parametrize('text,intent,page', [
    ('142쪽 5번 풀어 주세요', 'SOLVE', '142'), ('142 페이지의 5번 힌트 주세요', 'HINT', '142'), ('왼쪽 5번 풀어 주세요', 'SOLVE', ''), ('5번 풀어 주세요', 'SOLVE', '')])
def test_said_page(worker, text, intent, page):
    """학생이 말한 교재 쪽 번호를 숫자만 해석 결과의 page에 담는지 확인한다."""
    result = worker.on_interpret(SimpleNamespace(succeed=lambda: None, request=InterpretRequest.Goal(task_id='a', text=text)))
    assert (result.intent, result.problem_number, result.page) == (intent, '5', page)
