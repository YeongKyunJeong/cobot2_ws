"""물품 준비·가져오기·정리의 순서를 정하고 세션의 원래 구역을 기억한다.

입력은 품목 목록과 관측·동작 결과, 출력은 다음에 요청할 단계다. ROS 통신과 장비를 직접 쓰지 않는다.
순서는 yield로 결과를 기다리는 함수로 적는다. 결과가 오면 resume이 이어서 실행한다.
"""
from dataclasses import dataclass

from assistant_interfaces.msg import Choice

from .items import Failure, check_grasp, check_scene, choice_labels, find_objects, read_items


@dataclass
class Record:
    """세션에서 옮긴 물체 하나의 기록. origin은 처음 있던 구역이며 바꾸지 않는다."""

    item: str
    object_id: str
    origin: str
    destination: str
    place: str = ''  # 마지막으로 확인한 구역. 비어 있으면 미확인


class ItemFlow:
    """물품 작업 하나를 순서대로 진행하는 객체. 판단 결과는 연결된 TaskLogic에 알린다."""

    def __init__(self, config, robot):
        """config는 물품 설정 dict, robot은 RobotMonitor다. logic은 TaskLogic이 만들어질 때 채운다."""
        self.config, self.robot, self.logic = config, robot, None
        self.items, self.desk = config['items'], config['desk_zone']
        self.records = {}  # 세션 동안 유지한다. {개별 ID: Record}
        self.seen = set()  # 세션에서 이미 사용한 관측 ID
        self.script = None  # 진행 중인 순서
        self.condition = None  # 로봇 상태를 기다리는 조건 함수
        self.wanted = []  # 이번 작업이 다루는 품목 이름
        self.viewing = None  # 로봇이 멈춰서 보고 있는 구역
        self.notice = ''  # 성공으로 끝낼 때 기본 설명 대신 보일 문구

    # 작업 규칙과의 연결 --------------------------------------------------------

    def begin(self, intent, subject, class_ids):
        """의도가 정해지면 호출한다. 목록 전체를 검사한 뒤 첫 단계를 요청한다."""
        self.viewing, self.notice = None, ''
        try:
            if intent == 'CLEANUP':
                self.check_records()
                self.wanted = self.to_tidy()
                self.script = self.tidy()
            elif intent == 'RETURN':
                self.wanted = read_items(intent, subject, class_ids, self.config)
                self.check_records(self.wanted)
                self.script = self.tidy()
            else:
                self.wanted = read_items(intent, subject, class_ids, self.config)
                self.script = self.fetch(self.wanted)
        except Failure as error:
            return self.logic.fail(error.code, error.detail)
        self.resume()

    def check_records(self, names=None):
        """정리를 시작할 때 호출한다. names(없으면 전체 정리)에 가져온 기록이 없는 품목이 있으면 Failure를 낸다."""
        if names is None and not self.records:
            raise Failure('NO_RECORD', '이 세션에서 가져온 물품 기록이 없어 옮기지 않습니다.')
        brought = {record.item for record in self.records.values()}
        if missing := [self.items[name]['label'] for name in names or () if name not in brought]:
            raise Failure('NO_RECORD', f'이 세션에서 가져온 기록이 없습니다: {", ".join(missing)}')

    def passes(self, outcome):
        """성공하지 못한 로봇 동작이어도 순서를 이어 갈지 반환한다. 관측으로 확인하는 순서에서는 이어 가지 않는다."""
        return False

    def to_tidy(self):
        """전체 정리에서 다룰 품목 이름을 반환한다."""
        return list(dict.fromkeys(r.item for r in self.records.values()))

    def ended(self, outcome):
        """로봇 동작이 끝날 때마다 다음 판단 전에 호출한다. 여기서는 순서 안에서 기록하므로 할 일이 없다."""

    def resume(self, value=None):
        """기다리던 결과가 오면 호출한다. 다음 단계를 요청하거나 작업을 끝낸다."""
        try:
            step = self.script.send(value)
        except StopIteration:
            self.logic.succeed()
        except Failure as error:
            self.logic.fail(error.code, error.detail)
        else:
            step()

    def check(self):
        """로봇 상태가 바뀔 때와 주기적으로 호출한다. 기다리던 조건이 맞으면 이어서 진행한다."""
        if not self.condition:
            return
        problem = self.robot.stop_reason() or self.robot.lost_reason()
        if problem:
            self.logic.block(*problem)
        elif self.condition():
            self.condition = None
            self.resume()

    def close(self):
        """작업이 끝나거나 보류될 때 호출한다. 순서를 버리고 확인하지 못한 품목 이름을 반환한다."""
        left = [name for name in self.wanted if name not in self.logic.state.completed_ids]
        self.script, self.condition, self.wanted = None, None, []
        return left

    def forget(self):
        """세션을 닫을 때 호출한다. 원래 구역과 관측 기록을 지운다."""
        self.records, self.seen = {}, set()

    # 순서 ------------------------------------------------------------------

    def fetch(self, names):
        """품목을 하나씩 목적지로 옮기고 확인하는 순서. 이미 가져온 물체는 다시 옮기지 않는다."""
        for name in names:
            item, target = self.items[name], self.items[name]['destination']
            self.logic.state.current_object_id = name
            object_id = next((r.object_id for r in self.records.values() if r.item == name), '')
            on_desk = None
            if object_id:
                _, on_desk = yield from self.spot(item, self.desk, 'INVENTORY', object_id)
            if not on_desk or on_desk.zone_id != target:
                if not object_id:
                    scene, found = yield from self.choose(item)
                    object_id = found.object_id
                elif on_desk:
                    scene, found = yield from self.spot_closed(item, object_id)
                else:
                    scene, found = yield from self.spot(
                        item, item['search_zone'], 'LOCATE', object_id)
                yield from self.transfer(name, scene, found, object_id, target)
            yield from self.verify(item, self.desk, target, object_id)
            self.done(name, object_id, target)
        yield from self.retreat()

    def tidy(self):
        """세션에서 옮긴 물체 중 이번에 정리할 품목을 하나씩 원래 구역으로 돌려놓고 확인하는 순서."""
        for record in [r for r in self.records.values() if r.item in self.wanted]:
            item, home = self.items[record.item], self.items[record.item]['search_zone']
            self.logic.state.current_object_id = record.item
            scene, found = yield from self.spot_closed(item, record.object_id)
            if found:
                yield from self.transfer(record.item, scene, found, record.object_id,
                                         record.origin)
            yield from self.verify(item, home, record.origin, record.object_id)
            if found:
                _, left = yield from self.spot(item, self.desk, 'INVENTORY', record.object_id)
                if left:
                    raise Failure('VERIFY_FAILED', f'{item["label"]}이(가) 책상에도 보입니다.')
            self.done(record.item, record.object_id, record.origin)
        yield from self.retreat()

    def done(self, name, object_id, zone):
        """위치를 확인한 품목을 완료로 기록한다. 같은 종류가 남아 있으면 아직 완료로 표시하지 않는다."""
        self.records[object_id].place = zone
        state = self.logic.state
        waiting = state.intent in ('CLEANUP', 'RETURN') and any(
            r.item == name and r.place != r.origin for r in self.records.values())
        if not waiting and name not in state.completed_ids:
            state.completed_ids = [*state.completed_ids, name]

    def choose(self, item):
        """출발지 관측과 이송할 물체를 반환한다. 사용자 선택을 기다렸으면 그 물체를 다시 찾는다."""
        yield from self.view(item['search_zone'])
        scene = yield from self.look('LOCATE', item['search_zone'], item)
        found = find_objects(scene, item)
        if not found:
            raise Failure('NOT_FOUND', f'{item["label"]}을(를) 찾지 못했습니다.')
        if len(found) == 1:
            return scene, found[0]
        choices = [Choice(choice_id=candidate.object_id, label=label)
                   for candidate, label in zip(found, choice_labels(found, item))]
        selected = yield lambda: self.logic.ask(
            'SELECT_ITEM', f'어떤 {item["label"]}을 가져올까요?', choices, self.resume)
        scene, chosen = yield from self.spot(item, item['search_zone'], 'LOCATE', selected)
        if not chosen:
            raise Failure('NOT_FOUND', f'고른 {item["label"]}을(를) 다시 찾지 못했습니다.')
        return scene, chosen

    def spot(self, item, zone, purpose, object_id):
        """구역을 새로 촬영해 (Scene, 지정한 물체의 후보)를 반환한다. 없으면 후보가 None이다."""
        yield from self.view(zone)
        scene = yield from self.look(purpose, zone, item, object_id)
        return scene, next((candidate for candidate in find_objects(scene, item)
                            if candidate.object_id == object_id), None)

    def spot_closed(self, item, object_id):
        """책상의 물체를 새로 찾는다. 펼쳐진 교재면 닫힌 것을 다시 볼 때까지 묻고 기다린다."""
        while True:
            scene, found = yield from self.spot(item, self.desk, 'INVENTORY', object_id)
            if not found or not item['has_cover'] or scene.book_state == 'CLOSED':
                return scene, found
            if scene.book_state != 'OPEN':
                raise Failure('BOOK_STATE_UNKNOWN', '책이 닫혔는지 확인하지 못했습니다.')
            yield from self.ask_to_close()

    def ask_to_close(self):
        """로봇이 물러나 잠긴 뒤 책을 닫아 달라고 묻고, 잠금이 풀린 새 상태를 기다린다."""
        asked = self.robot.now()
        yield from self.retreat()
        yield lambda: self.wait(lambda: self.robot.is_inhibited(asked), 'EXECUTING', 'RETREATING',
                                '로봇의 재시작 차단을 기다립니다.')
        yield lambda: self.logic.ask(
            'CLOSE_BOOK', '책을 닫아 주세요. 닫으셨나요?',
            [Choice(choice_id='CONFIRM', label='네, 책을 닫았어요')], self.resume)
        answered = self.robot.now()
        yield lambda: self.wait(lambda: not self.robot.not_ready(True, answered), 'WAITING_USER',
                                'WAIT_ROBOT_READY', '현장 안전 확인과 로봇 차단 해제를 기다립니다.')

    def verify(self, item, view, zone, object_id):
        """지정한 물체가 구역에 놓였는지 새 관측으로 확인한다. 일치하지 않으면 Failure를 낸다."""
        yield from self.view(view, 'VERIFYING')
        scene = yield from self.look('VERIFY', zone, item, object_id)
        if scene.verification != 'MATCH':
            raise Failure('VERIFY_FAILED', f'{item["label"]}이(가) {zone}에 있는지 확인하지 못했습니다.'
                          f' ({scene.verification or "UNKNOWN"})')

    # 하위 단계 요청 ----------------------------------------------------------

    def look(self, purpose, zone, item, object_id=''):
        """새 촬영을 한 번 요청해 검사를 통과한 Scene을 반환한다."""
        not_before = self.robot.now()
        phase = 'VERIFYING' if purpose == 'VERIFY' else 'OBSERVING'
        outcome = yield lambda: self.logic.run('look', self.resume, {
            'purpose': purpose, 'zone_id': zone, 'class_ids': item['ai_ids'],
            'expected_object_id': object_id, 'not_before': not_before}, (phase, purpose))
        scene, state = outcome.data['scene'], self.logic.state
        check_scene(scene, state.task_id, state.step_id, zone, not_before, self.seen)
        self.seen.add(scene.observation_id)
        state.observation_id = scene.observation_id
        return scene

    def move(self, phase, stage, operation, **goal):
        """로봇 동작 하나를 요청하고 정지가 확인된 결과(Outcome)를 기다려 반환한다."""
        self.viewing = None
        return (yield lambda: self.logic.run(
            'move', self.resume, {'operation': operation, **goal}, (phase, stage)))

    def view(self, zone, phase='OBSERVING'):
        """촬영 자세로 이동한다. 이미 그 구역을 보며 멈춰 있으면 생략한다."""
        if self.viewing != zone:
            yield from self.move(phase, 'VIEW', 'VIEW', zone_id=zone)
            self.viewing = zone

    def retreat(self):
        """설정된 대기 구역으로 물러난다."""
        yield from self.move('EXECUTING', 'RETREATING', 'RETREAT',
                             zone_id=self.config['retreat_zone'])

    def transfer(self, name, scene, found, object_id, target):
        """방금 관측한 물체의 이송을 한 번 요청한다. 처음 옮기는 물체는 먼저 원래 구역을 기록한다."""
        item = self.items[name]
        if not found:
            raise Failure('NOT_FOUND', f'고른 {item["label"]}을(를) 다시 찾지 못했습니다.')
        known = object_id in self.records
        if not found.zone_id or not known and found.zone_id in self.config['area_zones']:
            raise Failure('ZONE_UNKNOWN', f'{item["label"]}이(가) 있는 칸을 확인하지 못했습니다.')
        check_grasp(scene, found)
        if not known:
            self.records[object_id] = Record(name, object_id, found.zone_id, target)
        self.records[object_id].place = ''
        yield from self.move(
            'EXECUTING', 'TRANSFER', 'TRANSFER', zone_id=found.zone_id, destination_id=target,
            observation_id=scene.observation_id, object_id=object_id, class_id=item['robot_id'],
            header=scene.header, position=found.grasp_pose.position)

    def wait(self, condition, phase, stage, detail):
        """로봇 상태가 조건을 만족할 때까지 기다린다. 시간 제한은 없고 취소할 수 있다."""
        self.condition = condition
        self.logic.change(phase=phase, stage=stage, detail=detail)
        self.check()
