"""페이지 촬영 프로그램(scripts/page_scan_wait.py)에 한 쪽을 찍게 하고 사진 묶음의 이름을 받는다.

입력: 촬영 진행 토픽과 결과 토픽(String에 담은 JSON). 출력: 촬영 요청 토픽(left 또는 right). 로봇에 직접 명령하지 않는다.
촬영 프로그램에는 취소가 없으므로, 요청을 보낸 뒤에는 로봇이 멈췄다는 결과를 받을 때까지 기다린다.
"""
import json
from dataclasses import dataclass

from std_msgs.msg import String

from .worker import Outcome


@dataclass
class Scan:
    """요청을 보내고 결과를 기다리는 촬영 하나. 시각은 모두 초다.

    lost_since는 촬영 프로그램이 안 보이기 시작한 시각, done_at은 촬영이 끝났다는 결과를 받은 시각이다.
    """

    step_id: str
    page: str
    finish: object
    started: float
    scan_id: str = ''
    lost_since: float = None
    done_at: float = None


def read_json(message):
    """토픽의 JSON을 dict로 반환한다. 형식이 다르면 빈 dict다."""
    try:
        data = json.loads(message.data)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


class ScanWorker:
    """촬영 단계를 촬영 프로그램에 맡기는 실행기. 결과의 observation_id는 'left/20261230_180541' 꼴이다."""

    def __init__(self, node, topic, lost_seconds, limit_seconds):
        """topic은 진행 토픽 이름이고 요청과 결과 토픽은 뒤에 _request, _result를 붙인다.

        촬영 프로그램이 lost_seconds 넘게 안 보이거나 limit_seconds 안에 끝나지 않으면 정지 미확인으로 알린다.
        """
        self.node, self.topic = node, node.resolve_topic_name(topic)
        self.lost_seconds, self.limit_seconds = lost_seconds, limit_seconds
        self.scan = None
        self.requests = node.create_publisher(String, topic + '_request', 10)
        node.create_subscription(String, topic, self.on_event, 10)
        node.create_subscription(String, topic + '_result', self.on_result, 10)

    def now(self):
        """현재 시각(초)을 반환한다."""
        return self.node.get_clock().now().nanoseconds / 1e9

    def ready(self):
        """촬영 프로그램이 켜져 있어 요청과 결과를 주고받을 수 있는지 반환한다."""
        return self.requests.get_subscription_count() > 0 and self.node.count_publishers(
            self.topic + '_result') > 0

    def describe(self, kind):
        """촬영하는 동안 상태에 표시할 설명을 반환한다."""
        return '로봇이 페이지를 촬영하고 있습니다.'

    def start(self, step_id, kind, state, finish, request=None):
        """작업 규칙이 촬영 단계를 시작할 때 호출한다. request는 찍을 쪽이다. 요청은 한 번만 보낸다."""
        if not self.ready():
            return finish(step_id, Outcome(
                'ABORTED', 'ROBOT_NOT_READY', '페이지 촬영 프로그램이 실행 중이 아닙니다.'))
        self.scan = Scan(step_id, request, finish, self.now())
        self.requests.publish(String(data=request))

    def cancel(self, step_id):
        """취소 요청 때 호출한다. 촬영은 중간에 멈출 수 없어 끝날 때까지 기다린다."""
        if self.scan and step_id == self.scan.step_id:
            self.node.get_logger().warning('촬영은 도중에 취소할 수 없어 끝나기를 기다립니다. 위험하면 비상정지를 누르세요.')

    def on_event(self, message):
        """촬영 진행 콜백. 사진을 저장한 묶음의 이름을 기억한다. 시늉만 한 촬영은 사진이 없어 세지 않는다."""
        event = read_json(message)
        if self.scan and event.get('page') == self.scan.page and event.get('photos'):
            self.scan.scan_id = str(event.get('scan_id', ''))
            if self.scan.done_at is not None:
                self.succeed()

    def on_result(self, message):
        """촬영 결과 콜백. 로봇이 촬영을 끝냈거나 하지 못했다고 알려 왔을 때 단계를 마친다."""
        result = read_json(message)
        if not self.scan or result.get('page') != self.scan.page:
            return
        if not result.get('ok'):
            self.end(Outcome('ABORTED', 'SCAN_FAILED', str(result.get('message') or '이유를 받지 못했습니다.')))
        elif self.scan.scan_id:
            self.succeed()
        else:  # 서로 다른 토픽은 보낸 순서대로 오지 않을 수 있어 사진 목록을 조금 더 기다린다
            self.scan.done_at = self.now()

    def succeed(self):
        """촬영이 끝났고 사진 묶음의 이름도 알 때 호출한다."""
        self.end(Outcome(data={'observation_id': f'{self.scan.page}/{self.scan.scan_id}'}))

    def end(self, outcome):
        """촬영 단계를 마치고 결과를 작업 규칙에 한 번 알린다."""
        scan, self.scan = self.scan, None
        if outcome.status != 'SUCCEEDED':
            self.node.get_logger().warning(f'{self.topic} {outcome.code} {outcome.detail}')
        scan.finish(scan.step_id, outcome)

    def tick(self):
        """주기적으로 호출한다. 결과를 받을 수 없게 됐으면 로봇이 멈췄는지 모르는 상태로 끝낸다."""
        if not self.scan:
            return
        now, scan = self.now(), self.scan
        if scan.done_at is not None:
            if now - scan.done_at >= self.lost_seconds:
                self.end(Outcome('ABORTED', 'SCAN_FAILED', '촬영은 끝났지만 저장한 사진을 알려 오지 않았습니다.'))
            return
        if self.node.count_publishers(self.topic + '_result'):
            scan.lost_since = None
        elif scan.lost_since is None:
            scan.lost_since = now
        lost = scan.lost_since is not None and now - scan.lost_since >= self.lost_seconds
        if lost or now - scan.started >= self.limit_seconds:
            self.end(Outcome('ABORTED', 'ROBOT_LOST', (
                '페이지 촬영 프로그램이 도중에 꺼졌습니다.' if lost else '촬영이 끝났다는 신호가 오지 않습니다.')
                + ' 현장을 확인해 주세요.', stopped=False))
