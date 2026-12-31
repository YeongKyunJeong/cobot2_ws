"""한 쪽을 찍은 사진들에서 문제를 잘라 모으고, 다 모으면 읽고 채점한다. ROS와 OCR 모델을 직접 부르지 않는다."""
import hashlib
from collections import Counter
from statistics import median

from assistant_ai.choices import read_problem
from assistant_ai.grade import Grade, grade_page, read_page as read_numbers
from assistant_ai.neighbor import keep_own
from assistant_ai.notice import cut_notice
from assistant_ai.page_number import cut_foot, read_page, wipe_feet
from assistant_ai.problems import cut_problems
from assistant_ai.vote import Reading, make_shot

SIDES = {'left': 0, 'right': 1}  # 로봇이 찍은 쪽의 이름과, 사진에서 그 쪽의 순서
MISSING = '문제를 찾지 못함'
PASSED = 3  # 이만큼의 사진에서 이어서 안 보이면 로봇이 지나간 문제로 본다
AHEAD = 4  # 찍는 동안 한 번에 미리 읽을 문제 수


class PageGrader:
    """사진을 add로 한 장씩 받고 grade로 채점한다. 같은 책을 펼쳐 찍은 사진끼리만 넣는다."""

    def __init__(self, read, config, side=None, tell=None, read_marks=None, each=map):
        """read는 (사진, 최대 글자 수)를 받아 읽은 글을 돌려주는 함수, config는 problems.yaml의 값이다. 사진 목록을 주면 글 목록을 돌려준다.

        side는 로봇이 찍은 쪽(left, right)이고, 주면 그 쪽의 문제만 모은다. tell은 문장 문제를 푸는 story.Teller이고, 없으면 풀지 않는다.
        read_marks는 번호 후보의 사진 목록을 한 번에 읽는 함수, each는 여러 문제를 동시에 읽는 Together.each다. 없으면 하나씩 읽는다.
        """
        self.read, self.config, self.side, self.tell = read, config, side, tell
        self.read_marks, self.each = read_marks, each
        self.photos = 0
        self.seen = Counter()  # (쪽 순서, 번호): 번호가 보인 사진 수. 문제가 잘린 사진도 센다
        self.shots = {}  # (쪽 순서, 번호): 온전히 보인 문제의 Shot 목록
        self.last = {}  # (쪽 순서, 번호): 마지막으로 보인 사진의 순서
        self.said = {}  # 이미 읽은 사진: 글. 찍는 동안 미리 읽은 글을 채점할 때 다시 쓴다
        self.ahead = {}  # (쪽 순서, 번호): 미리 읽었을 때의 사진 수. 그 뒤에 또 찍혔으면 다시 읽는다
        self.feet = []  # 쪽 번호가 보인 사진의 Foot 목록

    def add(self, image, name):
        """글씨가 바로 선 사진 한 장에서 문제를 찾아 모은다. 찾은 Problem 목록을 반환한다."""
        cuts = cut_problems(image, lambda patch: self.read(patch, 12), self.config, self.side, self.read_marks)
        self.photos += 1
        foot = None
        if self.side:
            marks = [problem.mark for problem, _ in cuts if problem.page == SIDES[self.side]]
            foot = cut_foot(image, self.side, name, self.config, marks)
            self.feet += [foot] if foot else []
        for (problem, cut), (photo, box) in zip(cuts, keep_own(image, [problem for problem, _ in cuts], self.config)):
            key = problem.page, problem.number
            if SIDES.get(self.side, problem.page) != problem.page:
                continue
            self.seen[key] += 1
            self.last[key] = self.photos
            if problem.complete:
                left, top, right, _ = problem.box
                below = [other.mark[1] for other, _ in cuts if other.box[1] > top and other.box[0] < right and other.box[2] > left]
                notice = cut_notice(image, problem, self.config)
                if photo is not image:  # 위아래 문제에 쓴 글씨가 섞여 있었다
                    problem, cut = problem._replace(box=box), photo[box[1]:box[3], box[0]:box[2]]
                self.shots.setdefault(key, []).append(
                    make_shot(problem, cut, name, notice, photo, min(below, default=len(image)), foot.line if foot else None))
        return [problem for problem, _ in cuts]

    def numbers(self, page):
        """그 쪽에 있는 문제 번호를 차례로 반환한다. 중간에 못 찾은 번호도 넣는다.

        손글씨를 번호로 잘못 읽는 일은 한두 장에서만 생기므로 여러 장에서 보인 번호까지만 믿는다.
        학생이 줄 맨 앞에 쓴 수("5x = 15"의 5x가 52)는 여러 장에서 똑같이 읽히기도 한다. 그래서 다른 번호와 max_step보다
        떨어진 번호들은, 가장 많이 보인 번호들의 절반(가운데 값 기준)만큼은 보여야 믿는다.
        """
        enough = min(self.config['min_seen'], self.photos)
        seen = sorted((number, count) for (side, number), count in self.seen.items() if side == page and count >= enough)
        groups = []  # 번호가 이어지는 것끼리 묶은 [(번호, 사진 수)]
        for number, count in seen:
            if not groups or number - groups[-1][-1][0] > self.config['max_step']:
                groups.append([])
            groups[-1].append((number, count))
        usual = median(count for _, count in max(groups, key=lambda group: sum(count for _, count in group))) if groups else 0
        known = [number for group in groups if max(count for _, count in group) >= usual / 2 for number, _ in group]
        return range(min(known), max(known) + 1) if known else range(0)

    def read_page(self):
        """책에 인쇄된 쪽 번호('130')를 반환한다. 로봇이 찍은 쪽을 모르거나 사진에서 읽지 못했으면 빈 글이다."""
        return read_page(self.feet, self.side, self.read, self.config) if self.side else ''

    def read_once(self, image, length):
        """사진을 읽는다. 사진 목록을 주면 한 번에 읽어 글 목록을 반환한다. 똑같은 사진을 이미 읽었으면 그 글을 그대로 쓴다."""
        images = image if isinstance(image, list) else [image]
        keys = [(one.shape, length, hashlib.md5(one.tobytes()).digest()) for one in images]
        new = {key: one for key, one in zip(keys, images) if key not in self.said}
        if new:
            self.said.update(zip(new, self.read([*new.values()], length) if images is image else [self.read(image, length)]))
        texts = [self.said[key] for key in keys]
        return texts if images is image else texts[0]

    def read_cut(self, cut, digit):
        """자른 문제를 읽는다. 선택지가 빠졌으면 투표에 쓰지 않도록 빈 글을 반환한다."""
        text, whole = read_problem(cut, digit, lambda part: self.read_once(part, 600), self.config)
        return text if whole else ''

    def take_shots(self, page, numbers):
        """{번호: [Shot]}을 반환한다. 사진을 받은 순서가 달라도 결과가 같도록 이름 순서로 놓는다."""
        return {number: wipe_feet(sorted(self.shots[page, number], key=lambda shot: shot.name), self.config)
                for number in numbers if (page, number) in self.shots}

    def read_ahead(self):
        """찍는 동안 새 사진을 기다릴 때 호출한다. 로봇이 지나간 문제를 몇 개 미리 읽고, 읽은 것이 있는지 반환한다.

        읽은 글만 기억하고 채점은 grade가 처음부터 하므로 결과는 달라지지 않는다.
        """
        page = SIDES[self.side]
        taken = {number: len(self.shots.get((page, number), [])) for number in self.numbers(page)}
        ready = [number for number, count in taken.items() if count >= self.config['read_photos'] and count != self.ahead.get((page, number))
                 and self.photos - self.last[page, number] >= PASSED]
        ready = sorted(ready, key=lambda number: (page, number) in self.ahead)[:AHEAD]  # 한 번도 안 읽은 것부터
        read_numbers(self.take_shots(page, ready), self.read_cut, self.config, lambda part, length=200: self.read_once(part, length), self.each)
        self.ahead |= {(page, number): taken[number] for number in ready}
        return bool(ready)

    def grade(self, page):
        """그 쪽의 문제를 읽고 채점해 {번호: (Reading, Grade)}를 반환한다. 온전히 찍히지 않은 번호는 UNCERTAIN이다."""
        numbers = self.numbers(page)
        graded = grade_page(self.take_shots(page, numbers), self.read_cut, self.config, lambda part, length=200: self.read_once(part, length), self.tell, self.each)
        missing = Reading('', None, MISSING), Grade('UNCERTAIN', '', MISSING)
        return {number: graded.get(number, missing) for number in numbers}
