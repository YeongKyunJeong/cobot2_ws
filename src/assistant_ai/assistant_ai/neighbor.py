"""위아래 문제 사이에 쓴 글씨가 어느 문제의 것인지 가려, 문제마다 제 글씨만 보이는 사진을 만든다. ROS와 OCR 모델을 부르지 않는다.

학생은 답을 아래 문제의 번호 바로 위나 번호와 같은 높이에도 쓴다. 번호 높이에서 곧게 자르면 그 답이 위 문제에서는 잘리고,
아래 문제에서는 자기 답처럼 읽힌다(132쪽 06번의 답 'x=-2'가 07번의 문제로 읽혔다).
"""
import cv2
import numpy as np

from assistant_ai.problems import compare_paper


def find_parts(image, config):
    """사진에서 이어진 글씨 조각마다 번호를 적은 배열, 조각의 (x0, y0, x1, y1) 배열, 어두운 정도, 종이색 사진을 반환한다.

    뒷면이 비친 글씨는 손글씨와 인쇄된 줄을 하나로 이어 버리므로 뺀다. 그보다 진한 것만 글씨로 본다.
    """
    lab, paper, valid = compare_paper(image, config)
    dark = np.where(valid, 1 - cv2.GaussianBlur(lab[..., 0], (0, 0), config['ink_blur']) / np.maximum(paper[..., 0], 1), 0)
    _, label, stats, _ = cv2.connectedComponentsWithStats((dark > config['part_dark']).astype(np.uint8))
    boxes = np.array([(x, y, x + w, y + h) if area >= 6 else (-1, -1, -1, -1) for x, y, w, h, area in stats[1:].tolist()]).reshape(-1, 4)
    return label, boxes, dark, cv2.cvtColor(paper.astype(np.uint8), cv2.COLOR_LAB2BGR)


def follow_line(boxes, mark, digit, right):
    """번호 mark에서 오른쪽으로 이어지는 인쇄된 줄의 조각(참, 거짓)과, 조각마다 그 자리에서 줄의 가운데 높이를 반환한다.

    책이 휘거나 사진이 기울면 줄도 기운다. 가까운 글자들의 높이로 기울기를 재며 따라간 뒤, 지나온 글자들에 곡선을 맞춰 다시 고른다.
    """
    level = (mark[1] + mark[3]) / 2
    path = [(float(mark[0]), level), (float(mark[2]), level)]
    x, y, tall = (boxes[:, 0] + boxes[:, 2]) / 2, (boxes[:, 1] + boxes[:, 3]) / 2, boxes[:, 3] - boxes[:, 1]
    number = (boxes[:, 0] >= mark[0] - 2) & (boxes[:, 2] <= mark[2] + 2) & (boxes[:, 1] >= mark[1] - 3) & (boxes[:, 3] <= mark[3] + 3)
    row = (boxes[:, 0] >= mark[2] - 2) & (boxes[:, 0] < right) & ~number
    for index in np.argsort(boxes[:, 0]):
        if not row[index]:
            continue
        near = [spot for spot in path if spot[0] > x[index] - 8 * digit]
        lean = np.polyfit(*zip(*near), 1)[0] if len(near) > 5 and near[-1][0] - near[0][0] > 3 * digit else 0
        level = path[-1][1] + np.clip(lean, -0.15, 0.15) * (x[index] - path[-1][0])
        if 0.4 * digit < tall[index] < 1.3 * digit and abs(y[index] - level) < 0.35 * digit:  # 쉼표나 분자는 줄의 높이가 아니다
            path.append((float(x[index]), level + 0.4 * (y[index] - level)))
    xs, ys = np.array(sorted(path)).T
    curve = np.interp(x, xs, ys)
    if len(path) > 7 and xs[-1] - xs[0] > 5 * digit:
        curve = np.where((x > xs[0]) & (x < xs[-1]), np.polyval(np.polyfit(xs, ys, 2), x), curve)
    return number | row & (boxes[:, 1] < curve + 0.45 * digit) & (boxes[:, 3] > curve - 0.45 * digit) & (tall < 2.2 * digit), curve


def has_bar(dark, upper, lower, digit, config):
    """위아래로 놓인 두 조각 사이에 분수의 가로선이 있는지 판단한다. 가로선은 분자와 분모보다 양쪽으로 조금 더 길다.

    흐린 사진에서는 가로선이 분자나 분모에 붙어 한 조각이 되므로 두 조각의 끝부분까지 살핀다.
    """
    edge, reach = config['part_bar'] * digit, 0.3 * digit
    left, right = min(upper[0], lower[0]) - edge, max(upper[2], lower[2]) + edge
    rows = dark[max(int(upper[3] - reach), 0):int(lower[1] + reach) + 1, max(int(left), 0):int(right) + 1]
    return bool((rows > config['part_blank']).mean(axis=1).max(initial=0) >= 0.9)


def find_above(boxes, dark, problem, digit, config):
    """문제의 첫 줄 위에 따로 떨어진 글씨 조각과, 첫 줄에 속한 조각을 (참, 거짓) 배열 두 개로 반환한다.

    위의 것은 위 문제에 쓴 답이다. 바로 아래 줄에 인쇄된 글자가 있는 것과, 그 옆에 이어 쓴 것만 고른다.
    분자는 바로 아래에 분수의 가로선이 있어 빠지고, 번호 위의 안내문과 장식은 왼쪽 끝이 번호와 맞아 빠진다.
    """
    mark, (left, _, right, _) = problem.mark, problem.box
    member, level = follow_line(boxes, mark, digit, right)
    x0, y0, x1, y1 = boxes.T
    tall, wide = y1 - y0, x1 - x0
    main = member & (tall > 0.4 * digit) & (abs((y0 + y1) / 2 - level) < 0.3 * digit) & (x0 > mark[2])
    # 상자의 테두리는 글씨가 아니다
    float_ = (x0 >= left) & (x0 < right) & (y0 > mark[1] - 4 * digit) & ~member & (wide < config['line_width'] * digit) & (tall < 3 * digit) & (y1 <= level - 0.38 * digit)
    above = np.zeros(len(boxes), bool)
    for index in np.flatnonzero(float_ & (tall > 0.4 * digit)):
        for under in np.flatnonzero(main & (x0 < x1[index]) & (x1 > x0[index]) & (y0 >= y1[index] + config['part_gap'] * digit)):
            above[index] |= not has_bar(dark, boxes[index], boxes[under], digit, config)
    waiting = True
    while waiting:  # '='나 '-'처럼 아래에 인쇄된 글자가 없는 조각도 이어 쓴 것이면 함께 고른다
        waiting = False
        for index in np.flatnonzero(float_ & ~above):
            if (above & (x0 < x1[index] + 0.8 * digit) & (x1 > x0[index] - 0.8 * digit) & (y0 < y1[index]) & (y1 > y0[index])).any():
                above[index] = waiting = True
    if x0[above & (y1 > mark[1] - digit)].min(initial=right) < mark[2] + 0.2 * digit:
        above[:] = False
    return above, member


def paint(photo, label, chosen, paper, rows=slice(None)):
    """사진에서 고른 조각을 둘레의 번진 곳까지 종이색으로 지운다. rows의 줄에서만 지운다."""
    area = cv2.dilate(np.isin(label, np.flatnonzero(chosen) + 1).astype(np.uint8), np.ones((5, 5), np.uint8)) > 0
    keep = np.zeros(area.shape, bool)
    keep[rows] = area[rows]
    photo[keep] = paper[keep]


def keep_own(image, problems, config):
    """cut_problems가 찾은 Problem마다 (다른 문제의 글씨를 지운 사진, 넓힌 칸)을 반환한다. 고칠 것이 없으면 받은 사진과 칸 그대로다.

    위 문제의 답이 이 문제의 칸에 들어왔으면 지우고, 이 문제의 답이 아래 문제의 첫 줄 옆까지 내려갔으면 칸을 그만큼 넓힌다.
    """
    label, boxes, dark, paper = find_parts(image, config)
    sizes = [problem.mark[3] - problem.mark[1] for problem in problems]
    lines = [find_above(boxes, dark, problem, digit, config) for problem, digit in zip(problems, sizes)]
    tall = boxes[:, 3] - boxes[:, 1]
    results = []
    for problem, digit, (above, _) in zip(problems, sizes, lines):
        photo, (left, top, right, bottom) = image, problem.box
        # 조금 걸친 획은 글자로 읽히지 않으므로 그대로 둔다
        if (above & (tall > 0.5 * digit) & (boxes[:, 3] - top > config['part_inside'] * tall)).any():
            photo = image.copy()
            paint(photo, label, above, paper)
        below = [index for index, other in enumerate(problems) if other.box[1] > top and other.box[0] < right and other.box[2] > left]
        if below:
            under = min(below, key=lambda index: problems[index].mark[1])
            own, line = lines[under]
            low = own & (boxes[:, 3] > bottom)
            if (low & (tall > 0.5 * digit)).any():
                photo = image.copy() if photo is image else photo
                bottom = int(boxes[low][:, 3].max() + 0.2 * digit)
                paint(photo, label, line, paper)
                paint(photo, label, ~own, paper, slice(problem.box[3], bottom))
        results.append((photo, (left, top, right, bottom)))
    return results
