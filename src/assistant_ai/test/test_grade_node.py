"""채점 노드가 사진 묶음을 찾고 결과를 돌려주는 일을 확인한다. 글자를 읽는 모델은 가짜로 바꾸고 GPU를 쓰지 않는다."""
import json
import os
import threading
import time

import cv2
import numpy as np
import pytest

pytest.importorskip('rclpy')
import rclpy  # noqa: E402
from assistant_interfaces.action import GradePage  # noqa: E402
from rclpy.action import ActionClient  # noqa: E402
from rclpy.executors import MultiThreadedExecutor  # noqa: E402
from rclpy.parameter import Parameter  # noqa: E402
from std_msgs.msg import String  # noqa: E402

from assistant_ai import grade_node  # noqa: E402
from assistant_ai.grade import Grade  # noqa: E402
from assistant_ai.hint import Hint  # noqa: E402
from assistant_ai.vote import Reading  # noqa: E402

SCAN = '20261230_180541'
GRADED = {1: (Reading('x+5=3-8x', 'O', ''), Grade('CORRECT', 'O', '', Hint('', ('equation_meaning', 'transpose')), 'linear')),
          2: (Reading('2x=8', '-3', ''), Grade('INCORRECT', '4444', '', Hint('나눠 보세요.', ('solve_equation',), ('solve_equation',), ('2x=8', 'x=-3')))),
          3: (Reading('3x=9', '', ''), Grade('BLANK', '', '')),
          4: (Reading('', None, '문제를 찾지 못함'), Grade('UNCERTAIN', '', '문제를 찾지 못함'))}


@pytest.fixture
def folder(tmp_path):
    """왼쪽 쪽 사진 세 장이 든 폴더를 만든다."""
    scan = tmp_path / 'left' / SCAN
    scan.mkdir(parents=True)
    for name in ('left_1_02', 'left_1_01', 'left_2a_01'):
        cv2.imwrite(str(scan / f'{name}.png'), np.zeros((720, 1280, 3), np.uint8))
    return tmp_path


def test_find_photos(folder):
    """쪽과 촬영 시각으로 사진을 차례대로 찾고, 사진 폴더 밖을 가리키는 이름은 받지 않는지 확인한다."""
    side, photos = grade_node.find_photos(folder, f'left/{SCAN}')
    assert side == 'left' and [path.stem for path in photos] == ['left_1_01', 'left_1_02', 'left_2a_01']
    assert not grade_node.find_photos(folder, f'right/{SCAN}')[1]
    for name in ('', SCAN, f'../left/{SCAN}', f'left/{SCAN}/..', f'left/{SCAN}\n', f'both/{SCAN}', 'left/*'):
        assert grade_node.find_photos(folder, name) == ('', [])


def test_results_hide_answer():
    """문항별 결과를 옮기고 계산한 정답은 어느 칸에도 넣지 않는지 확인한다."""
    results = grade_node.make_results(f'left/{SCAN}', GRADED, '130')
    assert {r.page for r in results} == {'130'} and grade_node.make_results(f'left/{SCAN}', GRADED)[0].page == ''
    assert [(r.problem_number, r.student_answer, r.grade_state) for r in results] == [
        ('1', '○', 'CORRECT'), ('2', '-3', 'INCORRECT'), ('3', '', 'BLANK'), ('4', '', 'UNCERTAIN')]
    assert len({r.candidate_id for r in results}) == 4 and all(r.feedback for r in results)
    assert [r.hint for r in results] == ['', '나눠 보세요.', '', ''] and list(results[1].student_work) == ['2x=8', 'x=-3']
    assert list(results[1].concept_ids) == list(results[1].cause_concept_ids) == ['solve_equation']
    assert '4444' not in str(results)
    assert [r.difficulty for r in results] == ['LOW', 'LOW', '', '']  # 맞은 문제에도 넣고, 개념을 모르면 비운다
    assert [r.problem_text for r in results] == ['x+5=3-8x (일차방정식이면 ○, 아니면 ×)', '2x=8', '3x=9', '']  # 풀이를 만들 때 묻는 것을 알 수 있다


def test_results_question_only():
    """객관식의 문제 글에는 물음만 싣고, 보기와 선택지까지 있는 글은 따로 돌려주는지 확인한다."""
    text = '다음 보기 중 짝수의 개수는?\n• 보기 •\n4, 7, 10\n①1\n②2\n③3\n④4\n⑤5'
    graded = {5: (Reading(text, '②', ''), Grade('CORRECT', '②', ''))}
    assert grade_node.make_results('left/x', graded)[0].problem_text == '다음 보기 중 짝수의 개수는?'
    assert grade_node.tell_problems(*graded[5])[1] == text
    steps = '다음은 방정식 2x+1=7을 푸는 과정이다. (?)~(?) 중 등식의 성질을 이용한 곳을 모두 고른 것은?\n2x+1=7\n2x=7-1\n2x=6\nx=3'
    shown, full = grade_node.tell_problems(Reading(f'{steps}\n①(?)\n②(?)\n③(?)\n④(?), (?)\n⑤(?), (?)', '③', ''), Grade('CORRECT', '③', ''))
    assert '(가)~(다) 중' in shown and '(?)~(?) 중' in full  # 화면에는 책의 기호로 보이고, 풀이에는 가린 글을 그대로 쓴다


class FakeReader:
    """글자를 읽는 모델 대신 쓰는 객체. gate가 닫혀 있으면 읽는 데 오래 걸리는 것처럼 기다린다."""

    def __init__(self):
        """바로 읽는 상태로 시작한다."""
        self.gate, self.reading = threading.Event(), threading.Event()
        self.gate.set()

    def read_many(self, images, length, small=False):
        """사진마다 빈 글을 돌려준다."""
        self.reading.set()
        self.gate.wait(10)
        return [''] * len(images)


@pytest.fixture
def ask(folder, monkeypatch):
    """격리된 도메인에 채점 노드를 띄우고, 목표를 보내 (상태, 결과)를 받는 함수를 반환한다."""
    monkeypatch.setitem(os.environ, 'ROS_AUTOMATIC_DISCOVERY_RANGE', 'LOCALHOST')
    context = rclpy.Context()
    context.init(domain_id=58)
    reader = FakeReader()
    node = grade_node.GradeNode(reader, context=context, namespace='assistant', parameter_overrides=[
        Parameter('scan_folder', value=str(folder)), Parameter('problem_file', value=str(folder / 'texts.json')), Parameter('grade_action', value='ai/grade'),
        Parameter('scan_topics', value=['robot/page_scan']), Parameter('scan_idle_seconds', value=5.0),
        Parameter('ai_state_topic', value='ai/state'), Parameter('state_period_seconds', value=0.1),
        Parameter('llm_model', value=''), Parameter('story_timeout_seconds', value=1.0)])  # 모델 이름을 비워 인터넷을 쓰지 않는다
    client = ActionClient(node, GradePage, 'ai/grade')
    executor = MultiThreadedExecutor(4, context=context)
    executor.add_node(node)
    thread = threading.Thread(target=executor.spin, daemon=True)
    thread.start()

    def wait(future):
        """응답이 올 때까지 기다린다."""
        done = threading.Event()
        future.add_done_callback(lambda _: done.set())
        assert done.wait(10)
        return future.result()

    def run(name, cancel=False):
        """목표 하나를 보낸다. cancel이면 읽기 시작한 뒤 취소한다."""
        assert client.wait_for_server(10)
        reader.reading.clear()
        handle = wait(client.send_goal_async(GradePage.Goal(observation_id=name)))
        if cancel:
            assert reader.reading.wait(10)
            wait(handle.cancel_goal_async())
            reader.gate.set()
        answer = wait(handle.get_result_async())
        return answer.status, answer.result
    run.reader, run.node = reader, node
    yield run
    reader.gate.set()
    if node.finder:
        node.finder.stop()
    executor.shutdown()
    context.shutdown()
    thread.join()


def test_codes(ask, monkeypatch):
    """채점, 사진 없음, 문제를 못 찾은 쪽, 취소를 코드로 구분하고 다음 요청도 받는지 확인한다."""
    def grade(self, handle, finder, side, photos):
        """사진을 읽은 셈 치고 정해 둔 결과를 돌려준다."""
        assert side == 'left' and len(photos) == 3
        return GRADED, '130'
    with monkeypatch.context() as patch:
        patch.setattr(grade_node.GradeNode, 'grade', grade)
        status, result = ask(f'left/{SCAN}')
        assert (status, result.code, len(result.results), result.results[0].page) == (4, 'OK', 4, '130')
        assert result.detail.startswith('채점했어요. 네 문제 중 한 문제를 맞았어요. 2번은 틀렸고, 3번은 안 풀었어요.')
    status, result = ask(f'right/{SCAN}')
    assert (status, result.code) == (6, 'STALE_OBSERVATION')
    status, result = ask(f'left/{SCAN}')
    assert (status, result.code, list(result.results)) == (6, 'PAGE_UNREADABLE', [])
    # 검은 사진에는 읽을 곳이 없으므로 취소는 사진마다 한 조각을 읽는 것으로 바꿔 확인한다
    monkeypatch.setattr(grade_node.PageGrader, 'add', lambda self, image, name: self.read(image, 12))
    ask.reader.gate.clear()
    status, result = ask(f'left/{SCAN}', cancel=True)
    assert (status, result.code) == (5, 'CANCELED')


def test_story_solver(ask, monkeypatch, tmp_path):
    """모델 이름이나 키가 없으면 문장 문제를 푸는 객체 없이도 채점하고, 있으면 채점하는 쪽에 넘기며 오류를 한 번만 알리는지 확인한다."""
    node, warned = ask.node, []
    assert node.teller is None and node.make_finder(f'left/{SCAN}', 'left').grader.tell is None
    node.set_parameters([Parameter('llm_model', value='시험')])
    monkeypatch.setattr(node, 'get_logger', lambda: type('Log', (), {'warning': lambda _, text: warned.append(text), 'info': lambda *_: None})())
    monkeypatch.delenv('OPENAI_API_KEY', raising=False)
    with monkeypatch.context() as moved:
        moved.chdir(tmp_path)  # 저장소 루트에서 시험을 돌려도 진짜 .env를 읽지 않게 한다
        assert node.make_teller() is None and '채점하지 못합니다' in warned.pop()
    monkeypatch.setenv('OPENAI_API_KEY', '시험용')
    node.teller = node.make_teller()
    assert node.teller.timeout == 1.0 and node.make_finder(f'left/{SCAN}', 'left').grader.tell is node.teller and not warned
    node.teller.error = '연결 안 됨'
    monkeypatch.setattr(grade_node.PageGrader, 'grade', lambda self, page: GRADED)
    assert ask(f'left/{SCAN}')[1].code == 'OK' and ask(f'left/{SCAN}')[1].code == 'OK'
    assert len(warned) == 1 and '연결 안 됨' in warned[0]


def start(node, scan=SCAN, **changes):
    """로봇의 촬영 시작 신호를 받은 것처럼 부른다."""
    node.on_scan(String(data=json.dumps({
        'event': 'start', 'page': 'left', 'column': 1, 'part': '', 'scan_id': scan, 'test': False, **changes})))


def test_finds_during_scan(ask, monkeypatch):
    """시작 신호를 받으면 요청 전에 미리 찾고, 요청이 오면 이미 본 사진은 다시 보지 않는지 확인한다."""
    names = []
    monkeypatch.setattr(grade_node.PageGrader, 'add', lambda self, image, name: names.append(name))
    monkeypatch.setattr(grade_node.PageGrader, 'grade', lambda self, page: GRADED)
    publisher = ask.node.create_publisher(String, 'robot/page_scan', 10)
    publisher.publish(String(data=json.dumps(dict(event='start', page='left', scan_id=SCAN, test=False))))
    end = time.monotonic() + 10
    while len(names) < 3 and time.monotonic() < end:
        time.sleep(0.01)
    first = ask.node.finder
    assert names == ['left_1_01.png', 'left_1_02.png', 'left_2a_01.png'] and first.name == f'left/{SCAN}'
    start(ask.node, column=2, part='a')  # 같은 촬영의 다음 단
    assert ask.node.finder is first
    assert ask(f'left/{SCAN}')[1].code == 'OK' and len(names) == 3


def test_status(ask, monkeypatch):
    """촬영을 따라가며 찾을 때는 READING, 채점할 때는 GRADING, 끝나면 READY로 알리는지 확인한다."""
    states = []
    monkeypatch.setattr(ask.node.status.publisher, 'publish', lambda message: states.append((message.state, message.observation_id)))
    monkeypatch.setattr(grade_node.PageGrader, 'add', lambda self, image, name: None)
    monkeypatch.setattr(grade_node.PageGrader, 'grade', lambda self, page: [self.read(None, 12)] and GRADED)
    start(ask.node)
    assert ('READING', '') in states and not ('READY', '') in states[states.index(('READING', '')):]
    assert ask(f'left/{SCAN}')[1].code == 'OK'
    order = list(dict.fromkeys(states[states.index(('READING', '')):]))
    assert order == [('READING', ''), ('GRADING', f'left/{SCAN}'), ('READY', '')] and states[-1] == ('READY', '')


def test_ignored_signals(ask):
    """촬영 시작이 아니거나 시늉만 하는 촬영, 사진 폴더 밖을 가리키는 신호에는 아무것도 하지 않는지 확인한다."""
    start(ask.node, event='end')
    start(ask.node, test=True)
    start(ask.node, scan='../../etc')
    start(ask.node, page='both')
    for text in ('깨진 글', '[]', '{}', '3'):
        ask.node.on_scan(String(data=text))
    assert ask.node.finder is None


def test_new_scan_replaces_old(ask, folder, monkeypatch):
    """새 촬영이 시작되면 이전 촬영의 미리 찾기를 멈추고, 이전 촬영을 채점해도 사진이 섞이지 않는지 확인한다."""
    monkeypatch.setattr(grade_node.PageGrader, 'add', lambda self, image, name: self.seen.update([name]))
    monkeypatch.setattr(grade_node.PageGrader, 'grade', lambda self, page: GRADED if len(self.seen) == 3 else {})
    start(ask.node)
    old = ask.node.finder
    start(ask.node, scan='20261230_190000')
    old.thread.join(5)
    assert not old.thread.is_alive() and ask.node.finder.name == 'left/20261230_190000'
    assert ask(f'left/{SCAN}')[1].code == 'OK' and not ask.node.finder.done


def test_cancel_keeps_found(ask, monkeypatch):
    """채점을 취소해도 미리 찾은 것은 남아서 같은 사진을 다시 채점할 때 이어서 쓰는지 확인한다."""
    names = []
    monkeypatch.setattr(grade_node.PageGrader, 'add', lambda self, image, name: names.append(name))
    monkeypatch.setattr(grade_node.PageGrader, 'grade', lambda self, page: [self.read(None, 12), self.read(None, 12)] and GRADED)
    start(ask.node)
    ask.reader.gate.clear()
    assert ask(f'left/{SCAN}', cancel=True)[1].code == 'CANCELED'
    assert ask(f'left/{SCAN}')[1].code == 'OK' and len(names) == 3 and ask.node.request is None
