"""물품 목록과 관측 결과가 이송해도 되는 값인지 판정한다. ROS 통신과 장비를 사용하지 않는다.

입력은 해석 결과·manager.yaml의 물품 설정·Scene이고, 사용할 수 없으면 Failure로 사유를 알린다.
"""
import math

from .question import name_objects

# 물품 설정 항목과 자료형. 구역 두 개가 없는 품목은 등록만 되고 요청하면 거절한다.
ITEM_FIELDS = {'label': str, 'ai_ids': list, 'robot_id': str, 'has_cover': bool,
               'search_zone': str, 'destination': str}
OPTIONAL_FIELDS = ('search_zone', 'destination')


class Failure(Exception):
    """물품 작업을 계속할 수 없는 사유. code와 detail은 TaskState에 그대로 싣는다."""

    def __init__(self, code, detail):
        """code는 결과 코드, detail은 표시용 설명이다."""
        super().__init__(detail)
        self.code, self.detail = code, detail


def check_items(items, subjects, default_subject):
    """물품 기능을 켤 때 호출한다. 잘못된 설정을 모두 모아 ValueError로 알린다.

    items는 {품목: 항목 dict}, subjects는 {과목: 품목 목록}이다. 정상이면 반환값이 없다.
    """
    errors = [] if items else ['items: 항목이 하나 이상 필요합니다.']
    owners = {}
    for name, item in items.items():
        errors += [f'items.{name}.{key}: 항목이 없습니다.' for key in ITEM_FIELDS
                   if key not in item and key not in OPTIONAL_FIELDS]
        errors += [f'items.{name}.{key}: 알 수 없는 항목입니다.' for key in item
                   if key not in ITEM_FIELDS]
        errors += [f'items.{name}.{key}: {kind.__name__} 값이 필요합니다.'
                   for key, kind in ITEM_FIELDS.items()
                   if key in item and not isinstance(item[key], kind)]
        for ai_id in item['ai_ids'] if isinstance(item.get('ai_ids'), list) else ():
            if owners.setdefault(ai_id, name) != name:
                errors.append(f'items.{name}.ai_ids: {ai_id}은(는) {owners[ai_id]}과(와) 겹칩니다.')
    if default_subject not in subjects:
        errors.append(f'default_subject: subjects에 {default_subject}이(가) 없습니다.')
    if errors:
        raise ValueError('manager.yaml의 물품 설정 오류\n' + '\n'.join('- ' + e for e in errors))


def read_items(intent, subject, class_ids, config):
    """해석 결과를 다룰 품목 이름 목록으로 바꾼다. 하나라도 처리할 수 없으면 Failure를 낸다.

    class_ids는 FETCH와 RETURN에서 말한 순서의 종류 ID 목록이다. PREPARE는 과목별 설정만 쓴다.
    """
    items = config['items']
    if intent == 'PREPARE':
        subject = subject or config['default_subject']
        if subject not in config['subjects']:
            raise Failure('INVALID_ITEMS', f'{subject} 과목의 준비 목록이 없습니다.')
        names = list(config['subjects'][subject])
    else:
        names = [name.strip() for name in class_ids]
        if not names or not all(names):
            raise Failure('INVALID_ITEMS', '가져오거나 정리할 물품이 비어 있습니다.')
        owners = {ai_id: name for name, item in items.items() for ai_id in item['ai_ids']}
        names = [owners.get(name, name) for name in names]
    bad = [name for name in names if name not in items
           or not all(items[name].get(key) for key in OPTIONAL_FIELDS)]
    if bad or not names:
        raise Failure('INVALID_ITEMS', f'처리할 수 없는 물품입니다: {", ".join(bad)}')
    return list(dict.fromkeys(names))


def to_nanoseconds(stamp):
    """ROS 시각 메시지를 비교할 수 있는 정수(ns)로 바꾼다."""
    return stamp.sec * 10**9 + stamp.nanosec


def check_scene(scene, task_id, step_id, zone_id, not_before, seen):
    """관측 결과가 이번 요청에 대한 새 촬영인지 확인한다. 아니면 Failure를 낸다.

    not_before는 허용하는 가장 이른 촬영 시각(ns), seen은 이미 사용한 관측 ID 집합이다.
    """
    if (scene.task_id, scene.step_id, scene.zone_id) != (task_id, step_id, zone_id):
        raise Failure('STALE_OBSERVATION', '요청과 다른 작업·단계·구역의 관측입니다.')
    if not scene.observation_id or scene.observation_id in seen:
        raise Failure('STALE_OBSERVATION', '관측 ID가 없거나 이미 사용한 관측입니다.')
    if to_nanoseconds(scene.header.stamp) < not_before:
        raise Failure('STALE_OBSERVATION', '요청하기 전에 촬영한 관측입니다.')


def find_objects(scene, item):
    """관측에서 품목에 해당하는 후보 목록을 반환한다. 개별 ID가 없거나 겹치면 Failure를 낸다."""
    found = [candidate for candidate in scene.objects if candidate.class_id in item['ai_ids']]
    ids = [candidate.object_id for candidate in found]
    if not all(ids) or len(set(ids)) != len(ids):
        raise Failure('NOT_FOUND', f'{item["label"]}의 개별 ID를 구별할 수 없습니다.')
    return found


def check_grasp(scene, candidate):
    """이송 직전에 파지 기준점을 확인한다. 회전과 인식 점수는 보지 않는다. 못 쓰면 Failure를 낸다."""
    if not scene.header.frame_id:
        raise Failure('TF_UNAVAILABLE', '관측에 카메라 프레임이 없습니다.')
    point = candidate.grasp_pose.position
    if (not candidate.grasp_valid or point.z <= 0
            or not all(math.isfinite(value) for value in (point.x, point.y, point.z))):
        raise Failure('INVALID_DEPTH', '파지 기준점의 좌표가 유효하지 않습니다.')


def choice_labels(candidates, item):
    """여러 후보를 사용자가 구별할 문구를 후보 순서대로 반환한다."""
    return name_objects([(candidate.label or item['label'], candidate.zone_id, candidate.object_id)
                         for candidate in candidates])
