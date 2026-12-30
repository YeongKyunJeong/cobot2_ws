"""실기 촬영을 처음부터 끝까지 안내한다. 켜기, HOME 이동, 촬영, 자동 순회, 카메라 위치 계산을 한 화면에서 한다.

**실제 로봇이 움직일 수 있다.** 움직이기 전에는 항상 먼저 묻고, 빈 Enter를 눌렀을 때만 움직인다.
화면에 나온 말은 records/logs/<날짜>/guide.log에도 남는다. 사용법은 run.sh에 있다.
"""
import argparse
import json
import select
import sys
import termios
import time
from pathlib import Path

import cv2

from .erase import erase, make_wave
from .finger_test import measure
from .hand_eye import save_calibration
from .programs import Program, link_problem
from .record import ROOT, Recorder, load_config
from .segment import MODEL, Segmenter, draw, tell
from .tour import Arm, go_home, make_plan, show, tour

STOPPED = ('서보 꺼짐', '안전 정지', '비상정지', '안전 정지 2', '서보 꺼짐 2')
KEYS = '''  Enter  지금 자세에서 한 장 찍기        글자  적은 글자를 메모로 남기고 찍기
  n  다음 장면      p  이전 장면          l  장면 목록과 찍은 수    숫자  그 번호의 장면으로
  d  직접교시 켜기/끄기                   v  카메라 창 다시 열기
  h  HOME으로 이동  t  자동으로 돌며 찍기  e  허공 지우기 시험    (로봇이 움직임)
  g  그리퍼 손끝 재기                                       (그리퍼만 움직임)
  c  카메라 위치 계산  r  로봇 다시 연결    q  끝내기'''


class Screen:
    """화면에 나가는 말을 기록 파일에도 똑같이 적는다."""

    def __init__(self, path):
        """기록 파일을 연다."""
        path.parent.mkdir(parents=True, exist_ok=True)
        self.screen, self.file = sys.stdout, path.open('a', encoding='utf-8')

    def write(self, text):
        """화면과 파일에 함께 쓴다."""
        self.screen.write(text)
        self.file.write(text)
        return len(text)

    def flush(self):
        """바로 보이게 한다."""
        self.screen.flush()
        self.file.flush()


def say(text):
    """시각을 붙여 안내한다."""
    print(f'[{time.strftime("%H:%M:%S")}] {text}', flush=True)


def ask(text, watch=None):
    """묻고 답을 받는다. 묻기 전에 미리 눌린 키는 버려, 앞에서 누른 Enter로 로봇이 움직이지 않게 한다.

    watch를 주면 답을 기다리는 동안 2초마다 부른다.
    """
    if sys.stdin.isatty():
        termios.tcflush(sys.stdin, termios.TCIFLUSH)
    print(text, end='', flush=True)
    while watch and sys.stdin.isatty() and not select.select([sys.stdin], [], [], 2)[0]:
        watch()
    line = sys.stdin.readline()
    if not line:
        raise EOFError
    return line.strip()


class Guide:
    """장면을 차례로 안내하고, 누른 키에 맞는 일을 한다."""

    def __init__(self, node, config, logs, root=ROOT):
        """켤 프로그램과 촬영 순서를 준비한다."""
        self.node, self.config, self.root = node, config, Path(root)
        self.scenes, self.number, self.count = list(config['scenes']), 0, {}
        self.stamp = time.strftime('%m%d_%H%M%S')
        self.recorder, self.arm = Recorder(node, self.scenes[0], config), Arm(node, config)
        self.view = Program('카메라 창', [sys.executable, '-m', 'assistant_grasp.viewer'], logs / 'viewer.log')
        self.trouble, self.finder = '', Segmenter() if MODEL.exists() else None
        self.programs = {'joints': Program('로봇 드라이버', [str(ROOT / 'scripts/driver.sh')], logs / 'driver.log'),
                         'color': Program('카메라', [str(ROOT / 'scripts/camera.sh')], logs / 'camera.log')}

    def connect(self, limit=60):
        """로봇과 카메라를 켜고 값이 들어올 때까지 기다린다. 이미 켜져 있으면 그대로 쓴다. 되면 True다."""
        import rclpy
        say('1단계: 연결. 랜선(로봇)과 D435i(USB 3)를 꽂고, 로봇 전원과 서보가 켜져 있어야 합니다')
        end = time.time() + 2
        while time.time() < end:                      # 이미 켜진 프로그램을 찾을 시간
            rclpy.spin_once(self.node, timeout_sec=0.1)
        for topic, program in self.programs.items():
            if self.node.count_publishers(self.config['topics'][topic]):
                say(f'{program.name}: 이미 켜져 있어 그대로 씁니다')
            else:
                say(f'{program.name}: 켜는 중 (자세한 출력은 {program.log})')
                program.start()
        return self.wait_ready(limit)

    def wait_ready(self, limit=60):
        """켠 프로그램에서 값이 모두 들어올 때까지 상황을 알리며 기다린다. 되면 True다."""
        import rclpy
        begin = told = time.time()
        again = 0
        while True:
            driver = self.programs['joints']
            # 드라이버는 켤 때마다 포트를 무작위로 골라, 가끔 쓸 수 없는 번호(1024 아래)가 나오면 혼자 죽는다. 다시 켜면 된다.
            if again < 3 and driver.said('[ros2_control_node-1]: process has died'):
                again += 1
                say(f'{driver.name}가 켜지다 꺼져서 다시 켭니다 ({again}/3)')
                driver.log.with_name(f'driver_failed_{again}.log').write_text(driver.log.read_text(errors='replace'), encoding='utf-8')
                driver.stop()
                driver.start()
                begin = told = time.time()
            missing = self.recorder.missing() + ([] if self.answers() else ['로봇 제어 서비스'])
            if not missing:
                say('로봇과 카메라가 모두 연결됐습니다')
                return True
            broken = [program for program in self.programs.values() if program.dead()]
            for program in broken:
                say(f'{program.name}가 꺼졌습니다. 마지막 출력:')
                print('\n'.join('    ' + line for line in program.last_lines()))
            if broken or time.time() - begin > limit:
                say(f'아직 안 들어오는 값: {", ".join(missing)}. TROUBLESHOOTING.md의 표를 확인하세요')
                return False
            if time.time() - told > 3:
                told = time.time()
                say(f'기다리는 중 ({told - begin:.0f}초): {", ".join(missing)}')
            rclpy.spin_once(self.node, timeout_sec=0.1)

    def answers(self):
        """드라이버가 로봇 상태를 실제로 답하면 True다. 방금 끈 드라이버의 이름만 남은 경우를 거른다."""
        try:
            return self.arm.alive() and bool(self.arm.state())
        except RuntimeError:
            return False

    def find_trouble(self):
        """로봇이나 카메라 연결에 문제가 있으면 이유를 반환한다."""
        driver, camera = self.programs.values()
        if driver.said('Disconnected..'):              # 랜선이 잠깐 빠졌다 돌아와도 드라이버는 다시 잇지 않는다.
            return link_problem(self.config['robot_host']) or '로봇 연결이 한 번 끊겼습니다'
        if driver.dead() or camera.dead():
            return f'{(driver if driver.dead() else camera).name}가 꺼졌습니다'
        if problem := link_problem(self.config['robot_host']):
            return problem
        try:
            state = self.arm.state()
        except RuntimeError as error:
            return str(error)
        return f'로봇이 {state} 상태입니다. 펜던트에서 알람을 풀고 서보를 켜세요' if state in STOPPED else ''

    def watch(self):
        """답을 기다리는 동안 연결을 살피고, 상태가 바뀌었을 때만 알린다."""
        trouble = self.find_trouble()
        if trouble and trouble != self.trouble:
            print()
            say(f'⚠ {trouble}. 연결을 확인한 뒤 r을 누르면 다시 연결합니다')
        if self.trouble and not trouble:
            print()
            say('로봇과 카메라가 다시 정상입니다. 이어서 하세요')
        self.trouble = trouble

    def usable(self):
        """연결에 문제가 없으면 True. 문제가 있으면 할 일을 알리고 False를 반환한다."""
        self.trouble = self.find_trouble()
        if self.trouble:
            say(f'⚠ {self.trouble}. 지금 찍거나 움직이면 값이 틀릴 수 있어 멈췄습니다. 연결을 확인하고 r을 누르세요')
        return not self.trouble

    def reconnect(self):
        """로봇이 다시 이어질 때까지 기다렸다가 드라이버와, 꺼진 카메라를 다시 켠다. 로봇은 움직이지 않는다.

        제어권을 잃으면 드라이버를 다시 켜야 되찾으므로, 이 프로그램이 켠 드라이버는 항상 다시 켠다.
        """
        say('다시 연결합니다. 그만두려면 Ctrl+C')
        try:
            while problem := link_problem(self.config['robot_host']):
                say(f'{problem}. 어댑터를 다른 USB 포트에 꽂아 보세요. 이어지면 저절로 계속합니다')
                time.sleep(3)
            driver, camera = self.programs.values()
            for program, broken in ((driver, driver.process is not None), (camera, camera.dead())):
                if broken:
                    say(f'{program.name}를 다시 켜는 중')
                    program.stop()
                    program.start()
            self.recorder.color, self.recorder.info, self.recorder.depths, self.recorder.joints = None, None, [], []
            if self.wait_ready():
                self.trouble = ''
                say('다시 연결됐습니다. 로봇은 지금 자세에 있습니다')
        except KeyboardInterrupt:
            print()
            say('다시 연결하지 않았습니다')

    def revive_camera(self):
        """영상이 끊긴 카메라만 껐다 켠다. 로봇은 움직이지 않는다. 다시 들어오면 True다."""
        camera = self.programs['color']
        if camera.process is None:                     # 이 프로그램이 켠 카메라가 아니다.
            return False
        say('⚠ 카메라 영상이 끊겨 카메라만 다시 켭니다. 로봇은 그대로 있습니다')
        camera.log.with_name(f'camera_{time.strftime("%H%M%S")}.log').write_text(camera.log.read_text(errors='replace'), encoding='utf-8')
        camera.stop()
        camera.start()
        self.recorder.color, self.recorder.info, self.recorder.depths, self.recorder.joints = None, None, [], []
        if not self.wait_ready(30):
            return False
        time.sleep(4)                                  # 막 켜면 색이 초록빛이다. 색과 밝기가 맞을 때까지 기다린다.
        return True

    def teach(self):
        """직접교시를 켜거나 끈다."""
        if self.arm.manual():
            self.arm.set_manual(False)
            say('직접교시를 껐습니다. 자동 모드입니다')
        else:
            self.arm.set_manual(True)
            say('직접교시를 켰습니다. 한 손으로 로봇을 받치고, 손목의 직접교시 버튼을 누른 채 옮기세요')
            say('버튼에서 손을 떼고 1~2초 뒤 Enter를 누르면 찍습니다. 끄려면 d를 한 번 더 누르세요')

    def go_auto(self):
        """직접교시 중이면 손을 뗐는지 묻고 자동 모드로 바꾼다. 거절하면 False다."""
        if not self.arm.manual():
            return True
        if ask('직접교시가 켜져 있습니다. 로봇에서 손을 떼고 물러난 뒤 Enter (다른 글자를 적으면 그만두기): '):
            say('그만뒀습니다. 직접교시는 그대로 켜져 있습니다')
            return False
        self.arm.set_manual(False)
        say('자동 모드로 바꿨습니다')
        return True

    def show_camera(self):
        """카메라 창을 띄운다. 이미 떠 있으면 그대로 둔다."""
        if self.view.process is None or self.view.dead():
            self.view.start()
            say('카메라 창을 띄웠습니다. 닫아도 촬영은 계속되고, v로 다시 열 수 있습니다')

    def close(self):
        """이 프로그램이 켠 드라이버, 카메라, 카메라 창만 끈다."""
        for program in (self.view, *self.programs.values()):
            if program.process is not None:
                say(f'{program.name}를 끄는 중')
                program.stop()

    def move(self, work, *values):
        """로봇에 명령하는 일을 하고, 실패하거나 Ctrl+C를 눌러도 안내로 돌아온다. 되면 True다."""
        if not self.usable():
            return False
        try:
            return work(*values) is not False
        except KeyboardInterrupt:
            print()
            say('멈췄습니다. 로봇은 지금 자세에 있습니다. 다시 움직이려면 h로 HOME부터 가세요')
        except RuntimeError as error:
            say(f'움직이지 못했습니다: {error}')
        return False

    def open_scene(self):
        """지금 장면으로 저장할 곳을 바꾸고 할 일을 안내한다."""
        scene = self.scenes[self.number]
        info = self.config['scenes'][scene]
        self.recorder.scene, self.recorder.folder = scene, self.root / 'records' / f'{self.stamp}_{scene}'
        print(f'\n━━━ 장면 {self.number + 1}/{len(self.scenes)} · {info["title"]} ({scene}) ━━━')
        for number, line in enumerate(info['todo'], 1):
            print(f'  {number}. {line}')
        print(f'  → {info["shots"]}장이 목표입니다. 지금 {self.count.get(scene, 0)}장\n\n{KEYS}')

    def after_shot(self, path):
        """찍은 사진의 상태와 다음 할 일을 알려 준다."""
        scene = self.scenes[self.number]
        info, state = self.config['scenes'][scene], json.loads(path.read_text(encoding='utf-8'))
        self.count[scene] = self.count.get(scene, 0) + 1
        if state['gripper'] is None:
            say('주의: 그리퍼 폭을 읽지 못했습니다. 폭을 알면 다음 사진의 메모에 적으세요')
        if self.finder:
            image = cv2.imread(str(path.with_suffix('.png')))
            objects = self.finder.find(image)
            (path.parent / 'seg').mkdir(exist_ok=True)
            cv2.imwrite(str(path.parent / 'seg' / f'{path.stem}.jpg'), draw(image, objects))
            say(f'모델이 찾은 물건: {tell(objects)}')
        left = info['shots'] - self.count[scene]
        if left > 0:
            say(f'{self.count[scene]}/{info["shots"]}장. {info["next"]}')
        else:
            say('이 장면은 다 찍었습니다. ' + ('c를 눌러 카메라 위치를 계산하세요' if scene == 'calibration'
                                          else 'n을 눌러 다음 장면으로 가세요. 더 찍어도 됩니다'))

    def shoot(self, note):
        """한 장 찍는다. 찍지 못하면 이유와 할 일을 알려 준다."""
        if not self.usable():
            return
        say('찍는 중입니다. 로봇과 물건을 건드리지 마세요')
        try:
            self.after_shot(self.recorder.shoot(note, asked=self.arm.joints()))
        except (TimeoutError, ValueError, RuntimeError) as error:
            say(f'찍지 못했습니다: {error}')

    def home(self):
        """자동 모드로 바꾸고 HOME으로 간다. HOME에 있으면 True다."""
        return self.move(self.go_auto) and self.move(go_home, self.arm, self.config, ask)

    def go_around(self):
        """HOME에서 출발해 정해 둔 자세를 돌며 찍는다."""
        route, skipped = make_plan(self.config)
        show(route, skipped)
        say(f'위 자세 {len(route) - 2}곳을 돌며 찍습니다. 움직일 때마다 묻습니다. Ctrl+C를 누르면 멈추고 안내로 돌아옵니다')
        if self.home():
            before = len(list(self.recorder.folder.glob('*.json')))
            done = self.move(tour, self.arm, self.recorder, route, ask)
            scene = self.scenes[self.number]
            self.count[scene] = self.count.get(scene, 0) + len(list(self.recorder.folder.glob('*.json'))) - before
            if done:
                say('다 돌고 HOME으로 돌아왔습니다. ' + ('c를 눌러 카메라 위치를 계산하세요' if scene == 'calibration'
                                                 else 'n을 눌러 다음 장면으로 가세요'))

    def fingers(self):
        """로봇은 그대로 두고 그리퍼만 여닫으며 손끝 높이를 재게 한다."""
        say('그리퍼 손끝 재기. HOME처럼 그리퍼가 똑바로 아래를 보고, 아래에 물건이 없어야 합니다')
        recorder, before = self.recorder, self.recorder.folder
        recorder.folder = self.root / 'records' / f'{self.stamp}_gripper'
        try:
            measure(self.arm.joints(), self.config, recorder.folder, ask,
                    lambda note: recorder.shoot(note, asked=self.arm.joints()))
        except (TimeoutError, ValueError) as error:
            say(f'재지 못했습니다: {error}')
        finally:
            recorder.folder = before

    def calibrate(self):
        """가장 최근의 calibration 사진으로 카메라 위치를 계산한다."""
        say('카메라 위치를 계산합니다. 1분쯤 걸릴 수 있습니다')
        try:
            save_calibration(self.root / 'records')
        except ValueError as error:
            say(f'계산하지 못했습니다: {error}')

    def list_scenes(self):
        """장면마다 찍은 수를 보여 준다."""
        for number, scene in enumerate(self.scenes):
            info, mark = self.config['scenes'][scene], '▶' if number == self.number else ' '
            print(f' {mark} {number + 1:2d}. {info["title"]}  {self.count.get(scene, 0)}/{info["shots"]}장')

    def run(self):
        """q를 누를 때까지 장면을 안내한다."""
        say('2단계: HOME으로 이동')
        self.home()
        say('3단계: 촬영')
        self.open_scene()
        while True:
            try:
                key = ask(f'\n[{self.config["scenes"][self.scenes[self.number]]["title"]}] 명령: ', self.watch)
            except KeyboardInterrupt:                  # 실수로 눌러도 드라이버가 꺼지지 않게 한다.
                print()
                say('끝내려면 q를 누르세요')
                continue
            if key == 'q':
                break
            if key in ('n', 'p'):
                self.number = min(max(self.number + (1 if key == 'n' else -1), 0), len(self.scenes) - 1)
                self.open_scene()
            elif key.isdecimal() and 1 <= int(key) <= len(self.scenes):
                self.number = int(key) - 1
                self.open_scene()
            elif key == 'l':
                self.list_scenes()
            elif key == 'h':
                self.home()
            elif key == 'd':
                self.move(self.teach)
            elif key == 'v':
                self.show_camera()
            elif key == 'r':
                self.reconnect()
            elif key == 't':
                self.go_around()
            elif key == 'e':
                if self.home() and self.move(erase, self.arm, make_wave(self.config), ask):
                    say('허공 지우기를 마치고 HOME으로 돌아왔습니다')
            elif key == 'g':
                self.move(self.fingers)
            elif key == 'c':
                self.calibrate()
            elif len(key) == 1:
                print(f'모르는 명령입니다.\n{KEYS}')
            else:
                self.shoot(key)
        self.list_scenes()
        say(f'저장한 곳: {self.root / "records"} (이름이 {self.stamp}로 시작하는 폴더)')


def main():
    """실행 방법에 따라 계산만 하거나 촬영 안내를 시작한다."""
    config = load_config()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('mode', nargs='?', choices=['plan', 'calibrate', *config['scenes']],
                        metavar='plan | calibrate | 장면 이름')
    mode = parser.parse_args().mode
    if mode == 'plan':
        show(*make_plan(config))
        return
    if mode == 'calibrate':
        try:
            save_calibration(ROOT / 'records')
        except ValueError as error:
            raise SystemExit(f'계산하지 못했습니다: {error}')
        return
    import rclpy
    from rclpy.signals import SignalHandlerOptions
    logs = ROOT / 'records' / 'logs' / time.strftime('%m%d_%H%M%S')
    sys.stdout = Screen(logs / 'guide.log')
    rclpy.init(signal_handler_options=SignalHandlerOptions.NO)   # Ctrl+C 뒤에도 정지를 요청할 수 있게 한다.
    node = rclpy.create_node('grasp_guide')
    guide = Guide(node, config, logs)
    guide.number = guide.scenes.index(mode) if mode else 0
    say('책상 정리 촬영을 시작합니다. 비상정지에 손이 닿는 곳에 서 주세요. 끝낼 때는 q')
    try:
        connected = guide.connect()
        while not connected and ask('연결을 확인한 뒤 Enter를 누르면 다시 해 봅니다. 끝내려면 q: ') != 'q':
            guide.close()
            connected = guide.connect()
        if connected:
            guide.show_camera()
            guide.run()
    except (KeyboardInterrupt, EOFError):
        print()
    finally:
        guide.close()
        node.destroy_node()
        rclpy.try_shutdown()
        say(f'끝났습니다. 화면 기록: {logs / "guide.log"}')


if __name__ == '__main__':
    main()
