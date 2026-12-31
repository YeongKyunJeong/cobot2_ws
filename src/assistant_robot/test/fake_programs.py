"""실기 실행부 시험에서 로봇 프로그램의 main()만 대신하는 대체 장비. 실제 로봇, 그리퍼, 카메라에 접근하지 않는다.

scripts/를 임시 폴더에 복사한 뒤 각 프로그램 끝에 이 파일의 main을 덮어쓴다(install). 옮기는 순서, Enter 확인,
진행 보고는 복사한 실제 코드(pen_pick, book_pick, desk_vision, eraser_vision, board_write, board_cycle, assistant_grasp)가 그대로 한다.
시험 상황은 환경변수 SCENE으로 고른다. 실제로 한 일은 calls.txt, 집게 상태는 hand.json에 남는다.
"""
import fcntl
import json
import os
import shutil
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np

SCENE = os.environ.get('SCENE', '')
PROGRAMS = {
    'desk_vision': 'main = fakes.desk\ncup_pen = fakes.measure\n',
    'eraser_vision': 'main = fakes.eraser\nfind_eraser = fakes.look\nmeasure = fakes.measure\n',
    'book_vision': 'main = fakes.book\nshoot = fakes.look\nmeasure = decide = fakes.measure\n',
    'route_run': 'main = fakes.route\n',
    'board_cycle': 'main = fakes.board\n',
    'recover_home': 'main = fakes.recover\n',
    'mode2': 'main = fakes.grasp\n'}
NEEDED = ('cup_pen', 'find_eraser', 'measure', 'shoot', 'decide', 'main')


def install(repo, root):
    """repo의 scripts를 root에 복사하고 프로그램마다 main과 카메라 함수만 바꾼다."""
    shutil.copytree(repo / 'scripts', root / 'scripts',
                    ignore=shutil.ignore_patterns('__pycache__'))
    (root / 'build').mkdir()
    for name, lines in PROGRAMS.items():
        path = root / 'scripts' / f'{name}.py'
        text = path.read_text(encoding='utf-8')
        for word in NEEDED:  # 실제 프로그램에서 이름이 바뀌면 시험이 알아채게 한다
            assert f'{word} = ' not in lines or f'def {word}(' in text, (name, word)
        path.write_text(text.replace("if __name__ == '__main__':", 'if False:')
                        + '\n\nimport fake_programs as fakes  # noqa: E402\n' + lines,
                        encoding='utf-8')


def note(*words):
    """실제로 한 일을 한 줄 남긴다."""
    with open('calls.txt', 'a', encoding='utf-8') as file:
        print(*words, file=file)


def set_hand(width, grip):
    """집게 상태를 남긴다. 시험의 대체 DeviceWatch가 읽는다."""
    Path('hand.new').write_text(json.dumps([width, bool(grip)]))
    os.replace('hand.new', 'hand.json')


class Arm:
    """명령한 곳에 바로 가는 팔."""

    def __init__(self):
        """속도 설정을 받을 자리를 둔다."""
        self.cfg = {'tcp': 'fake'}

    def ready(self, *_):
        """언제나 준비돼 있다."""
    check_pose = check_joints = ready

    def move(self, *_, **__):
        """움직임 하나를 남긴다."""
        note('move')
        if SCENE == 'die' and json.loads(Path('hand.json').read_text())[1]:
            os._exit(9)
        time.sleep(0.3 if SCENE == 'slow' else 0.01)
    joint = line = move


class Hand:
    """RG2 대신 쓰는 집게. thin이면 지우개처럼 잡아도 신호가 없다."""

    def __init__(self, thin=False):
        """열린 채 시작한다."""
        self.thin, self.now = thin, (0, 0, 96.)

    def read(self):
        """(움직이는 중, 신호, 폭)을 반환한다."""
        return self.now

    def command(self, held, close_only=False):
        """바로 닫거나 연다."""
        empty = SCENE == 'empty'
        self.now = (0, 0, 0. if empty else 25.) if held and (self.thin or empty) else (
            (0, 1, 9.) if held else (0, 0, 96.))
        note('close' if held else 'open')
        set_hand(self.now[2], self.now[1])

    def verify_idle(self):
        """언제나 멈춰 있다."""

    def verify(self, held):
        """신호가 예상과 같은지 본다."""
        assert self.now[1] == int(held)


class Points(dict):
    """어떤 이름이든 같은 자세를 주는 위치 목록."""

    def __missing__(self, _):
        """(TCP, 관절)을 반환한다."""
        return np.array([400., 0, 200, 0, 180, 0]), np.zeros(6)


def measure(*_):
    """물건을 재는 일. not_found면 못 찾는다."""
    if SCENE == 'not_found':
        raise ValueError('화면에서 물건을 찾지 못함')


def look(arm, measure_now):
    """카메라로 보러 가는 일."""
    import book_pick
    book_pick.ask('보러 갑니다')
    arm.move()
    measure_now()


def run(work, thin=False, keep=False):
    """실제 프로그램의 main처럼 잠금을 잡고 work(arm, hand)를 한 뒤 예외를 종료 코드로 바꾼다. keep이면 집게를 연 채 시작하지 않는다."""
    import book_pick
    book_pick.AUTO = '--auto' in sys.argv
    note('argv', Path(sys.argv[0]).name, *sys.argv[1:])
    if SCENE == 'does_nothing':
        return
    with open('build/pen_real.lock', 'a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if not keep:
            set_hand(96., False)
        try:
            work(Arm(), Hand(thin))
        except (KeyboardInterrupt, EOFError):
            note('stopped')
            raise SystemExit(1) from None
        except (ValueError, RuntimeError, OSError) as error:
            print(f'중단: {error}')
            raise SystemExit(1) from None


def desk():
    """펜 갖다주기와 정리. 실제 desk_vision.carry_pen과 pen_pick.run을 쓴다."""
    import desk_vision
    import eraser_vision
    import pen_pick
    back = 'pen_return' in sys.argv
    cfg = {'tcp': 'fake', 'open_mm': 96.}

    def work(arm, hand):
        """찾은 뒤 옮긴다."""
        eraser_vision.find_eraser(arm, desk_vision.cup_pen)
        desk_vision.carry_pen(
            arm, hand, cfg, Points(), pen_pick.BACK_STEPS if back else pen_pick.STEPS,
            None if back else lambda: True)
    run(work)


def eraser():
    """지우개 갖다주기와 정리. 실제 pen_pick.run을 쓴다."""
    import eraser_vision
    steps = eraser_vision.BACK_STEPS if 'eraser_return' in sys.argv else eraser_vision.STEPS

    def work(arm, hand):
        """찾은 뒤 옮긴다. 잡음 신호는 보지 않는다."""
        eraser_vision.find_eraser(arm, eraser_vision.measure)
        eraser_vision.common.run(arm, hand, {'tcp': 'fake', 'open_mm': 96.}, Points(), 0, steps,
                                 check_grip=False)
    run(work, thin=True)


def book():
    """책 꺼내기. 실제 book_pick.cycle을 쓴다."""
    import book_pick
    import book_vision

    def work(arm, hand):
        """찾은 뒤 옮긴다."""
        book_vision.shoot(arm, book_vision.measure)
        cfg = {'tcp': 'fake', 'open_mm': 96.}
        book_pick.cycle(arm, hand, cfg, Points())
        book_pick.return_home(arm, hand, cfg, Points())
    run(work)


def find_in_place(*_):
    """책상 전체를 본 뒤, 지우개가 이미 목적지에 있는 것을 실제 route_run.check_spot으로 알아챈다."""
    import book_pick
    import route_run
    book_pick.report('observing')
    poses = route_run.yaml.safe_load((
        Path(__file__).resolve().parents[1] / 'config/taught_poses.yaml').read_text())
    task = sys.argv[1]
    route_run.check_spot(task, np.array(poses[route_run.JOBS[task][2]]['tcp_base_mm_deg'][:2]), poses)


def route():
    """새 버전. 물건에 맞는 원래 프로그램을 부른 뒤, 실제 eraser_route.move로 HOME에 간다."""
    import eraser_route
    if SCENE == 'in_place':
        return run(find_in_place)
    {'pen': desk, 'pen_return': desk, 'eraser': eraser, 'eraser_return': eraser, 'book': book}[sys.argv[1]]()
    if SCENE != 'does_nothing':
        arm = Arm()
        arm.cfg['tcp'] = 'fake'
        eraser_route.move(arm, (None, np.zeros(6)), [(np.zeros(6), np.zeros(6))], 'HOME으로 돌아갑니다')


def grasp():
    """모드 2. 실제 Session의 계획과 Worker를 쓰고 사진으로 재는 일만 설정한 자리로 대신한다."""
    import mode2
    from assistant_grasp import logbook, session as team
    from assistant_grasp.record import load_config
    import test_session as kit
    base = team.Session.__mro__[1]  # 진행을 알리는 Session이 물려받은 원래 것
    for name in ('survey', 'homes_now', 'placed_at', 'closes'):
        setattr(base, name, kit.Tryout.__dict__[name])

    def measure_fake(self, name, back, close=False):
        """설정한 자리에 있다고 하거나, 못 찾는다."""
        if SCENE == 'not_found':
            raise ValueError('화면에서 물건을 찾지 못함')
        return kit.Tryout.measure(self, name, back, close)
    base.measure = measure_fake
    hand = kit.FakeGripper(misses=9 if SCENE == 'empty' else 0)
    hand.arrived = False

    def grip(config, width):
        """폭을 바꾸고 남긴다."""
        if hand.gripped or not hand.arrived:  # 물건 앞에 가기 전에 폭을 맞추는 것은 잡는 것이 아니다
            hand.width, hand.gripped = width, False
            state = hand.read(config)
        else:
            state = hand.grip(config, width)
        hand.arrived = False
        note('close' if hand.gripped else 'open')
        set_hand(state['width_mm'], hand.gripped)
        return state

    def work(*_):
        """물건 하나를 옮긴다."""
        arm = kit.FakeArm()
        plain = arm.move

        def move(*args):
            """계획한 길을 확인하며 움직인다."""
            Arm().move()
            plain(*args)
            hand.arrived = True
        arm.move = move
        log = logbook.Logbook(Path('records').absolute())
        name = mode2.THINGS[sys.argv[1]]
        session = team.Session(arm, SimpleNamespace(), None, load_config(), log, 50, only=[name],
                               grip=grip, read=hand.read)
        if not mode2.carry_one(session, name, sys.argv[2] == 'return'):
            raise SystemExit(1)
    run(work)


def board():
    """판서. 실제 board_write.write와 pen_real.execute가 실측 설정으로 만든 경로를 그대로 따라간다."""
    import board_cycle
    import board_write
    from assistant_robot import pen_real as pen
    board_write.canceled = lambda: board_cycle.canceled()
    from assistant_robot.pen_path import generate, vector
    from assistant_robot.pen_route import pen_strokes
    lines = sys.argv[sys.argv.index('--') + 1:]
    config = Path(__file__).resolve().parents[1] / 'config'
    cfg, home = (pen.yaml.safe_load((config / name).read_text())
                 for name in ('pen_real.yaml', 'm0609_home.yaml'))
    pen.time = SimpleNamespace(sleep=lambda _: None, monotonic=time.monotonic)
    pen.reach = lambda *_: np.zeros(6)  # 역기구학만 뺀다. 보드와 TCP 범위 검사는 실제 것이다

    class Pen(pen.Arm):
        """명령한 자세에 바로 가는 팔. 자세 비교와 이동 명령 만들기는 실제 Arm의 것이다."""

        def __init__(self, node, cfg):
            """HOME에서 시작한다."""
            super().__init__(node, cfg)
            self.now = vector(home['home_tcp_base_mm_deg'], 6)

        def ready(self, *_):
            """언제나 준비돼 있다."""
        check_joints = ready

        def check_home(self, home):
            """관절 대신 자세로 HOME인지 본다."""
            self.check_pose(vector(home['home_tcp_base_mm_deg'], 6))

        def pose(self):
            """지금 자세를 반환한다."""
            return self.now

        def joint(self, joints, target, radius=0.):
            """관절로 간다."""
            self.motion('joint', None, pos=target)

        def motion(self, name, kind, **fields):
            """마지막 자세로 가고 남긴다. lost면 두 번째 획을 쓰다가 엉뚱한 곳에 멈춘다."""
            points = fields['pos']
            self.now = np.array(getattr(points[-1], 'data', points)
                                if name.endswith('spline_task') else points, float)
            strokes = getattr(self, 'landed', 0)
            note('ink' if self.zone in ('write', 'long_line') else 'move')
            if SCENE == 'die' and strokes:
                os._exit(9)
            if SCENE == 'lost' and strokes == 2:
                self.now = self.now + [0, 0, 5, 0, 0, 0]
            time.sleep(0.02 if SCENE == 'slow' else 0)

    class Grip(Hand):
        """실제 RG2와 같은 방법으로 불리는 집게."""

        def __init__(self, node, cfg):
            """열린 채 시작한다."""
            super().__init__()

        def verify(self, held, initial=False):
            """신호가 다르면 실제 RG2처럼 멈춘다."""
            if self.now[1] != int(held):
                raise ValueError(f'RG2 grip signal {self.now[1]}')
    pen.Arm, pen.RG2 = Pen, Grip

    def work(*_):
        """검사를 마친 뒤의 실제 순서를 돌린다."""
        total, last = len(pen_strokes(lines, cfg)), len(pen_strokes(lines[-1:], cfg))
        arm, hand = board_write.make_tools(None, cfg, total - last)
        board_write.write(arm, hand, cfg, home, generate(cfg, home, lines), np.zeros(6))
        note('landed', arm.landed, 'of', total)
    run(work)


def recover():
    """복구. 실제 recover_home.recover가 여는 순서와 길을 정한다. 집게는 멈췄을 때 그대로다."""
    import recover_home
    config = Path(__file__).resolve().parents[1] / 'config'
    home, poses = (recover_home.yaml.safe_load((config / name).read_text())
                   for name in ('m0609_home.yaml', 'taught_poses.yaml'))
    pose = poses['pen_carry']

    class Body(Arm):
        """펜을 옮기던 자리에 선 팔."""

        def call(self, *_):
            """지금 관절을 반환한다."""
            return SimpleNamespace(pos=pose['joints_deg'])

        def pose(self):
            """지금 TCP를 반환한다."""
            return np.array(pose['tcp_base_mm_deg'], float)

        def check_home(self, _):
            """HOME인지 본 것을 남긴다."""
            note('home')

    class Grip(Hand):
        """잡은 채 멈춘 집게. stuck이면 열리지 않는다."""

        def command(self, held, close_only=False):
            """연다."""
            if SCENE == 'stuck':
                raise RuntimeError('RG2 grip/release not confirmed')
            super().command(held)
    run(lambda arm, hand: recover_home.recover(Body(), Grip(), home), keep=True)
