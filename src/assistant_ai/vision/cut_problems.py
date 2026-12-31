#!/usr/bin/env python3
"""저장한 페이지 사진에서 문제 번호를 찾아 문제마다 가장 선명한 사진 한 장을 잘라 저장한다.

입력: problems.yaml, 사진 파일들, 저장할 폴더. 출력: <쪽 순서>_<문제 번호>.png, 찾은 곳을 그린 view_<사진 이름>.jpg.
--read를 주면 선명한 사진 여러 장을 읽어 투표한 문제, 학생 답, 채점 결과를 <쪽 순서>_<문제 번호>.txt로 저장한다.
--story도 주면 문장으로 된 문제를 GPT-4o로 푼다. 인쇄된 글만 OpenAI로 보내며 환경 변수 OPENAI_API_KEY가 있어야 한다.
같은 책을 펼쳐 찍은 사진끼리만 함께 넣는다. 사진을 외부로 보내지 않으며 로봇을 움직이지 않는다.
"""
import argparse
import sys
from pathlib import Path

import cv2
import yaml

HERE = Path(__file__).resolve().parent
STATES = {'CORRECT': '맞음', 'INCORRECT': '틀림', 'BLANK': '안 풂', 'UNCERTAIN': '다시 확인'}
sys.path.insert(0, str(HERE.parent))
from assistant_ai.ocr import Reader  # noqa: E402
from assistant_ai.page_grader import SIDES, PageGrader  # noqa: E402
from assistant_ai.story import Teller  # noqa: E402
from assistant_ai.vote import pick_shots  # noqa: E402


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
    parser.add_argument('--side', choices=tuple(SIDES), help='로봇이 찍는 쪽. 주면 0은 왼쪽 쪽, 1은 오른쪽 쪽이고 그 쪽의 문제만 저장한다')
    parser.add_argument('--read', action='store_true', help='자른 문제를 읽고 채점한 결과도 저장한다')
    parser.add_argument('--story', action='store_true', help='문장으로 된 문제의 인쇄된 글을 OpenAI로 보내 푼다')
    args = parser.parse_args()
    args.folder.mkdir(parents=True, exist_ok=True)
    reader = Reader(config['ocr_model'])
    teller = Teller('gpt-4o', 10) if args.story else None
    grader = PageGrader(lambda image, length: reader.read(image, length=length)[0], config, args.side, teller)
    for path in args.photos:
        image = cv2.imread(str(path))
        if image is None:
            raise SystemExit(f'사진을 열 수 없습니다: {path}')
        image = image if args.upright else cv2.rotate(image, cv2.ROTATE_180)
        problems = grader.add(image, path.name)
        cv2.imwrite(str(args.folder / f'view_{path.stem}.jpg'), draw(image, problems))
        print(path.name, ' '.join(f'{p.page}-{p.number:02}' + ('' if p.complete else '(잘림)') for p in problems), flush=True)

    for (page, number), taken in sorted(grader.shots.items()):
        best = pick_shots(taken, config)[0]
        cv2.imwrite(str(args.folder / f'{page}_{number:02}.png'), best.image)
        print(f'저장 {page}_{number:02}.png ← {best.name}')
    for page in sorted({page for page, _ in grader.shots}) if args.read else []:
        for number, (reading, grade) in grader.grade(page).items():
            text = '\n'.join([
                reading.text, '답: ' + ('읽지 못함' if reading.answer is None else reading.answer or '안 풂'),
                f'채점: {STATES[grade.state]}' + (f' (정답 {grade.answer})' if grade.answer else '') + (f' - {grade.reason}' if grade.reason else ''),
                f'힌트: {grade.hint.text or "없음"}'])
            (args.folder / f'{page}_{number:02}.txt').write_text(text + '\n')
            print(f'{page}-{number:02} {text}', flush=True)
    if teller and teller.error:
        print(f'문장으로 된 문제를 풀다가 난 오류: {teller.error}')


if __name__ == '__main__':
    main()
