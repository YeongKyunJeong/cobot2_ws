"""쪽 아래 바깥쪽 구석에 인쇄된 쪽 번호('130 Ⅲ. 문자의 사용과 식', '2. 일차방정식 131')를 찾아 읽는다. ROS와 OCR 모델을 직접 부르지 않는다.

자리는 글자의 모양과 배치로 찾고, 숫자만 잘라 모델로 읽는다. 사진 여러 장이 같게 읽혀야 믿고, 아니면 모른다고 한다.
"""
import re
from collections import Counter, namedtuple

import cv2
import numpy as np

from assistant_ai.problems import compare_paper, find_ink

# image는 쪽 번호의 숫자만 자른 사진, sharp는 선명도, name은 사진 이름, line은 단원 이름까지 합친 줄이 사진에서 있는 곳(x0, y0, x1, y1)
Foot = namedtuple('Foot', 'image sharp name line', defaults=[None])


def find_boxes(ink):
    """글씨 배열에서 글자 하나씩의 (x0, y0, x1, y1)을 배열로 반환한다. 작은 점과 상자 테두리처럼 큰 것은 뺀다."""
    return np.array([(x, y, x + w, y + h) for x, y, w, h, area
                     in cv2.connectedComponentsWithStats(ink)[2][1:] if area >= 8 and h < 60]).reshape(-1, 4)


def join_digits(first, line, tall, left):
    """바깥쪽 숫자 first에서 안쪽으로 크기가 같은 숫자를 이어 붙인 상자를 반환한다. line은 같은 줄의 글자, tall은 숫자의 높이다."""
    box = [int(value) for value in first]
    level = (abs(line[:, 1] - box[1]) <= 0.25 * tall) & (abs(line[:, 3] - box[3]) <= 0.25 * tall)
    digits = line[level]
    for x0, y0, x1, y1 in digits[np.argsort(digits[:, 0])][::1 if left else -1]:
        space = x0 - box[2] if left else box[0] - x1
        if -2 <= space <= 0.45 * tall and (x1 > box[2] if left else x0 < box[0]):
            box = [min(box[0], int(x0)), min(box[1], int(y0)), max(box[2], int(x1)), max(box[3], int(y1))]
    return box


def join_title(title, box, size, left, config):
    """쪽 번호 box에 안쪽으로 이어진 단원 이름을 합친 상자를 반환한다. 많이 띄어 썼거나 숫자보다 큰 글씨는 학생이 쓴 것이므로 넣지 않는다."""
    line = [int(value) for value in box]
    for x0, y0, x1, y1 in sorted(title.tolist(), key=lambda piece: piece[0] if left else -piece[2]):
        if y1 - y0 > 1.2 * size:
            continue
        if (x0 - line[2] if left else line[0] - x1) > config['foot_gap'][1] * size:
            break
        line = [min(line[0], x0), min(line[1], y0), max(line[2], x1), max(line[3], y1)]
    return tuple(line)


def is_black(image, ink, box, config):
    """숫자가 종이보다 충분히 어둡고 검은색인지 판단한다. 문제 번호는 색이 있고, 뒷면이 비친 글자와 식은 흐리다."""
    x0, y0, x1, y1 = box
    lab, paper, _ = compare_paper(image, config)
    part = slice(y0, y1), slice(x0, x1)
    light, red, yellow = (cv2.GaussianBlur(lab, (0, 0), 1).astype(np.float32) - paper)[part][ink[part] > 0].mean(axis=0)
    return -light >= config['foot_dark'] * paper[part][..., 0].mean() and np.hypot(red, yellow) <= config['foot_color']


def find_foot(image, side, config):
    """사진에서 쪽 번호가 있는 곳 (x0, y0, x1, y1)과, 단원 이름까지 합친 줄이 있는 곳을 반환한다. 보이지 않으면 None이다.

    side는 로봇이 찍는 쪽('left', 'right')이다.

    쪽 번호는 바깥쪽과 아래쪽이 비어 있고, 안쪽으로 한 칸 띄어 숫자보다 작은 글자로 단원 이름이 있으며, 식보다 굵고 검다.
    문제 번호와 식, 손글씨는 이 가운데 하나 이상이 달라서 빠진다.
    """
    ink, left = find_ink(image, config), side == 'left'
    boxes, height = find_boxes(ink), len(ink)
    tall = boxes[:, 3] - boxes[:, 1]
    low, high = config['foot_height']
    for box in sorted(boxes[(tall >= low) & (tall <= high) & (boxes[:, 3] < height)].tolist(), key=lambda box: -box[3]):
        size = box[3] - box[1]
        line = boxes[(boxes[:, 1] < box[3] - 0.2 * size) & (boxes[:, 3] > box[1] + 0.2 * size) & (tall > 0.2 * size) & (tall < 3 * size)]
        # 바깥쪽에 글자가 있으면 줄의 맨 끝이 아니다
        outside = box[0] - line[:, 2] if left else line[:, 0] - box[2]
        if ((outside >= -1) & (outside < config['foot_blank'] * size)).any():
            continue
        x0, y0, x1, y1 = join_digits(box, line, size, left)
        inside = line[:, 0] - x1 if left else x0 - line[:, 2]
        title = line[(inside >= -1) & (inside < 9 * size)]
        if not config['foot_width'][0] * size <= x1 - x0 <= config['foot_width'][1] * size or not len(title):
            continue
        small = np.median(title[:, 3] - title[:, 1]) / size
        near, far = x0 - (3 if left else 8) * size, x1 + (8 if left else 3) * size
        under = (boxes[:, 1] > y1 + 0.8 * size) & (boxes[:, 1] < y1 + 2 * size) & (boxes[:, 0] < far) & (boxes[:, 2] > near) & (tall > 0.3 * size)
        long = title[:, 2].max() - title[:, 0].min() >= config['foot_long'] * size  # 글자가 서로 붙어 찍히기도 해서 개수가 아니라 길이를 본다
        if (long and config['foot_gap'][0] <= inside[inside >= -1].min() / size <= config['foot_gap'][1] and small <= config['foot_title']
                and ink[y0:y1, x0:x1].mean() >= config['foot_bold'] and not under.any()
                and is_black(image, ink, (x0, y0, x1, y1), config)):
            return (x0, y0, x1, y1), join_title(title, (x0, y0, x1, y1), size, left, config)
    return None


def cut_foot(image, side, name, config, marks=()):
    """사진에 쪽 번호가 보이면 숫자만 잘라 Foot을, 보이지 않으면 None을 반환한다.

    marks는 그 쪽에서 찾은 문제 번호의 자리다. 쪽 번호는 모든 문제 번호보다 아래에 있으므로, 아니면 잘못 찾은 것이다.
    """
    found = find_foot(image, side, config)
    if not found or any(mark[3] > found[0][1] for mark in marks):
        return None
    (x0, y0, x1, y1), line = found
    edge = int(0.4 * (y1 - y0))  # 단원 이름과의 간격보다 좁아 옆 글자가 들어오지 않는다
    cut = image[max(y0 - edge, 0):y1 + edge, max(x0 - edge, 0):x1 + edge]
    gray = cv2.cvtColor(cut, cv2.COLOR_BGR2GRAY).astype(np.float32)
    return Foot(cut, float(cv2.Laplacian(gray, cv2.CV_32F).std() / max(np.ptp(gray), 1)), name, line)


def wipe_foot(shot, foot, config):
    """문제 사진에서 쪽 번호 줄 foot(x0, y0, x1, y1)을 종이색으로 지운 Shot을 반환한다. 그 옆에 글씨가 있으면 그 줄 바로 아래까지 넓힌다.

    다른 단의 문제이거나 아래에 다른 문제가 있으면 그대로 둔다. 글씨가 없는데도 넓히면 흐린 사진이 저마다 다르게 읽힌다(81쪽 19번).
    """
    edge = config['foot_edge'] * shot.digit
    x0, y0, x1, y1 = (max(int(value), 0) for value in (foot[0] - edge, foot[1] - edge, foot[2] + edge, foot[3] + edge))
    left, top, right, bottom = shot.box
    if x0 >= right or x1 <= left or y0 >= shot.floor:
        return shot
    photo = shot.photo.copy()
    paper = cv2.cvtColor(compare_paper(photo, config)[1].astype(np.uint8), cv2.COLOR_LAB2BGR)
    photo[y0:y1, x0:x1] = paper[y0:y1, x0:x1]
    low = min(int(foot[3] + config['foot_room'] * shot.digit), shot.floor)
    if low > bottom and find_ink(photo, config)[bottom:low, left:right].sum() > config['foot_ink'] * shot.digit ** 2:
        bottom = low
    return shot._replace(photo=photo, image=photo[top:bottom, left:right], box=(left, top, right, bottom))


def wipe_feet(shots, config):
    """같은 문제의 Shot 목록에서 쪽 번호와 단원 이름이 인쇄된 줄을 지운 목록을 반환한다.

    단의 맨 아래 문제는 그 줄까지 함께 잘려 답으로 읽히기도 한다. 학생이 그 옆이나 아래에도 답을 쓰므로 위에서 자르지 않고 그 줄만 지운다.
    그 줄을 못 찾은 사진은 번호가 비슷한 크기로 찍힌 다른 사진에서 잰 자리를 쓴다. 로봇은 같은 높이에서 찍어 문제 번호에서 그 줄까지의 거리가 거의 같다.
    """
    # 아래에 다른 문제가 보인 사진이 여럿이면 맨 아래 문제가 아니다. 아래 번호를 놓친 사진을 쪽 번호까지 넓히면 아래 문제가 섞인다(80쪽 15번)
    if not any(shot.foot for shot in shots) or sum(shot.floor < len(shot.photo) for shot in shots) > 1:
        return shots
    clean = []
    for shot in shots:
        near = [np.array(other.foot) - other.mark[:2] * 2 for other in shots if other.foot and abs(other.digit - shot.digit) <= config['foot_alike']]
        foot = shot.foot or (np.median(near, axis=0) + shot.mark[:2] * 2 if near else None)
        clean.append(shot if foot is None else wipe_foot(shot, foot, config))
    return clean


def parse_page(text, side, config):
    """읽은 글이 그 쪽에 있을 수 있는 쪽 번호면 숫자 글자로, 아니면 빈 글을 반환한다. 책의 왼쪽은 짝수, 오른쪽은 홀수이고, '08'은 문제 번호다."""
    found = re.fullmatch(r'\D{0,2}([1-9]\d{0,2})\D{0,2}', text.strip())
    low, high = config['book_pages']
    good = found and low <= int(found[1]) <= high and int(found[1]) % 2 == (side == 'right')
    return found[1] if good else ''


def read_page(feet, side, read, config):
    """Foot 목록을 선명한 순서로 읽어 쪽 번호를 정한다. read는 (사진, 최대 글자 수)를 받아 글자를 돌려주는 함수다.

    foot_votes장이 같게 읽히면 바로 정한다. foot_photos장까지 읽어도 정해지지 않으면 빈 글을 반환한다.
    """
    votes = Counter()
    for foot in sorted(feet, key=lambda foot: (-foot.sharp, foot.name))[:config['foot_photos']]:
        big = cv2.resize(foot.image, None, fx=4, fy=4, interpolation=cv2.INTER_CUBIC)
        page = parse_page(read(big, 12), side, config)
        votes[page] += 1
        if page and votes[page] >= config['foot_votes']:
            return page
    return ''
