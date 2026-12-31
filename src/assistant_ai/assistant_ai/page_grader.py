"""한 쪽을 찍은 사진들에서 문제를 잘라 모으고, 다 모으면 읽고 채점한다. ROS와 OCR 모델을 직접 부르지 않는다."""
from collections import Counter

from assistant_ai.choices import read_problem
from assistant_ai.grade import Grade, grade_page
from assistant_ai.neighbor import keep_own
from assistant_ai.notice import cut_notice
from assistant_ai.page_number import cut_foot, read_page, wipe_feet
from assistant_ai.problems import cut_problems
from assistant_ai.vote import Reading, make_shot

SIDES = {'left': 0, 'right': 1}  # 로봇이 찍은 쪽의 이름과, 사진에서 그 쪽의 순서
MISSING = '문제를 찾지 못함'


class PageGrader:
    """사진을 add로 한 장씩 받고 grade로 채점한다. 같은 책을 펼쳐 찍은 사진끼리만 넣는다."""

    def __init__(self, read, config, side=None, tell=None):
        """read는 (사진, 최대 글자 수)를 받아 읽은 글을 돌려주는 함수, config는 problems.yaml의 값이다.

        side는 로봇이 찍은 쪽(left, right)이고, 주면 그 쪽의 문제만 모은다. tell은 문장 문제를 푸는 story.Teller이고, 없으면 풀지 않는다.
        """
        self.read, self.config, self.side, self.tell = read, config, side, tell
        self.photos = 0
        self.seen = Counter()  # (쪽 순서, 번호): 번호가 보인 사진 수. 문제가 잘린 사진도 센다
        self.shots = {}  # (쪽 순서, 번호): 온전히 보인 문제의 Shot 목록
        self.feet = []  # 쪽 번호가 보인 사진의 Foot 목록

    def add(self, image, name):
        """글씨가 바로 선 사진 한 장에서 문제를 찾아 모은다. 찾은 Problem 목록을 반환한다."""
        cuts = cut_problems(image, lambda patch: self.read(patch, 12), self.config, self.side)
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
        """
        enough = min(self.config['min_seen'], self.photos)
        known = [number for (side, number), count in self.seen.items() if side == page and count >= enough]
        return range(min(known), max(known) + 1) if known else range(0)

    def read_page(self):
        """책에 인쇄된 쪽 번호('130')를 반환한다. 로봇이 찍은 쪽을 모르거나 사진에서 읽지 못했으면 빈 글이다."""
        return read_page(self.feet, self.side, self.read, self.config) if self.side else ''

    def grade(self, page):
        """그 쪽의 문제를 읽고 채점해 {번호: (Reading, Grade)}를 반환한다. 온전히 찍히지 않은 번호는 UNCERTAIN이다."""
        def read(cut, digit):
            """자른 문제를 읽는다. 선택지가 빠졌으면 투표에 쓰지 않도록 빈 글을 반환한다."""
            text, whole = read_problem(cut, digit, lambda part: self.read(part, 600), self.config)
            return text if whole else ''
        numbers = self.numbers(page)
        # 사진을 받은 순서가 달라도 결과가 같도록 이름 순서로 놓는다
        shots = {number: wipe_feet(sorted(self.shots[page, number], key=lambda shot: shot.name), self.config)
                 for number in numbers if (page, number) in self.shots}
        graded = grade_page(shots, read, self.config, lambda part: self.read(part, 200), self.tell)
        missing = Reading('', None, MISSING), Grade('UNCERTAIN', '', MISSING)
        return {number: graded.get(number, missing) for number in numbers}
