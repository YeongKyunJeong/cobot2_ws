#!/usr/bin/env python3
"""할 일과 모드를 골라 로봇 프로그램 하나를 실행한다. 모드 1은 이현석 코드, 모드 2는 정욱 씨 코드다. **실제 로봇이 움직인다.**

사용법: .venv/bin/python scripts/robot_mode.py list                       할 일과 쓸 수 있는 모드 보기
        .venv/bin/python scripts/robot_mode.py pen_fetch --mode 1         모드 1로 펜 갖다주기
        .venv/bin/python scripts/robot_mode.py eraser_return              모드를 안 적으면 가져올 때 쓴 모드로 정리
        .venv/bin/python scripts/robot_mode.py write '2x=10' 'x=5'        판서
        --hover   모드 1에서 집거나 찍지 않고 그 위까지만 가는 시험
        --ask     모드 1에서 움직이기 전마다 Enter. 안 붙이면 기다리지 않고 이어서 움직인다
        --step    모드 2에서 단계마다 Enter
        --page    scan에서 left, right, both
        --show    실행하지 않고 어떤 명령인지만 보기

두 모드는 학생 책상에 놓는 자리가 서로 다르다. 그래서 정리는 가져온 모드로 해야 물건을 찾는다.
"""
import argparse
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
LAST = ROOT/'log/robot_mode.json'  # 물건마다 마지막으로 가져온 모드
# 모드 1의 펜, 지우개, 책, 책 훑기(scan)는 장애물을 피하는 새 버전(route_run.py)이 하고 HOME에서 끝낸다(2026-12-31). wipe, write는 전 버전이다.
# 할 일: (설명, 모드 1 명령, 모드 1 시험 명령, 모드 2 명령). 모드 2가 None이면 모드 1만 있다.
TASKS = dict(
    pen_fetch=('펜 갖다주기', 'route_run.py pen --go-home', 'route_run.py pen --hover --go-home', 'mode2.py pen fetch'),
    pen_return=('펜 정리', 'route_run.py pen_return --go-home', 'route_run.py pen_return --hover --go-home', 'mode2.py pen return'),
    eraser_fetch=('지우개 갖다주기', 'route_run.py eraser --go-home', 'route_run.py eraser --hover --go-home', 'mode2.py eraser fetch'),
    eraser_return=('지우개 정리', 'route_run.py eraser_return --go-home', 'route_run.py eraser_return --hover --go-home', 'mode2.py eraser return'),
    book_fetch=('책 꺼내기', 'route_run.py book --go-home', 'route_run.py book --hover --go-home', 'mode2.py book fetch'),
    wipe=('보드 지우개로 판 지우기', 'desk_vision.py board cycle', 'desk_vision.py board hover', None),
    write=('판서', 'pen_write.bash', None, None),
    scan=('책 훑으며 찍기', 'route_run.py scan --go-home', 'route_run.py scan --hover --go-home', None))


def last_modes():
    """물건마다 마지막으로 가져온 모드를 읽는다. 없으면 빈 dict다."""
    try:
        return json.loads(LAST.read_text())
    except (OSError, ValueError):
        return {}


def pick_mode(task, asked):
    """쓸 모드와, 알려 줄 말을 정한다. 정리는 가져온 모드를 따르고, 나머지는 안 적으면 1이다. 못 쓰는 모드면 ValueError."""
    thing, _, way = task.partition('_')
    brought = last_modes().get(thing) if way == 'return' else None
    mode = asked or brought or 1
    if mode == 2 and TASKS[task][3] is None:
        raise ValueError(f'{TASKS[task][0]}는 모드 1만 있습니다')
    if brought and mode != brought:
        return mode, f'⚠ 이 물건은 모드 {brought}로 가져왔습니다. 놓는 자리가 달라 모드 {mode}는 못 찾을 수 있습니다'
    return mode, ''


def command(task, mode, *, hover=False, auto=False, step=False, page='both', words=()):
    """실행할 명령을 만든다. 맞지 않는 선택이면 ValueError. auto를 안 주면 Enter를 기다린다. 로봇 서버(웹, 음성)는 real.ask가 false면 auto를 준다."""
    _, first, trial, second = TASKS[task]
    if words and task != 'write':
        raise ValueError('적을 식은 write에만 씁니다')
    if page != 'both' and task != 'scan':
        raise ValueError('--page는 scan에만 씁니다')
    if mode == 2:
        if hover or auto:
            raise ValueError('모드 2에는 --hover와 --auto가 없습니다. 조심해서 하려면 --step을 쓰세요')
        name, *rest = second.split()
        return [sys.executable, str(ROOT/'scripts'/name), *rest, *(['--step'] if step else [])]
    if step:
        raise ValueError('--step은 모드 2에만 있습니다. 모드 1은 --ask를 쓰세요')
    if task == 'write':
        if hover or auto:
            raise ValueError('판서에는 --hover와 --auto가 없습니다. 언제나 묻지 않고 이어서 씁니다')
        if not words:
            raise ValueError("쓸 식을 적으세요. 예) robot_mode.py write '2x=10'")
        return ['bash', str(ROOT/'scripts'/first), *words]
    name, *rest = (trial if hover else first).split()
    return [sys.executable, str(ROOT/'scripts'/name), *rest, *(['--page', page] if task == 'scan' else []), '--auto' if auto else '--ask']


def remember(task, mode):
    """물건을 놓은 뒤 부른다. 갖다줬으면 그때 쓴 모드를 적고, 정리했으면 지운다."""
    thing, _, way = task.partition('_')
    modes = last_modes()
    modes.pop(thing, None)
    if way == 'fetch':
        modes[thing] = mode
    LAST.parent.mkdir(exist_ok=True)
    LAST.write_text(json.dumps(modes))


def run(line):
    """명령이 끝날 때까지 기다려 종료 코드를 반환한다. Ctrl+C는 그 프로그램이 받아 로봇을 멈추므로, 끝날 때까지 기다리기만 한다."""
    work = subprocess.Popen(line, cwd=ROOT)
    while True:
        try:
            return work.wait()
        except KeyboardInterrupt:
            pass


def main():
    parser = argparse.ArgumentParser(formatter_class=argparse.RawDescriptionHelpFormatter, description=__doc__)
    parser.add_argument('task', choices=('list', *TASKS))
    parser.add_argument('words', nargs='*', help='write로 쓸 식. 한 줄에 하나씩')
    parser.add_argument('--mode', type=int, choices=(1, 2))
    parser.add_argument('--page', choices=('left', 'right', 'both'), default='both')
    for name in ('hover', 'ask', 'auto', 'step', 'show'):
        parser.add_argument('--'+name, action='store_true')
    args = parser.parse_intermixed_args()
    if args.task == 'list':
        for name, (label, _, _, second) in TASKS.items():
            print(f'{name:14} 모드 {"1, 2" if second else "1   "}  {label}')
        return 0
    try:
        mode, warning = pick_mode(args.task, args.mode)
        if args.ask and (mode == 2 or args.task == 'write'):
            raise ValueError('--ask는 모드 1에서 물건을 옮기거나 지우거나 찍을 때만 씁니다')
        # 모드 2와 판서는 원래 방식 그대로다. --auto를 직접 적으면 전처럼 거절한다.
        auto = args.auto or not args.ask and mode == 1 and args.task != 'write'
        line = command(args.task, mode, hover=args.hover, auto=auto, step=args.step, page=args.page, words=args.words)
    except ValueError as error:
        parser.error(str(error))
    print(f'{TASKS[args.task][0]} · 모드 {mode}{" · 시험" if args.hover else ""}\n  {" ".join(line)}', flush=True)
    if warning:
        print(warning, flush=True)
    if args.show:
        return 0
    code = run(line)
    if code == 0 and '_' in args.task and not args.hover:
        remember(args.task, mode)
    return code


if __name__ == '__main__':
    raise SystemExit(main())
