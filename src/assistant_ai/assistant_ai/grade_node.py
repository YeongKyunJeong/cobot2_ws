"""로봇이 찍은 한 쪽의 사진을 읽고 채점해 ai/grade 요청에 답하는 노드. GPU를 사용하며 로봇을 움직이지 않는다.

입력: ai/grade 목표(사진 묶음의 이름), scan_topics의 촬영 신호, scan_folder의 사진.
출력: 문항별 채점 결과(책에 인쇄된 쪽 번호 포함)와 학생에게 들려줄 요약 문장, 지금 상태(ai/state/grade).
사진을 외부로 보내지 않는다. 문장으로 된 문제만 인쇄된 글을 OpenAI에 보내 푼다. OPENAI_API_KEY가 환경 변수와 .env에 모두 없으면 그런 문제는 채점하지 못한다.
촬영이 시작됐다는 신호를 받으면 찍는 동안 문제를 미리 찾는다. 신호를 못 받아도 요청 뒤에 찾으므로 결과는 같다.
"""
import json
import re
import signal
import threading
import time
from pathlib import Path

import numpy as np
import rclpy
import yaml
from ament_index_python.packages import get_package_share_directory
from assistant_interfaces.action import GradePage
from assistant_interfaces.msg import GradeResult
from rclpy.action import ActionServer, CancelResponse
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import ExternalShutdownException, MultiThreadedExecutor
from rclpy.node import Node
from std_msgs.msg import String

from .difficulty import rate_problem
from .equation import OTHER, add_ask
from .ocr import Reader
from .page_finder import PageFinder
from .page_grader import SIDES, PageGrader
from .problem_store import ProblemStore, cut_printed, cut_question
from .report import feedback, summarize
from .status import Status
from .story import Teller, find_key
from .together import Together

MARKS = {'O': '○', 'X': '×'}
SCAN_NAME = re.compile(rf'({"|".join(SIDES)})/(\d{{8}}_\d{{6}})')  # 'left/20261230_180541' 꼴


class Canceled(Exception):
    """채점 도중 취소 요청을 받았다."""


def find_photos(folder, observation_id):
    """'left/20261230_180541' 꼴의 이름에 맞는 (쪽, 사진 경로 목록)을 반환한다. 없으면 목록이 비어 있다."""
    found = SCAN_NAME.fullmatch(observation_id)
    return (found[1], sorted((Path(folder) / found[1] / found[2]).glob('*.png'))) if found else ('', [])


def tell_problems(reading, grade):
    """문제 하나의 (채점 결과에 실을 물음, 풀이에 쓸 문제 전체)를 반환한다. 무엇을 묻는지 글에 없으면 안내문을 뒤에 붙인다."""
    text = cut_printed(reading.text)
    if not text:
        return '', ''
    words = f' ({grade.words})' if grade.words and grade.kind in ('', OTHER, 'unknown') else ''
    ask = words if words and grade.kind else add_ask('', grade.kind)
    return cut_question(text) + ask, text + (ask or words)  # 규칙으로 풀 수 있는 안내문이면 물음에는 붙이지 않는다


def make_results(observation_id, graded, page=''):
    """{번호: (Reading, Grade)}를 GradeResult 목록으로 바꾼다. 계산한 정답은 넣지 않는다. page는 책에 인쇄된 쪽 번호다.

    문제 글은 물음만 싣고 보기와 선택지는 뺀다. 그것까지 있는 글은 problem_store에 보관한다. 뒤에 안내문이 묻는 것을 붙인다. 힌트는 작업 관리자가 요청받을 때까지 보관한다.
    난이도는 학생의 답과 관계없이 문제만 보고 정하며 맞은 문제에도 넣는다.
    """
    return [GradeResult(
        candidate_id=f'{observation_id}/{number:02}', page=page, problem_number=str(number), problem_text=tell_problems(reading, grade)[0],
        student_answer=MARKS.get(reading.answer, reading.answer or ''), grade_state=grade.state,
        student_work=list(grade.hint.lines), feedback=feedback(grade), hint=grade.hint.text,
        concept_ids=list(grade.hint.concepts), cause_concept_ids=list(grade.hint.causes),
        difficulty=rate_problem(reading.text, grade.kind, grade.hint.concepts)) for number, (reading, grade) in graded.items()]


class GradeNode(Node):
    """글자를 읽는 모델을 미리 열어 두고, 요청이 오면 사진 묶음 하나를 채점하는 노드."""

    def __init__(self, reader=None, **options):
        """설정과 모델을 읽고 액션을 연다. reader와 options는 시험에서만 준다."""
        super().__init__('grade_worker', automatically_declare_parameters_from_overrides=True, **options)
        self.status = Status(self, 'grade')
        share = Path(get_package_share_directory('assistant_ai'))
        self.config = yaml.safe_load((share / 'vision/problems.yaml').read_text())
        self.folder = Path(self.get_parameter('scan_folder').value).resolve()
        self.store = ProblemStore(self.get_parameter('problem_file').value)
        self.reader = reader or Reader(self.config['ocr_model'])
        self.together = Together(self.read_many, self.config['read_together'])
        self.reader.read_many([np.full((64, 256, 3), 255, np.uint8)], length=2)  # 첫 요청이 늦지 않게 모델을 한 번 써 둔다
        self.teller = self.make_teller()
        self.working = threading.Lock()  # 모델은 한 번에 한 곳에서만 쓴다
        self.request = None  # 채점 중인 요청. 취소됐는지 볼 때 쓴다
        self.finder = None  # 가장 최근 촬영의 PageFinder
        self.server = ActionServer(
            self, GradePage, self.get_parameter('grade_action').value, self.on_grade,
            callback_group=ReentrantCallbackGroup(), cancel_callback=lambda goal: CancelResponse.ACCEPT)
        for topic in self.get_parameter('scan_topics').value:
            self.create_subscription(String, topic, self.on_scan, 10)
        self.status.ready(self.look)
        self.get_logger().info(f'채점 요청을 받을 준비가 됐습니다. 사진 폴더: {self.folder}')

    def make_teller(self):
        """문장으로 된 문제를 푸는 Teller를 만든다. 모델 이름이 비었거나 키가 없으면 None이다."""
        model = self.get_parameter('llm_model').value
        try:
            return Teller(model, self.get_parameter('story_timeout_seconds').value, find_key()) if model else None
        except ValueError as error:
            self.get_logger().warning(f'문장으로 된 문제는 채점하지 못합니다: {error}')
            return None

    def look(self):
        """상태를 보낼 때마다 호출된다. 채점하지 않을 때, 촬영을 따라가며 문제를 찾는 중이면 READING이다."""
        thread = self.finder and self.finder.thread
        return {'state': 'READING' if thread and thread.is_alive() else 'READY', 'solver_ready': True}

    def read_many(self, images, length, small=False):
        """사진 조각들을 한 번에 읽는다. 채점하던 요청이 취소됐으면 Canceled를 낸다."""
        if self.request and self.request.is_cancel_requested:
            raise Canceled
        return self.reader.read_many(images, length, small)

    def make_finder(self, name, side):
        """촬영 한 번의 사진을 모을 PageFinder를 만든다."""
        return PageFinder(name, self.folder / name, PageGrader(
            self.together.read, self.config, side, self.teller, lambda patches: self.read_many(patches, 5, True), self.together.each), self.working)

    def on_scan(self, message):
        """촬영 신호 콜백. 새 촬영이 시작되면 그 사진에서 미리 문제를 찾기 시작한다. 단마다 오는 같은 촬영의 신호는 무시한다."""
        try:
            event = json.loads(message.data)
            side, name = event['page'], f"{event['page']}/{event['scan_id']}"
            started = event['event'] == 'start' and not event['test']
        except (ValueError, KeyError, TypeError):
            return self.get_logger().warning(f'알 수 없는 촬영 신호입니다: {message.data[:100]}')
        if not started or not SCAN_NAME.fullmatch(name) or self.finder and self.finder.name == name:
            return
        if self.finder:
            self.finder.stopping.set()
        self.finder = self.make_finder(name, side)
        self.finder.start(self.get_parameter('scan_idle_seconds').value)
        self.status.publish()
        self.get_logger().info(f'{name} 촬영이 시작돼 문제를 미리 찾습니다.')

    def on_grade(self, handle):
        """ai/grade 목표 콜백. 사진을 찾아 채점하고 결과를 반환한다."""
        name, result, start = handle.request.observation_id, GradePage.Result(code='OK'), time.monotonic()
        side, photos = find_photos(self.folder, name)
        finder = self.finder if self.finder and self.finder.name == name else self.make_finder(name, side)
        finder.stop()
        early = len(finder.done)
        try:
            if not photos:
                result.code, result.detail = 'STALE_OBSERVATION', f'촬영한 사진이 없습니다: {name}'
            else:
                with self.working, self.status.doing('GRADING', handle.request, observation_id=name):
                    graded, page = self.grade(handle, finder, side, photos)
                result.results = make_results(name, graded, page)
                self.keep(result.results, graded)
                result.detail = summarize({number: grade for number, (_, grade) in graded.items()})
                if not graded:
                    result.code, result.detail = 'PAGE_UNREADABLE', '사진에서 문제를 찾지 못했습니다.'
        except Canceled:
            result.code, result.detail = 'CANCELED', '채점을 취소했습니다.'
            handle.canceled()
        else:
            handle.succeed() if result.code == 'OK' else handle.abort()
        shown = f'{result.results[0].page}쪽' if result.results and result.results[0].page else '쪽 번호 모름'
        self.get_logger().info(f'{name}({shown}) 사진 {len(photos)}장(미리 본 것 {early}장) {time.monotonic() - start:.0f}초 → {result.code} {result.detail}')
        return result

    def keep(self, results, graded):
        """채점이 끝나면 호출한다. 풀이 노드가 쓸 문제 전체를 파일에 적는다. 적지 못해도 채점 결과는 그대로 보낸다."""
        rows = [{'id': one.candidate_id, 'page': one.page, 'number': one.problem_number, 'question': one.problem_text, 'full': tell_problems(*pair)[1]}
                for one, pair in zip(results, graded.values())]
        try:
            self.store.save([row for row in rows if row['full'] != row['question']])
        except OSError as error:
            self.get_logger().warning(f'문제를 보관하지 못했습니다: {error}')

    def grade(self, handle, finder, side, photos):
        """미리 보지 못한 사진에서 마저 문제를 찾고 (채점 결과, 쪽 번호)를 반환한다. 취소 요청을 받으면 읽기를 멈추고 Canceled를 낸다."""
        self.request = handle
        try:
            handle.publish_feedback(GradePage.Feedback(stage='FINDING'))
            finder.finish(photos)
            handle.publish_feedback(GradePage.Feedback(stage='READING'))
            return finder.grader.grade(SIDES[side]), finder.grader.read_page()
        finally:
            self.request = None
            if self.teller and self.teller.error:
                self.get_logger().warning(f'문장으로 된 문제를 풀다가 오류가 났습니다: {self.teller.error}')
                self.teller.error = ''


def main():
    """grade_node 실행 진입점. 채점하는 동안 취소를 받을 수 있게 여러 스레드로 처리한다."""
    rclpy.init()
    node = None
    try:
        executor, node = MultiThreadedExecutor(), GradeNode()
        executor.add_node(node)
        executor.spin()
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        # Ctrl+C는 터미널과 launch에서 두 번 온다. 보던 사진 한 장을 마칠 때까지 두 번째 신호는 무시한다
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        if node and node.finder:
            node.finder.stop()  # 모델을 쓰는 도중에 프로그램이 끝나면 오류가 난다
        rclpy.try_shutdown()


if __name__ == '__main__':
    main()
