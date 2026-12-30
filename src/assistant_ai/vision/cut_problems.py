#!/usr/bin/env python3
"""저장한 페이지 사진에서 문제 번호를 찾아 문제마다 가장 선명한 사진 한 장을 잘라 저장한다.

입력: problems.yaml, 사진 파일들, 저장할 폴더. 출력: <쪽 순서>_<문제 번호>.png, 찾은 곳을 그린 view_<사진 이름>.jpg.
--read를 주면 선명한 사진 여러 장을 읽어 투표한 글을 <쪽 순서>_<문제 번호>.txt로 저장한다.
믿기 어려운 글은 둘째 줄부터 "(다시 확인: 이유)"를 붙인다.
같은 책을 펼쳐 찍은 사진끼리만 함께 넣는다. 사진을 외부로 보내지 않으며 로봇을 움직이지 않는다.
"""
import argparse
import sys
from pathlib import Path

import cv2
import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from assistant_ai.choices import read_problem  # noqa: E402
from assistant_ai.ocr import Reader  # noqa: E402
from assistant_ai.problems import cut_problems  # noqa: E402
from assistant_ai.vote import make_shot, pick_shots, read_shots  # noqa: E402


def draw(image, problems):
    """찾은 문제를 그린 사본을 반환한다. 초록은 온전한 문제, 주황은 가려지거나 잘린 문제다."""
    view = image.copy()
    for problem in problems:
        color = (0, 160, 0) if problem.complete else (0, 140, 255)
        x0, y0, x1, y1 = problem.box
        cv2.rectangle(view, (x0, y0), (x1 - 1, y1 - 1), color, 2)
        cv2.putText(view, f'{problem.page}-{problem.number:02}', (x1 - 90, y0 + 28),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.9, color, 2)
    return view


def main():
    """명령행 진입점. 사진을 차례로 읽고 문제별로 가장 잘 보이는 사진을 남긴다."""
    config = yaml.safe_load((HERE / 'problems.yaml').read_text())
    parser = argparse.ArgumentParser(description='페이지 사진을 문제별로 자르기')
    parser.add_argument('folder', type=Path, help='자른 사진을 저장할 폴더')
    parser.add_argument('photos', type=Path, nargs='+', help='같은 책을 펼쳐 찍은 사진들')
    parser.add_argument('--upright', action='store_true', help='글씨가 이미 바로 선 사진이면 준다. 없으면 180도 돌린다')
    parser.add_argument('--side', choices=('left', 'right'), help='로봇이 찍는 쪽. 주면 0은 왼쪽 쪽, 1은 오른쪽 쪽이고 그 쪽의 문제만 저장한다')
    parser.add_argument('--read', action='store_true', help='자른 문제의 글과 식도 읽어 저장한다')
    args = parser.parse_args()
    args.folder.mkdir(parents=True, exist_ok=True)
    reader, shots = Reader(config['ocr_model']), {}
    wanted = {'left': 0, 'right': 1}.get(args.side)  # None이면 모든 쪽을 저장한다
    for path in args.photos:
        image = cv2.imread(str(path))
        if image is None:
            raise SystemExit(f'사진을 열 수 없습니다: {path}')
        image = image if args.upright else cv2.rotate(image, cv2.ROTATE_180)
        cuts = cut_problems(image, lambda patch: reader.read(patch, length=12)[0], config, args.side)
        cv2.imwrite(str(args.folder / f'view_{path.stem}.jpg'), draw(image, [problem for problem, _ in cuts]))
        for problem, cut in cuts:
            if problem.complete and wanted in (None, problem.page):
                shots.setdefault((problem.page, problem.number), []).append(make_shot(problem, cut, path.name))
        print(path.name, ' '.join(f'{p.page}-{p.number:02}' + ('' if p.complete else '(잘림)') for p, _ in cuts), flush=True)

    def read(cut, digit):
        """자른 문제를 읽은 글을 반환한다. 선택지가 빠졌으면 투표에 쓰지 않도록 빈 글을 반환한다."""
        text, whole = read_problem(cut, digit, lambda part: reader.read(part, length=600)[0], config)
        return text if whole else ''

    for (page, number), taken in sorted(shots.items()):
        best = pick_shots(taken, config)[0]
        cv2.imwrite(str(args.folder / f'{page}_{number:02}.png'), best.image)
        print(f'저장 {page}_{number:02}.png ← {best.name}')
        if args.read:
            text, reason = read_shots(taken, number, read, config)
            text += f'\n(다시 확인: {reason})' if reason else ''
            (args.folder / f'{page}_{number:02}.txt').write_text(text + '\n')
            print(text, flush=True)


if __name__ == '__main__':
    main()
