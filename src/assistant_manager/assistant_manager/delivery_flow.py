"""로봇이 스스로 물건을 찾아 옮길 때의 품목 순서와 세션 기록을 정한다.

입력은 품목 목록과 동작 결과, 출력은 품목마다 한 번의 FETCH_ITEM 또는 RETURN_ITEM 요청이다.
관측(ai/observe), 촬영 이동, 후퇴는 요청하지 않는다. ROS 통신과 장비를 직접 쓰지 않는다.
세션 기록은 사람이 손으로 옮긴 것을 모른다. 그래서 기록이 없는 물건도 로봇이 찾아보고 정리하게 한다.
"""
import uuid

from .item_flow import ItemFlow, Record
from .items import Failure
from .question import ALREADY_FETCHED, ALREADY_TIDIED, NOTHING_TO_TIDY, skipped_notice

IN_PLACE = 'ALREADY_IN_PLACE'  # 로봇 서버의 결과 코드. 물건이 이미 목적지에 있어 옮기지 않았다


class DeliveryFlow(ItemFlow):
    """품목 하나를 로봇 동작 하나로 처리하는 순서. 접수와 종료 처리는 ItemFlow와 같다."""

    def __init__(self, config, robot):
        """config의 return_items는 돌려놓기를 지원하는 품목 목록, again_words는 다시 가져오라는 말 목록이다."""
        super().__init__(config, robot)
        self.sent = None  # 결과를 기다리는 (Record, 목적지)

    def check_records(self, names=None):
        """정리를 시작할 때 호출한다. 돌려놓을 수 있는 품목은 기록이 없어도 로봇이 찾아보므로 나머지만 확인한다."""
        super().check_records([name for name in names or () if name not in self.config['return_items']])

    def to_tidy(self):
        """전체 정리에서 다룰 품목을 반환한다. 로봇이 돌려놓은 것은 빼고, 기록이 없는 품목은 뒤에 붙인다."""
        known = {r.item for r in self.records.values()}
        return list(dict.fromkeys([
            *(r.item for r in self.records.values() if r.place != r.origin),
            *(name for name in self.config['return_items'] if name not in known)]))

    def record_of(self, name):
        """품목의 기록을 반환한다. 없으면 보관 자리와 책상 자리를 적은 새 Record를 만들며 저장하지는 않는다."""
        item = self.items[name]
        return next((r for r in self.records.values() if r.item == name), None) or Record(
            name, f'{name}-{uuid.uuid4()}', item['search_zone'], item['destination'])

    def fetch(self, names):
        """품목을 하나씩 책상으로 가져오는 순서. 이미 가져온 품목은 요청하지 않고 완료로 둔다.

        요청 문장에 "다시"처럼 again_words의 말이 있으면 기록과 상관없이 가지러 간다. 사람이 제자리에 돌려놓았을 수 있다.
        """
        moved = False
        again = any(word in self.logic.state.request_text for word in self.config['again_words'])
        for name in names:
            record = self.record_of(name)
            if record.place == record.destination and not again:
                self.done(name, record.object_id, record.place)
                continue
            outcome = yield from self.carry('FETCH_ITEM', record)
            moved = moved or outcome.code != IN_PLACE
        if not moved:
            self.notice = ALREADY_FETCHED

    def tidy(self):
        """이번에 정리할 품목을 하나씩 돌려놓는 순서. 지원하지 않는 품목은 남기고 실패로 알린다.

        전체 정리에서 찾지 못한 품목은 사람이 치운 것일 수 있으므로 넘어가고 결과 설명에 남긴다.
        """
        moved, left, lost = False, [], []
        for name in list(self.wanted):
            label = self.items[name]['label']
            if name not in self.config['return_items']:
                left.append(label)
                continue
            outcome = yield from self.carry('RETURN_ITEM', self.record_of(name))
            moved = moved or outcome.status == 'SUCCEEDED'
            if name not in self.logic.state.completed_ids:
                lost.append(label)
                self.wanted.remove(name)  # 책상에 없는 물건이므로 확인하지 못한 품목으로 알리지 않는다
        if left:
            self.logic.state.current_object_id = ''
            raise Failure('NOT_IMPLEMENTED', f'{", ".join(left)} 반납은 아직 지원하지 않습니다.')
        if lost:
            self.notice = skipped_notice(lost) if self.logic.state.completed_ids else NOTHING_TO_TIDY
        elif not moved:
            self.notice = ALREADY_TIDIED

    def carry(self, operation, record):
        """품목 하나의 찾기부터 놓기, 물러나기까지를 로봇에 한 번 요청하고 결과(Outcome)를 반환한다."""
        source, target = record.origin, record.destination
        if operation == 'RETURN_ITEM':
            source, target = target, source
        self.logic.state.current_object_id = record.item
        self.sent = record, target
        return (yield from self.move(
            'EXECUTING', operation, operation, zone_id=source, destination_id=target,
            object_id=record.object_id, class_id=self.items[record.item]['robot_id']))

    def is_home(self, record, outcome):
        """옮기지 않았지만 물건이 이미 목적지에 있는 것으로 볼 결과인지 반환한다.

        로봇이 돌려놓은 물건을 다시 정리하러 갔는데 책상에 없으면 아직 제자리에 있는 것이다.
        """
        return outcome.code == IN_PLACE or (
            outcome.code == 'NOT_FOUND' and self.logic.state.intent == 'RETURN'
            and record.object_id in self.records and record.place == record.origin)

    def passes(self, outcome):
        """옮기지 못했어도 다음 품목으로 넘어갈 결과인지 반환한다. 정지 확인과 취소는 TaskLogic이 먼저 본다."""
        record, _ = self.sent
        missing = outcome.code == 'NOT_FOUND' and self.logic.state.intent == 'CLEANUP'
        return outcome.status == 'ABORTED' and (missing or self.is_home(record, outcome))

    def ended(self, outcome):
        """로봇 동작이 끝날 때마다 호출한다. 취소 중에 끝난 동작도 실제 위치대로 기록한다.

        집은 뒤 끝까지 가지 못했으면 위치를 미확인으로 남긴다. 집은 적이 없으면 기록하지 않는다.
        """
        record, target = self.sent
        if outcome.stopped and (outcome.status == 'SUCCEEDED' or self.is_home(record, outcome)):
            known = record.object_id in self.records
            self.records[record.object_id] = record
            self.done(record.item, record.object_id, target)
            if outcome.status != 'SUCCEEDED' and not known:
                del self.records[record.object_id]  # 로봇이 옮긴 물건이 아니다
        elif outcome.data.get('grasped'):
            record.place = ''
            self.records[record.object_id] = record
