"""페이지 사진에서 문제 번호를 찾아 문제별로 자른다. ROS와 OCR 모델을 직접 부르지 않는다.

사진(BGR)은 글씨가 바로 선 방향이어야 한다. 번호는 줄 맨 앞에 있는 두 자리 숫자(01, 12)여야 하며 색은 상관없다.
장식이 붙은 번호는 주황색일 때만 찾는다.
"""
import re
from collections import namedtuple

import cv2
import numpy as np

# number는 문제 번호, page는 쪽(찍는 쪽을 알려 주면 0은 왼쪽 쪽·1은 오른쪽 쪽, 아니면 화면에서 왼쪽부터 센 순서), box는 자를 곳(x0, y0, x1, y1 픽셀),
# mark는 번호가 있는 곳, complete는 문제가 가려지거나 잘리지 않았는지
Problem = namedtuple('Problem', 'number page box mark complete')


def compare_paper(image, config):
    """사진의 Lab 값과 바로 옆 종이의 Lab 값, 종이인지 표시한 배열을 반환한다. 옆 종이와 비교하면 그림자에 덜 흔들린다."""
    lab = cv2.cvtColor(image, cv2.COLOR_BGR2LAB)
    height, width = lab.shape[:2]
    small = cv2.resize(lab, (width // 4, height // 4), interpolation=cv2.INTER_AREA)
    paper = cv2.resize(cv2.merge([cv2.medianBlur(layer, 31) for layer in cv2.split(small)]), (width, height))
    paper = paper.astype(np.float32)
    colored = np.hypot(paper[..., 1] - 128, paper[..., 2] - 128)
    return lab, paper, (paper[..., 0] > config['min_paper']) & (colored < config['max_paper_color'])


def find_ink(image, config):
    """옆 종이보다 어두운 글씨 픽셀을 1로 표시한 배열을 반환한다."""
    lab, paper, valid = compare_paper(image, config)
    text = cv2.GaussianBlur(lab[..., 0], (0, 0), config['ink_blur'])
    return (valid & (text < paper[..., 0] * (1 - config['min_dark']))).astype(np.uint8)


def find_orange(image, digit, config):
    """주황색 번호를 (x0, y0, x1, y1) 목록으로 반환한다. 장식 상자에 붙거나 첫 숫자가 흐려도 찾는다.

    덩어리의 오른쪽 아래 끝만 믿고 두 숫자의 크기로 자리를 정한다. digit은 번호 글자의 높이(픽셀)다.
    옅은 색 상자의 가장자리도 종이보다 주황색이므로, 글씨만큼 어둡지 않은 덩어리는 뺀다.
    """
    lab, paper, valid = compare_paper(image, config)
    light, red, yellow = cv2.split(cv2.GaussianBlur(lab, (0, 0), 1).astype(np.float32) - paper)
    spots = valid & (yellow + red / 2 > config['min_orange']) & (light < -5)
    mask = cv2.morphologyEx(spots.astype(np.uint8), cv2.MORPH_CLOSE, np.ones((5, 13), np.uint8))
    height, width = mask.shape
    marks = []
    for x, y, w, h, _ in cv2.connectedComponentsWithStats(mask)[2][1:]:
        if not (0.6 * digit <= h <= 2.1 * digit and 0.6 <= w / h <= 2.8
                and x + w > 1.3 * digit and x > 0 and y > 0 and x + w < width and y + h < height):
            continue
        part = slice(y, y + h), slice(x, x + w)
        if np.percentile(light[part][spots[part]], 20) < -config['orange_dark']:
            marks.append((int(x + w - 1.3 * digit), int(y + h - digit), int(x + w), int(y + h)))
    return marks


def find_marks(ink, config):
    """줄 맨 앞에 크기가 같은 글자 두 개가 붙어 있는 곳을 (x0, y0, x1, y1) 목록으로 반환한다. 번호가 아닌 것도 섞여 있다."""
    boxes = np.array([(x, y, x + w, y + h) for x, y, w, h, area
                      in cv2.connectedComponentsWithStats(ink)[2][1:] if area >= 8]).reshape(-1, 4)
    low, high = config['digit_height']
    narrow, widest = config['number_width']
    height, width = ink.shape
    marks = []
    for x0, y0, x1, y1 in boxes:
        tall = y1 - y0
        if not low <= tall <= high or x1 - x0 > 1.7 * tall:
            continue
        line = boxes[(boxes[:, 1] < y1 - 0.2 * tall) & (boxes[:, 3] > y0 + 0.2 * tall)]
        before = (line[:, 2] <= x0 + 1) & (line[:, 2] > x0 - config['left_blank'] * tall)
        size, long = line[:, 3] - line[:, 1], line[:, 2] - line[:, 0]
        if (before & (size > 0.25 * tall) & (size < 2.5 * tall) & (long < config['line_width'] * tall)).any():  # 상자의 긴 테두리는 글씨가 아니다
            continue
        mark = (x0, y0, x1, y1) if x1 - x0 >= 0.95 * tall else None  # 두 숫자가 붙어서 찍힌 번호
        for a0, b0, a1, b1 in line if mark is None else ():
            if (-1 <= a0 - x1 <= config['digit_gap'] * tall and max(abs(b0 - y0), abs(b1 - y1)) <= 0.2 * tall
                    and narrow * tall <= a1 - x0 <= widest * tall):
                mark = x0, min(y0, b0), a1, max(y1, b1)
                break
        if mark and mark[0] > 0 and mark[1] > 0 and mark[2] < width and mark[3] < height:
            marks.append(tuple(int(value) for value in mark))
    return marks


def find_numbers(image, ink, config):
    """모양으로 찾은 후보와 색으로 찾은 후보를 합쳐 반환한다. 같은 곳은 자리가 더 정확한 모양 쪽만 남긴다."""
    marks = find_marks(ink, config)
    digit = float(np.median([mark[3] - mark[1] for mark in marks])) if marks else np.mean(config['digit_height'])
    return marks + [mark for mark in find_orange(image, digit, config) if not any(
        abs(mark[2] - other[2]) < digit and abs(mark[3] - other[3]) < digit for other in marks)]


def read_marks(image, marks, read_many):
    """후보의 글자를 read_many(사진 목록)로 한 번에 읽어 두 자리 숫자인 것만 [(번호, 후보)]로 반환한다."""
    patches = [image[max(y0 - 6, 0):y1 + 6, max(x0 - 8, 0):x1 + 4] for x0, y0, x1, y1 in marks]
    texts = read_many([cv2.resize(patch, None, fx=4, fy=4, interpolation=cv2.INTER_CUBIC) for patch in patches])
    # "[05~07]" 같은 안내는 괄호가 있어 빠진다
    return [(int(match[1]), mark) for mark, text in zip(marks, texts) if (match := re.fullmatch(r'\s*(\d\d)[\s.,]*', text))]


def pick_chain(numbers, shift, step):
    """위에서 아래로 놓인 [(번호, 후보)]에서 세로로 줄이 맞고 번호가 커지는 가장 긴 것을 고른다. 같으면 왼쪽 것이다."""
    chains = []
    for number, mark in numbers:
        before = [chain for chain in chains if 1 <= number - chain[-1][0] <= step
                  and abs(mark[0] - chain[-1][1][0]) < shift and mark[1] > chain[-1][1][3]]
        chains.append(max(before, key=len, default=[]) + [(number, mark)])
    return max(chains, key=lambda chain: (len(chain), -chain[0][1][0]))


def group_columns(numbers, digit, config):
    """[(번호, 후보)]를 세로 단으로 묶어 왼쪽 단부터, 단 안에서는 위에서부터 반환한다. digit은 번호 글자의 높이(픽셀)다.

    번호가 가장 길게 이어지는 단부터 정하고, 그 단 안의 다른 숫자는 번호로 읽힌 손글씨이므로 버린다.
    """
    rest, columns = sorted(numbers, key=lambda item: item[1][1]), []
    while rest:
        column = pick_chain(rest, config['row_shift'] * digit, config['max_step'])
        columns.append(column)
        rest = [(number, mark) for number, mark in rest
                if abs(mark[0] - min(column, key=lambda item: abs(item[1][1] - mark[1]))[1][0])
                > config['column_shift'] * digit]
    return sorted(columns, key=lambda column: np.mean([mark[0] for _, mark in column]))


def find_end(ink, start, blank):
    """문제가 있는 곳의 글씨 배열에서 start 줄부터 내려가며 blank 줄만큼 빈 곳의 시작을 반환한다. 없으면 None이다."""
    empty = 0
    for row in range(start, len(ink)):
        empty = empty + 1 if ink[row].sum() <= 2 else 0
        if empty >= blank:
            return row + 1
    return None


def split_problems(numbers, ink, config):
    """[(번호, 후보)]와 글씨 배열로 문제마다 자를 곳을 정해 Problem 목록을 반환한다.

    문제는 자기 번호부터 아래 번호 바로 위까지, 옆으로는 다음 단 앞까지다. 위아래 문제는 조금 겹친다.
    단의 맨 아래 문제는 빈 줄이 나올 때까지다. 아래 번호가 이어지지 않으면 사이를 놓친 것이므로 complete가 False다.
    """
    values = [number for number, _ in numbers]
    numbers = [(number, mark) for index, (number, mark) in enumerate(numbers) if number and (
        len(values) == 1 or min(abs(number - other) for other in values[:index] + values[index + 1:]) <= config['max_jump'])]
    if not numbers:
        return []
    height, width = ink.shape
    digit = float(np.median([mark[3] - mark[1] for _, mark in numbers]))
    columns = group_columns(numbers, digit, config)
    page, problems = 0, []
    for index, column in enumerate(columns):
        if index and column[0][0] < columns[index - 1][-1][0]:
            page += 1  # 오른쪽 단의 번호가 더 작으면 다음 쪽이다
        for order, (number, mark) in enumerate(column):
            top = mark[1] - config['margin_above'] * digit
            left = max(mark[0] - 0.75 * digit, 0)
            full = config['column_width'] * digit
            right = left + full
            if index + 1 < len(columns):
                beside = min(columns[index + 1], key=lambda item: abs(item[1][1] - mark[1]))
                right = min(right, beside[1][0] - 0.75 * digit)
            visible = min(right, width) - left >= config['min_width'] * (right - left)
            if order + 1 < len(column):
                bottom = column[order + 1][1][1] - config['margin_below'] * digit
                whole = column[order + 1][0] == number + 1
            else:
                # 오른쪽 끝에는 책 밖의 책상이 들어올 수 있어 단의 왼쪽 60%쯤에서만 빈 줄을 찾는다
                area = ink[:, int(left):int(min(left + 12 * digit, right))]
                bottom = find_end(area, int(top + config['row_height'] * digit), config['row_blank'] * digit)
                whole = bottom is not None
                bottom = bottom or height
            complete = whole and visible and top >= config['blocked_top'] and bottom <= height
            box = tuple(int(round(value)) for value in (left, max(top, 0), min(right, width), min(bottom, height)))
            problems.append(Problem(number, page, box, mark, bool(complete)))
    return problems


def find_rows(ink, digit):
    """글씨 배열에서 왼쪽 끝에 글씨가 있는 줄을 위에서부터 (시작, 끝) 목록으로 반환한다."""
    filled = np.flatnonzero(ink[:, :int(5 * digit)].sum(axis=1) > 0)
    groups = np.split(filled, np.flatnonzero(np.diff(filled) > 0.3 * digit) + 1) if len(filled) else []
    return [(int(rows[0]), int(rows[-1]) + 1) for rows in groups if rows[-1] - rows[0] >= 0.4 * digit]


def extend_parts(problem, image, ink, read_many, config):
    """단의 맨 아래 문제에 (1)이 있으면 (2), (3)이 나올 때까지 아래로 늘린 Problem을 반환한다.

    소문항 사이에는 풀이 칸이 있어 빈 줄만 보면 (1)에서 끝난 것으로 잘못 안다. (1)만 보이면 (2)가 화면 밖에 있는 것이다.
    """
    left, top, right, bottom = problem.box
    digit = problem.mark[3] - problem.mark[1]
    strip, last, half = ink[:, left:right], 0, 0.8 * digit
    rows = [(start + problem.mark[3], end + problem.mark[3]) for start, end in find_rows(strip[problem.mark[3]:], digit) if end - start <= 1.6 * digit]
    patches = [image[max(int((start + end) / 2 - half), 0):int((start + end) / 2 + half), left:left + int(4 * digit)] for start, end in rows]
    texts = read_many([cv2.resize(patch, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC) for patch in patches])
    for (start, end), text in zip(rows, texts):
        number = last + 1
        # (1) 다음의 (2)는 흐리면 ②로 읽히기도 한다. 처음부터 받으면 선택지 ①을 소문항으로 잘못 본다
        if not re.match(rf'\s*\({number}\)' + (f'|\\s*{chr(0x245F + number)}' if last else ''), text):
            continue
        last += 1
        if end > bottom - config['row_blank'] * digit:
            stop = find_end(strip[:, :int(12 * digit)], end, config['row_blank'] * digit)
            problem = problem._replace(complete=problem.complete and stop is not None)
            bottom = stop or len(ink)
    return problem._replace(box=(left, top, right, bottom), complete=problem.complete and last != 1)


def find_fold(image, config, side=None):
    """책이 접힌 선의 (화면 위 x, 화면 아래 x)를 반환한다. 뚜렷하지 않으면 None이다.

    위에서 아래까지 이어지며 양옆이 모두 종이이고 밝기가 갑자기 바뀌는 선을 찾는다. 줄마다 잰 값의 가운데 값을
    쓰므로 글씨나 상자처럼 일부에만 있는 선은 빠진다.
    side('left', 'right')를 주면 그 쪽이 화면 가운데에 오게 찍은 것이므로 반대편에서는 찾지 않는다.
    화면 양 끝은 종이와 책상의 경계를 접힌 선으로 잘못 보므로 찾지 않는다. 그 바깥에는 문제가 들어갈 자리도 없다.
    """
    _, _, paper = compare_paper(image, config)
    light = cv2.GaussianBlur(cv2.cvtColor(image, cv2.COLOR_BGR2LAB)[..., 0], (0, 0), 2).astype(np.float32)
    height, width = light.shape
    rows, tops = np.arange(60, height - 20, 8), np.arange(60, width - 60, 3)
    if side:
        tops = tops[tops > 0.4 * width] if side == 'left' else tops[tops < 0.6 * width]
    best = 0, None
    for lean in range(-60, 61, 6):
        x = np.clip(tops + (lean * (rows - 60) / (height - 80)).astype(int)[:, None], 7, width - 8)
        y = rows[:, None]
        step = np.abs(np.median(light[y, x + 7] - light[y, x - 7], axis=0))
        both = paper[y, np.minimum(x + 40, width - 1)] & paper[y, np.maximum(x - 40, 0)]
        step[both.mean(axis=0) < 0.6] = 0
        at = int(step.argmax())
        if step[at] > best[0]:
            best = step[at], (int(x[0, at]), int(x[-1, at]))
    return best[1] if best[0] >= config['min_fold'] else None


def set_sides(problems, fold, side, config):
    """문제마다 왼쪽 쪽(0)인지 오른쪽 쪽(1)인지 정한 목록을 반환한다. side는 로봇이 찍는 쪽('left', 'right')이다.

    접힌 선이 보이면 선의 어느 쪽에 번호가 있는지로 정한다. 보이지 않으면 찍는 쪽으로 정하되, 번호가 다시 작아지는
    단부터는 다음 쪽이다. 왼쪽 쪽을 찍을 때는 한 쪽의 단 수(page_columns)를 넘는 단도 오른쪽 쪽으로 본다.
    """
    if fold:
        return [problem._replace(page=int(problem.mark[0] > np.interp(problem.mark[1], (60, 700), fold)))
                for problem in problems]
    last = max((problem.page for problem in problems), default=0)
    if side == 'right':
        return [problem._replace(page=max(1 - last + problem.page, 0)) for problem in problems]
    columns = []  # 단마다 첫 번호의 가로 위치
    for mark in sorted(problem.mark for problem in problems):
        if not columns or mark[0] - columns[-1] > config['column_shift'] * (mark[3] - mark[1]):
            columns.append(mark[0])
    third = columns[config['page_columns']] if len(columns) > config['page_columns'] else np.inf
    return [problem._replace(page=int(problem.page > 0 or problem.mark[0] >= third)) for problem in problems]


def cut_problems(image, read, config, side=None, read_many=None):
    """사진 한 장을 받아 [(Problem, 자른 사진)]을 반환한다. read는 자른 사진(BGR)을 받아 글자를 돌려주는 함수다.

    read_many는 번호와 (1) 후보의 사진 목록을 한 번에 읽는 함수다. 없으면 read로 하나씩 읽는다.
    side는 로봇이 찍는 쪽('left', 'right')이다. 주지 않으면 page는 화면에서 센 순서다.
    """
    ink, read_many = find_ink(image, config), read_many or (lambda patches: [read(patch) for patch in patches])
    problems = split_problems(read_marks(image, find_numbers(image, ink, config), read_many), ink, config)
    for index, problem in enumerate(problems):
        if not any(other.box[1] > problem.box[1] and other.box[0] < problem.box[2] and other.box[2] > problem.box[0]
                   for other in problems):
            problems[index] = extend_parts(problem, image, ink, read_many, config)
    if side:
        problems = set_sides(problems, find_fold(image, config, side), side, config)
    return [(problem, image[problem.box[1]:problem.box[3], problem.box[0]:problem.box[2]]) for problem in problems]
