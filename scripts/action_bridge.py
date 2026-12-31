#!/usr/bin/env python3
"""로봇 서버(robot_server)가 로봇 프로그램 하나를 실행하며 진행 상황을 받고 취소를 전하는 중간 다리.

사람이 직접 실행하지 않는다. assistant_robot의 real_runner.py가 다음처럼 켠다.
    python scripts/action_bridge.py 보낼fd 받을fd 작업ID 단계ID 프로그램.py 인자...
보내는 것: 한 줄에 JSON 하나. {task_id, step_id, kind, ...}. kind는 아래와 같다.
    stage(name)  waiting(text, Enter를 기다리는 중. 빈 글이면 끝남)  closing  held(checked)
    released(placed, width)  missing  in_place(이미 목적지에 있음)  end(code, why, stop, locked)
받는 것: cancel 한 줄. 받는 통로가 닫히면 서버가 끝난 것이므로 바로 멈춘다.
화면의 글을 읽어 단계를 추측하지 않는다. 로봇 프로그램의 함수가 실제로 그 일을 할 때만 보낸다.
로봇 서버가 --auto를 붙이면 Enter를 기다리지 않는다(robot_server.yaml의 real.ask). 안 붙이면 원래 프로그램 그대로 이 터미널에서 받는다.
"""
import argparse
import importlib
import json
import os
from pathlib import Path
import signal
import sys
import termios
import threading

STAGES = dict(observing='OBSERVING', grasping='GRASPING', held='MOVING', placing='PLACING', leaving='RETREATING',
              wiping='WIPING', writing='WRITING', answering='WRITING_ANSWER', opening='RECOVER_OPEN', homing='RECOVER_HOME')


class Bridge:
    """로봇 프로그램의 진행 상황을 서버에 보내고, 서버의 취소를 프로그램의 Ctrl+C로 바꾸는 객체."""

    def __init__(self, out, task_id, step_id):
        """out은 보낼 통로의 번호다."""
        self.out, self.ids = out, dict(task_id=task_id, step_id=step_id)
        self.lock = threading.RLock()
        self.hand = 'empty'     # empty 빈손, busy 닫기 시작부터 놓을 때까지, placed 놓은 뒤
        self.held = False       # 이번에 닫은 뒤 잡았다고 알렸는지
        self.stage = ''         # 마지막으로 알린 단계
        self.stop = ''          # 멈춘 이유. cancel 취소, operator 작업자, eof 입력 끝, server 서버 종료
        self.asked = self.finished = False  # asked는 물건을 든 동안 취소를 받았는지

    def send(self, kind, **values):
        """한 줄을 보낸다. 서버가 이미 끝났으면 버린다."""
        line = json.dumps({**self.ids, 'kind': kind, **values}, ensure_ascii=False)+'\n'
        with self.lock:
            try:
                os.write(self.out, line.encode())
            except OSError:
                pass

    def report(self, kind, **values):
        """로봇 프로그램이 단계를 시작하거나 확인할 때 부른다. 멈추기로 한 뒤에는 그리퍼를 닫지 않는다."""
        with self.lock:
            if kind == 'closing':
                if self.stop:
                    raise KeyboardInterrupt
                self.hand, self.held = 'busy', False
            elif kind == 'held':
                self.held = True
            elif kind == 'released':
                placed = not values.pop('origin', False) and self.held
                self.hand = 'placed' if placed else 'empty'
                self.held, values = False, dict(values, placed=placed)
        if kind in ('closing', 'held', 'released', 'missing', 'in_place'):
            self.send(kind, **values)
        stage = STAGES.get(kind) or ('VERIFYING' if kind == 'released' and values['placed'] else self.stage)
        if stage != self.stage:
            self.stage = stage
            self.send('stage', name=stage)
        if self.asked and self.hand == 'empty':  # 놓지 못하고 다시 빈손이 됐다. 미뤄 둔 취소를 이제 한다.
            self.interrupt('cancel')

    def listen(self, orders):
        """따로 도는 스레드. 서버의 취소를 기다린다. 통로가 닫히면 물건을 들고 있어도 그 자리에 멈춘다."""
        with os.fdopen(orders) as lines:
            for line in lines:
                if line.strip() == 'cancel':
                    self.cancel()
        self.interrupt('server')

    def cancel(self):
        """빈손이면 바로 멈춘다. 물건을 들었으면 멈추지 않고 정해진 자리에 놓고 끝내게 둔다."""
        with self.lock:
            if self.hand == 'empty':
                self.interrupt('cancel')
            else:
                self.asked = True
                print('\n취소 요청을 받았습니다. 물건을 든 뒤라 정해진 자리에 놓고 HOME까지 간 다음 끝냅니다. 안내대로 이어 가세요', flush=True)

    def interrupt(self, why):
        """작업자가 Ctrl+C를 누른 것과 같은 방법으로 한 번만 멈춘다. 두 번 보내면 정지 요청이 끊길 수 있다."""
        with self.lock:
            if self.stop or self.finished:
                return
            self.stop = why
            signal.pthread_kill(threading.main_thread().ident, signal.SIGINT)

    def on_signal(self, *_):
        """Ctrl+C나 종료 신호를 받으면 부른다. 로봇 프로그램이 스스로 정지를 요청하게 한다."""
        if not self.finished:
            self.stop = self.stop or 'operator'
            raise KeyboardInterrupt

    def asking(self, ask):
        """Enter를 기다리는 함수를 감싼다. 앞서 눌러 둔 Enter는 버리고, 기다리는 동안 무엇을 묻는지 알린다."""
        def wrapped(text, *args, **more):
            """원래 함수로 묻는다. 입력이 끝나면(EOF) 이유를 기억한다. 자동이면 기다리지 않으므로 알릴 것이 없다."""
            if getattr(sys.modules.get('book_pick'), 'AUTO', False):
                return ask(text, *args, **more)
            termios.tcflush(sys.stdin, termios.TCIFLUSH)
            self.send('waiting', text=str(text).strip())
            try:
                return ask(text, *args, **more)
            except EOFError:
                self.stop = self.stop or 'eof'
                raise
            finally:
                self.send('waiting', text='')
        return wrapped

    def end(self, code, error):
        """프로그램이 끝났을 때 종료 코드와 이유를 보낸다."""
        with self.lock:
            self.finished = True
        chain, left = [], [error]
        while left:
            if (one := left.pop(0)) is not None and one not in chain:
                chain.append(one)
                left += [one.__cause__, one.__context__]
        why = next((str(e) for e in chain if str(e) and not (isinstance(e, SystemExit) and isinstance(e.code, int))), '')
        self.send('end', code=code, why=why, stop=self.stop, locked=any(isinstance(e, BlockingIOError) for e in chain))


def before(module, name, call):
    """module의 함수 name이 불릴 때마다 call을 먼저 부르게 한다."""
    original = getattr(module, name)

    def wrapped(*args, **more):
        """알린 뒤 원래 일을 한다."""
        call()
        return original(*args, **more)
    setattr(module, name, wrapped)


def on_missing(owner, name, call):
    """물건을 재는 함수 name이 못 찾거나 못 재면(ValueError) call을 부른 뒤 그대로 알리게 한다."""
    original = getattr(owner, name)

    def wrapped(*args, **more):
        """원래 일을 하고 실패만 따로 알린다."""
        try:
            return original(*args, **more)
        except ValueError:
            call()
            raise
    setattr(owner, name, wrapped)


def connect_vision(bridge, module):
    """모드 1 프로그램(route_run과 그것이 부르는 book_vision, desk_vision, eraser_vision)에 다리를 놓는다."""
    import book_pick
    import eraser_vision

    def observing():
        """카메라로 보러 가기 시작했다."""
        bridge.report('observing')

    def missing():
        """물건을 찾지 못했다."""
        bridge.report('missing')
    book_pick.report, book_pick.ask = bridge.report, bridge.asking(book_pick.ask)
    before(eraser_vision, 'find_eraser', observing)
    on_missing(eraser_vision, 'measure', missing)
    names = [module.__name__]
    if names == ['route_run']:  # 물건에 따라 원래 프로그램을 안에서 부르므로 모두 미리 이어 둔다
        import eraser_route
        eraser_route.ask = book_pick.ask
        names = ['desk_vision', 'book_vision']
    if 'desk_vision' in names:
        on_missing(importlib.import_module('desk_vision'), 'cup_pen', missing)
    if 'book_vision' in names:
        book = importlib.import_module('book_vision')
        before(book, 'shoot', observing)
        on_missing(book, 'measure', missing)
        on_missing(book, 'decide', missing)


def connect_board(bridge, module):
    """판서 프로그램(board_cycle, board_write)에 다리를 놓는다. 쓰는 중에 취소하면 남은 획을 버리고 마카를 돌려놓게 한다."""
    common = module.common
    common.report, common.ask = bridge.report, bridge.asking(common.ask)
    module.canceled = lambda: bridge.asked


def connect_recover(bridge, module):
    """복구 프로그램(recover_home)에 다리를 놓는다. 현장은 관리자가 복구를 요청하기 전에 확인했으므로 Enter를 기다리지 않는다."""
    module.common.report = bridge.report
    module.common.ask = lambda text: print(f'{text}\n관리자 화면에서 확인하고 요청했습니다. 바로 움직입니다', flush=True)


def connect_grasp(bridge, _):
    """모드 2 프로그램(mode2)이 쓰는 assistant_grasp의 부품을 진행 상황을 알리는 것으로 바꾼다. 파일은 고치지 않는다."""
    from assistant_grasp import guide, logbook
    guide.ask = bridge.asking(guide.ask)  # real과 session이 불러오기 전에 바꿔야 한다.
    from assistant_grasp import real, session

    class Worker(real.Worker):
        """단계를 실행하며 닫기, 잡음, 놓기, 빠지기를 알린다."""

        closing = origin = False

        def run(self, steps):
            """단계를 차례로 한다. 단계 기록에 끼어들어 놓으러 내려가기와 빠지기를 알린다."""
            opens = {number for number, step in enumerate(steps, 1) if step.path is None and not step.grip}
            log = self.log

            def follow(kind, **values):
                """단계를 시작할 때 부른다."""
                if kind == 'step' and self.holding is not None and values['number']+1 in opens:
                    bridge.report('placing')
                elif kind == 'step' and bridge.hand == 'placed' and values['path'] is not None:
                    bridge.report('leaving')
                log(kind, **values)
            bridge.report('grasping')
            self.log = follow
            try:
                return super().run(steps)
            finally:
                self.log = log

        def close(self, width):
            """물건을 쥔다. 쥔 것을 확인했을 때만 잡았다고 알린다."""
            bridge.report('closing')
            self.closing = True
            done = super().close(width)
            if done:
                bridge.report('held', checked=True)
            return done

        def width(self, width, force):
            """그리퍼를 움직인다. 쥔 뒤에 벌린 것이면 잡음 신호와 폭을 함께 알린다."""
            closing, self.closing = self.closing, False
            state = super().width(width, force)
            if bridge.hand == 'busy' and not closing:
                opened = not state['gripped'] and abs(state['width_mm']-width) <= 1  # pen_real.RG2와 같은 여유
                bridge.report('released', width=state['width_mm'] if opened else None, origin=self.origin)
            return state

        def back(self):
            """온 길로 되돌아간다. 이때 놓는 것은 집었던 자리에 돌려놓는 것이다."""
            self.origin = True
            return super().back()

    class Session(session.Session):
        """책상을 훑기 시작한 때와 물건을 재지 못한 것을 알린다."""

        def survey(self, title):
            """책상을 훑어 찍는다."""
            bridge.report('observing')
            return super().survey(title)

        def measure(self, *args, **more):
            """물건을 잰다."""
            try:
                return super().measure(*args, **more)
            except ValueError:
                bridge.report('missing')
                raise

    class Logbook(logbook.Logbook):
        """실패한 이유를 기록하면서 서버에도 보낸다."""

        def event(self, kind, **values):
            """일어난 일을 적는다."""
            if kind in ('failed', 'stopped'):
                bridge.send('why', text=values['why'])
            elif kind == 'check' and not values['good']:
                bridge.send('why', text=f'{values["name"]}: {values["result"]}')
            elif kind == 'skipped':
                bridge.stop = bridge.stop or 'operator'
            super().event(kind, **values)
    session.Worker, session.Session, logbook.Logbook = Worker, Session, Logbook


def refuse(self, message):
    """argparse가 실행을 거절할 때 부른다. 이유를 화면뿐 아니라 서버에도 알리게 예외에 담는다."""
    print(message, file=sys.stderr, flush=True)
    raise SystemExit(2) from RuntimeError(message)


def main():
    """다리를 놓고 로봇 프로그램의 main()을 그대로 실행한다."""
    out, orders, task_id, step_id, program, *rest = sys.argv[1:]
    bridge = Bridge(int(out), task_id, step_id)
    for number in (signal.SIGINT, signal.SIGHUP, signal.SIGTERM):  # 터미널 창을 닫아도 로봇에 정지를 요청하고 끝낸다.
        signal.signal(number, bridge.on_signal)
    signal.signal(signal.SIGTTIN, signal.SIG_IGN)  # 서버가 갑자기 끝나도 입력을 기다리며 얼어붙지 않는다.
    threading.Thread(target=bridge.listen, args=(int(orders),), daemon=True).start()
    argparse.ArgumentParser.error = refuse
    code, problem = 1, None
    try:
        sys.argv = [program, *rest]
        module = importlib.import_module(Path(program).stem)
        connect = {'mode2': connect_grasp, 'board_write': connect_board, 'board_cycle': connect_board, 'recover_home': connect_recover}
        connect.get(module.__name__, connect_vision)(bridge, module)
        module.main()
        code = 0
    except SystemExit as error:
        code = error.code if isinstance(error.code, int) else 0 if error.code is None else 1
        problem = error
    except (Exception, KeyboardInterrupt) as error:
        problem = error
        print(f'중단: {error!r}', flush=True)
    bridge.end(code, problem)
    return code


if __name__ == '__main__':
    raise SystemExit(main())
