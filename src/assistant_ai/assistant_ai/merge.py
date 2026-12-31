"""같은 문제를 찍은 여러 사진을 겹쳐 더 선명한 사진 하나로 만든다. ROS와 OCR 모델을 부르지 않는다.

책의 지수는 사진에서 7픽셀밖에 안 되어 한 장으로는 '(-2/3)^2'의 2를 빠뜨리거나 3을 2로 읽는다. 로봇이 조금씩 움직이며 찍은 사진들은
글씨가 픽셀에 걸리는 자리가 서로 달라, 자리를 맞추어 평균을 내면 잡티가 줄고 작은 글씨가 살아난다.
책은 휘어 있어 사진 전체를 한 번에 맞추면 옆이나 아래의 글씨가 어긋난다. 그래서 대강 맞춘 뒤 곳곳을 따로 맞추고, 그래도 다른 곳은 겹치지 않는다.
"""
import cv2
import numpy as np

from assistant_ai.vote import pick_shots

STOP = (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 40, 1e-4)


def find_light(image, spread):
    """사진의 둘레 밝기를 반환한다. spread는 둘레로 볼 거리(픽셀)다. 천천히 변하는 값이라 작은 사진에서 구해 키운다."""
    small = max(int(spread / 3), 1)
    height, width = image.shape[:2]
    light = cv2.GaussianBlur(cv2.resize(image, (max(width // small, 1), max(height // small, 1)), interpolation=cv2.INTER_AREA), (0, 0), spread / small)
    return np.maximum(cv2.resize(light, (width, height), interpolation=cv2.INTER_LINEAR), 1)


def flatten(image):
    """둘레의 밝기로 나눈 흑백 사진을 반환한다. 종이는 1에 가깝고 글씨는 그보다 작다. 그늘이 달라도 글씨끼리 맞출 수 있다."""
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY).astype(np.float32)
    return gray / find_light(gray, 15)


def to_bytes(flat):
    """flatten의 결과를 OpenCV가 받는 0~255 사진으로 바꾼다."""
    return (flat.clip(0, 1.2) / 1.2 * 255).astype(np.uint8)


def match_photo(goal, shot, spots, finder):
    """goal(기준 사진의 문제 칸)과 shot의 사진을 대강 맞춘다. (shot에서 쓸 부분의 왼쪽 위, 그 부분의 flatten, goal의 자리를 그 부분의 자리로 옮기는 3×3 행렬)이고 맞추지 못하면 None이다.

    글씨의 특징점으로 맞춘 다음, 글씨 모양 전체가 가장 비슷해지도록 기울기와 원근까지 맞춘다.
    """
    x0, y0, x1, y1 = shot.box
    edge = int(2 * shot.digit)
    left, top = max(x0 - edge, 0), max(y0 - edge, 0)
    part = flatten(shot.photo[top:y1 + edge, left:x1 + edge])
    points, marks = finder.detectAndCompute(to_bytes(part), None)
    if marks is None or len(points) < 8:
        return None
    pairs = [one for one, other in (pair for pair in cv2.BFMatcher().knnMatch(spots[1], marks, k=2) if len(pair) == 2) if one.distance < 0.75 * other.distance]
    if len(pairs) < 8:
        return None
    found, _ = cv2.estimateAffine2D(np.float32([spots[0][pair.queryIdx].pt for pair in pairs]), np.float32([points[pair.trainIdx].pt for pair in pairs]), ransacReprojThreshold=2)
    if found is None:
        return None
    try:
        _, warp = cv2.findTransformECC(goal, part, np.vstack([found, [0, 0, 1]]).astype(np.float32), cv2.MOTION_HOMOGRAPHY, STOP, None, 3)
    except cv2.error:
        return None  # 겹치는 곳이 모자라거나 모양이 너무 다르다
    return (left, top), part, warp


def find_shift(goal, moved, digit):
    """대강 맞춘 moved가 goal에서 곳곳마다 얼마나 어긋났는지 (가로, 세로) 픽셀로 반환한다. 글씨에서 잰 값을 둘레의 빈 종이로 퍼뜨린다."""
    shift = cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_MEDIUM).calc(to_bytes(goal), to_bytes(moved), None)
    ink = cv2.dilate((goal < 0.9).astype(np.float32), np.ones((3, 3))) + 1e-3
    return cv2.GaussianBlur(shift * ink[..., None], (0, 0), 0.8 * digit) / cv2.GaussianBlur(ink, (0, 0), 0.8 * digit)[..., None]


def find_alike(goal, moved, digit):
    """goal과 moved가 곳곳에서 얼마나 닮았는지(-1~1) 반환한다. 둘 다 빈 종이인 곳은 1이다."""
    def blur(values):
        """번호 글자만 한 둘레의 평균을 구한다."""
        return cv2.GaussianBlur(values, (0, 0), 0.6 * digit)

    one, two = blur(goal), blur(moved)
    first, second = blur(goal * goal) - one * one, blur(moved * moved) - two * two
    return np.where(np.maximum(first, second) < 4e-4, 1, (blur(goal * moved) - one * two) / np.sqrt(np.maximum(first * second, 1e-10)))


def carry_spots(base, spots, shots):
    """base의 문제 칸 사진에 있는 점들((x, y)의 목록)이 다른 Shot의 문제 칸 사진에서는 어디인지 사진마다 차례로 구한다. 맞추지 못한 사진은 None이다.

    흐린 사진에서는 네모 칸의 테두리가 보이지 않으므로, 또렷한 사진에서 찾은 자리를 옮겨 쓴다.
    """
    (x0, y0, x1, y1), finder = base.box, cv2.SIFT_create(contrastThreshold=0.02)
    goal = flatten(base.photo[y0:y1, x0:x1])
    marks = finder.detectAndCompute(to_bytes(goal), None)
    for shot in shots:
        found = match_photo(goal, shot, marks, finder) if marks[1] is not None and len(marks[0]) >= 8 else None
        yield found and cv2.perspectiveTransform(np.float32([spots]), found[2].astype(np.float32))[0] + np.float32(found[0]) - np.float32(shot.box[:2])


def merge_shots(shots, down, config, share=1):
    """Shot 목록을 첫 사진의 문제 칸에 맞추어 겹친 사진과 겹친 장수를 반환한다. 사진은 merge_scale배로 커진다.

    down은 문제 칸의 아래쪽 끝(첫 사진의 픽셀)이고, share는 첫 사진을 섞는 몫이다. 0에 가까우면 첫 사진은 자리만 정하고 다른 사진이 없는 곳에만 쓰인다.
    """
    base, scale = shots[0], config['merge_scale']
    x0, y0, x1, _ = base.box
    image = base.photo[y0:down, x0:x1]
    goal, finder = flatten(image), cv2.SIFT_create(contrastThreshold=0.02)
    spots = finder.detectAndCompute(to_bytes(goal), None)
    height, width = goal.shape
    size, wide = (width * scale, height * scale), 1.5 * scale * base.digit
    first = cv2.resize(image, size, interpolation=cv2.INTER_CUBIC).astype(np.float32)
    total, weight, count, light = first * share, np.full(first.shape[:2], share, np.float32), 1, find_light(first, wide)
    near = np.stack(np.meshgrid(np.arange(width, dtype=np.float32), np.arange(height, dtype=np.float32)), axis=-1)
    far = (np.stack(np.meshgrid(np.arange(size[0], dtype=np.float32), np.arange(size[1], dtype=np.float32)), axis=-1) + 0.5) / scale - 0.5
    for shot in shots[1:] if spots[1] is not None and len(spots[0]) >= 8 else ():
        if (found := match_photo(goal, shot, spots, finder)) is None:
            continue
        corner, part, warp = found
        moved = cv2.warpPerspective(part, warp, (width, height), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP, borderMode=cv2.BORDER_REPLICATE)
        shift = find_shift(goal, moved, base.digit)
        fixed = cv2.remap(moved, near + shift, None, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        good = cv2.erode((find_alike(goal, fixed, base.digit) >= config['merge_alike']).astype(np.uint8), np.ones((5, 5), np.uint8))
        if not (goal < 0.9).any() or good[goal < 0.9].mean() < config['merge_share']:
            continue
        places = cv2.perspectiveTransform(far + cv2.resize(shift, size, interpolation=cv2.INTER_LINEAR), warp.astype(np.float32)) + np.float32(corner)
        one = cv2.remap(shot.photo, places, None, cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE).astype(np.float32)
        trust = cv2.GaussianBlur(cv2.resize(good.astype(np.float32), size, interpolation=cv2.INTER_LINEAR), (0, 0), 0.2 * scale * base.digit)
        total, weight, count = total + (one * light / find_light(one, wide)) * trust[..., None], weight + trust, count + 1
    mean = total / weight[..., None]
    return np.clip(mean + config['merge_sharp'] * (mean - cv2.GaussianBlur(mean, (0, 0), 0.12 * scale * base.digit)), 0, 255).astype(np.uint8), count


def clear_shots(shots, config):
    """같은 문제의 Shot 목록을 서로 다른 사진끼리 겹쳐 또렷한 Shot read_photos장으로 바꾼다. 겹칠 사진이 모자라면 빈 목록이다.

    가장 선명한 사진 하나를 모두의 기준으로 삼는다. 사진마다 기준이 다르면 책 가운데에 가려진 사진이 기준이 되기도 한다.
    둘째부터는 기준 사진을 아주 옅게만 섞는다. 그래야 따로 찍은 사진처럼 서로 견줄 수 있다.
    """
    picked, count, clear = [shot for shot in pick_shots(shots, config) if shot.photo is not None], config['read_photos'], []
    for first in range(count):
        others = picked[1 + first::count][:config['merge_photos']]
        if len(others) < 2:
            break
        base = picked[0]
        (x0, y0, x1, y1), photo = base.box, base.photo.copy()
        picture, merged = merge_shots([base, *others], y1, config, 0.05 if clear else 1)
        if merged > 2:
            photo[y0:y1, x0:x1] = cv2.resize(picture, (x1 - x0, y1 - y0), interpolation=cv2.INTER_AREA)
            clear.append(base._replace(image=photo[y0:y1, x0:x1], photo=photo, name=f'{base.name}+{first}'))
    return clear if len(clear) > 1 else []
