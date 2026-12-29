"""카메라 영상에서 찾은 물건을 로봇에 보낼 관측 결과(Scene)로 바꾼다. 카메라와 ROS 통신을 사용하지 않는다.

좌표는 카메라 광학 좌표계이며 단위는 m다(x 오른쪽, y 아래, z 앞). 물건은 종류마다 하나라고 본다.
"""
from collections import Counter

import cv2
import numpy as np
from assistant_interfaces.msg import ObjectCandidate

from .cloud import compare_size, measure, to_rays
from .detect import find_direction

LABELS = {'math_book': '수학책', 'pen': '펜', 'eraser': '지우개', 'board_eraser': '칠판지우개'}


def center_point(depth, contour, matrix, config):
    """보이는 면의 가운데 한 점 (x, y, z)를 반환한다. 거리값이 부족하면 None이다.

    튀는 거리값에 끌려가지 않게 가운데에서 가까운 픽셀 여러 개의 중간값을 쓴다. depth 단위는 mm다.
    """
    mask = cv2.fillPoly(np.zeros(depth.shape, np.uint8), [contour], 1).astype(bool)
    pixels = np.argwhere(mask)[:, ::-1]
    known = pixels[depth[mask] > 0]
    if not len(known) or len(known) < config['min_depth_ratio'] * len(pixels):
        return None
    center = pixels.mean(axis=0)
    near = known[np.argsort(((known - center) ** 2).sum(axis=1))[:config['point_pixels']]]
    distance = np.median(depth[near[:, 1], near[:, 0]]) / 1000
    return to_rays([near[0]], matrix)[0] * distance


def look_at_book(depth, contour, matrix, config):
    """책의 면을 재서 (책 상태, 가운데 좌표)를 반환한다. 좌표는 크기가 맞을 때만 있고 아니면 None이다.

    기운 책은 화면에서 가까운 쪽이 크게 보여 픽셀의 가운데가 실제 가운데와 어긋난다.
    """
    surface, _ = measure(depth, contour, matrix, config)
    if surface is None:
        return 'UNKNOWN', None
    result = compare_size(surface, config['sizes']['math_book'], config['size_tolerance'])
    center = surface.corners.mean(axis=0) if result == 'ok' else None
    cut = contour.min() <= 1 or (contour.max(axis=0) >= np.subtract(depth.shape[::-1], 2)).any()
    # 윗면만 보이거나, 화면 밖으로 잘려 펼친 책이 한 쪽 크기로 보일 수 있으면 닫혔다고 하지 않는다.
    if surface.kind != 'cover' or (cut and result == 'ok'):
        return 'UNKNOWN', center
    return {'ok': 'CLOSED', 'big': 'OPEN'}.get(result, 'UNKNOWN'), center


def set_direction(orientation, contour, shape, config):
    """화면에서 본 긴 쪽의 방향을 카메라 z축 회전으로 orientation에 채운다. 모르면 네 값 모두 0이다.

    카메라가 물건을 똑바로 내려다볼 때의 방향이며, 펜이 얼마나 기울었는지는 담지 않는다.
    """
    angle = find_direction(contour, shape, config['min_long_ratio'])
    half = np.radians(angle or 0) / 2
    orientation.z, orientation.w = (0.0, 0.0) if angle is None else (np.sin(half), np.cos(half))


def fill_scene(scene, goal, objects, depth, matrix, places, config):
    """찾은 물건 중 요청한 종류를 scene에 채운다. 못 찾은 것은 오류가 아니므로 목록만 비운다.

    places는 {(구역, 종류): 자리 이름}이며 없는 조합은 요청한 구역 이름을 그대로 쓴다.
    """
    objects = [item for item in objects if item[0] in goal.class_ids]
    count = Counter()
    for name, score, contour in sorted(objects, key=lambda item: item[2][:, 0].mean()):
        count[name] += 1
        found = ObjectCandidate(
            object_id=f'{name}_{count[name]}', class_id=name, label=LABELS[name], confidence=score,
            zone_id=places.get((goal.zone_id, name), goal.zone_id))
        point = None
        if name == 'math_book':
            scene.book_state, point = look_at_book(depth, contour, matrix, config)
        else:
            set_direction(found.grasp_pose.orientation, contour, depth.shape, config)
        if point is None:
            point = center_point(depth, contour, matrix, config)
        if point is not None:
            found.grasp_valid = True
            position = found.grasp_pose.position
            position.x, position.y, position.z = map(float, point)
        scene.objects.append(found)
    if count['math_book'] > 1:
        scene.book_state = 'UNKNOWN'
    if goal.purpose == 'VERIFY':
        scene.verification = verify(scene.objects, goal.expected_object_id)


def verify(objects, expected):
    """찾던 물건이 화면에 보이면 MATCH, 없으면 MISMATCH다. 같은 종류가 여럿이면 구별할 수 없어 UNKNOWN이다."""
    name = expected.rsplit('_', 1)[0]
    if sum(item.class_id == name for item in objects) > 1:
        return 'UNKNOWN'
    return 'MATCH' if any(item.object_id == expected for item in objects) else 'MISMATCH'
