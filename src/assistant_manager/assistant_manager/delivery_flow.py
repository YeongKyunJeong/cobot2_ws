"""로봇이 스스로 물건을 찾아 옮길 때의 품목 순서와 세션 기록을 정한다.

입력은 품목 목록과 동작 결과, 출력은 품목마다 한 번의 FETCH_ITEM 또는 RETURN_ITEM 요청이다.
관측(ai/observe), 촬영 이동, 후퇴는 요청하지 않는다. ROS 통신과 장비를 직접 쓰지 않는다.
"""
import uuid

from .item_flow import ItemFlow, Record
from .items import Failure


class DeliveryFlow(ItemFlow):
    """품목 하나를 로봇 동작 하나로 처리하는 순서. 접수와 종료 처리는 ItemFlow와 같다."""

    def __init__(self, config, robot):
        """config의 return_items는 돌려놓기를 지원하는 품목 이름 목록이다."""
        super().__init__(config, robot)
        self.sent = None  # 결과를 기다리는 (Record, 목적지)

    def to_tidy(self):
        """전체 정리에서 다룰 품목을 반환한다. 이미 원래 구역에 돌려놓은 것은 뺀다."""
        return list(dict.fromkeys(
            r.item for r in self.records.values() if r.place != r.origin))

    def fetch(self, names):
        """품목을 하나씩 책상으로 가져오는 순서. 이미 가져온 품목은 요청하지 않고 완료로 둔다."""
        moved = False
        for name in names:
            item = self.items[name]
            record = next((r for r in self.records.values() if r.item == name), None)
            if record and record.place == record.destination:
                self.done(name, record.object_id, record.place)
                continue
            moved = True
            yield from self.carry('FETCH_ITEM', record or Record(
                name, f'{name}-{uuid.uuid4()}', item['search_zone'], item['destination']))
        if not moved:
            self.notice = '이미 가져왔습니다.'

    def tidy(self):
        """이번에 정리할 품목을 하나씩 돌려놓는 순서. 지원하지 않는 품목은 남기고 실패로 알린다."""
        moved, left = False, []
        for record in [r for r in self.records.values() if r.item in self.wanted]:
            if record.place == record.origin:
                self.done(record.item, record.object_id, record.origin)
            elif record.item not in self.config['return_items']:
                left.append(self.items[record.item]['label'])
            else:
                moved = True
                yield from self.carry('RETURN_ITEM', record)
        if left:
            self.logic.state.current_object_id = ''
            raise Failure('NOT_IMPLEMENTED', f'{", ".join(left)} 반납은 아직 지원하지 않습니다.')
        if not moved:
            self.notice = '이미 정리했습니다.'

    def carry(self, operation, record):
        """품목 하나의 찾기부터 놓기, 물러나기까지를 로봇에 한 번 요청하고 결과를 기다린다."""
        source, target = record.origin, record.destination
        if operation == 'RETURN_ITEM':
            source, target = target, source
        self.logic.state.current_object_id = record.item
        self.sent = record, target
        yield from self.move(
            'EXECUTING', operation, operation, zone_id=source, destination_id=target,
            object_id=record.object_id, class_id=self.items[record.item]['robot_id'])

    def ended(self, outcome):
        """로봇 동작이 끝날 때마다 호출한다. 취소 중에 끝난 동작도 실제 위치대로 기록한다.

        집은 뒤 끝까지 가지 못했으면 위치를 미확인으로 남긴다. 집은 적이 없으면 기록하지 않는다.
        """
        record, target = self.sent
        if outcome.status == 'SUCCEEDED' and outcome.stopped:
            self.records[record.object_id] = record
            self.done(record.item, record.object_id, target)
        elif outcome.data.get('grasped'):
            record.place = ''
            self.records[record.object_id] = record
