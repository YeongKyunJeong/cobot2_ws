#!/usr/bin/env python3
"""모드 2. 정욱 씨의 파지 코드(src/assistant_grasp)로 물건 하나를 갖다주기만 하거나 정리만 한다. **실제 로봇이 움직인다.**

사용법: .venv/bin/python scripts/mode2.py pen fetch            책상을 훑어 찍고, 펜을 학생 책상에 놓고 HOME
        .venv/bin/python scripts/mode2.py eraser return       책상을 훑어 찍고, 학생 책상의 지우개를 제자리에 놓고 HOME
        물건: pen, eraser, book    --speed 50|80|100 속도(%)    --step 단계마다, 닿기 직전에도 Enter

정욱 씨의 real_test.sh는 준비와 정리를 이어서 하고 드라이버도 따로 켠다. 여기서는 그 코드를 고치지 않고 불러,
이미 켜 둔 우리 로봇 드라이버와 카메라(pen_env.bash)로 필요한 쪽만 한다. 잡는 방법과 길 계산, 안전 검사는 정욱 씨 코드 그대로다.
움직이기 전마다 Enter를 기다린다. 실물에서 확인하기 전이라 자동 실행은 넣지 않았다.
모드 1과 같은 잠금 파일을 써서 두 모드가 동시에 움직이지 않는다.
"""
import argparse
import fcntl
import json
import sys
import time

import numpy as np

import eraser_vision as ev
from capture_photos import CAMERA

ROOT = ev.ROOT
sys.path.append(str(ROOT/'src/assistant_hmi'))  # 정욱 씨 코드가 팔 계산에 쓴다.
THINGS = dict(pen='pen', eraser='eraser', book='math_book')


def our_topics(config, camera):
    """정욱 씨 설정의 카메라 이름만 우리가 켠 카메라로 바꾼다. 설정 파일은 고치지 않는다."""
    config['topics'].update(color=camera+'/color/image_raw', depth=camera+'/aligned_depth_to_color/image_raw',
                            info=camera+'/color/camera_info')
    return config


def last_home(records, name):
    """이 물건을 마지막으로 옮긴 기록이 '갖다주기'면 그때 집었던 자세를, 아니면 None을 반환한다. 그 자리로 돌려놓는다."""
    for file in sorted(records.glob('*_session/events.jsonl'), key=lambda f: f.stat().st_mtime, reverse=True):
        pick = home = None
        for line in file.read_text(encoding='utf-8').splitlines():
            one = json.loads(line)
            if one.get('thing') == name and one['kind'] == 'plan':
                pick = one['pick']
            elif one.get('thing') == name and one['kind'] == 'moved':
                home = (None if one['back'] else pick), True
        if home:
            return None if home[0] is None else np.array(home[0], float)
    return None


def carry_one(session, name, back):
    """책상을 훑어 찍고 물건 하나만 옮긴 뒤 HOME으로 간다. 정욱 씨 Session.run에서 필요한 쪽만 한다. 옮겼으면 True다."""
    title = '정리' if back else '갖다주기'
    session.title(f'모드 2 · {title}', '로봇이 여러 자세로 돌며 책상을 찍습니다. 움직이는 곳에 사람과 손이 없어야 합니다.')
    session.survey(title)
    done = session.carry(name, int(back))
    session.go_home()
    session.log.event('end', ready=[] if back or not done else [name], tidied=[name] if back and done else [])
    return done


def main():
    parser = argparse.ArgumentParser(formatter_class=argparse.RawDescriptionHelpFormatter, description=__doc__)
    parser.add_argument('thing', choices=tuple(THINGS))
    parser.add_argument('way', choices=('fetch', 'return'))
    parser.add_argument('--speed', type=int, choices=(50, 80, 100), default=50)
    parser.add_argument('--step', action='store_true', help='단계마다, 물건에 닿기 직전에도 Enter를 기다린다')
    parser.add_argument('--camera', default=CAMERA)
    args = parser.parse_args()
    if not ev.env_ready():
        parser.error('이 터미널에 로봇 설정이 없음. 먼저 이 줄을 실행하세요: cd ~/cobot2_ws && source scripts/pen_env.bash')
    try:
        from assistant_grasp import reach, session as team
        from assistant_grasp.guide import Guide, Screen, say
        from assistant_grasp.logbook import Logbook
        from assistant_grasp.record import ROOT as GRASP, load_config
    except ModuleNotFoundError as error:
        parser.error(f'{error.name}이 없음. python3 대신 .venv/bin/python으로 실행하세요')
    if not hasattr(team.Session, 'go_home'):
        parser.error('정욱 씨 코드가 예전 것임. 팀 main을 먼저 합쳐야 모드 2를 쓸 수 있습니다')
    name, back = THINGS[args.thing], args.way == 'return'
    config = our_topics(load_config(), args.camera)
    reach.TIP += config['real']['tip_longer']
    (ROOT/'build').mkdir(exist_ok=True)
    with (ROOT/'build/pen_real.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            parser.error('다른 로봇 프로그램이 움직이는 중. 끝난 뒤 다시 실행하세요')
        import rclpy
        from rclpy.signals import SignalHandlerOptions
        folder = GRASP/'records'/f'{time.strftime("%m%d_%H%M%S")}_session'
        home = last_home(GRASP/'records', name) if back else None
        log, screen, done = Logbook(folder), sys.stdout, False
        sys.stdout = Screen(folder/'screen.log')
        log.event('start', percent=args.speed, step=args.step, arguments=sys.argv[1:])
        rclpy.init(args=[], signal_handler_options=SignalHandlerOptions.NO)  # Ctrl+C 뒤에도 정지를 요청할 수 있게 한다.
        node = rclpy.create_node('grasp_mode2')
        guide = Guide(node, config, folder/'programs')
        try:
            if guide.finder is None:
                raise RuntimeError('물건을 찾는 모델 파일이 없습니다')
            # guide.connect()는 드라이버를 스스로 켜므로 쓰지 않는다. 켜 둔 것이 없으면 여기서 멈춘다.
            if not guide.wait_ready(15):
                raise RuntimeError('로봇 드라이버(터미널 1)와 카메라(터미널 2)를 먼저 켜세요')
            if guide.usable():
                log.watch(config)
                if not guide.move(guide.go_auto) or not team.preflight(guide, config, log):
                    say('위의 ✘를 고친 뒤 다시 실행하세요. 로봇은 움직이지 않았습니다')
                elif guide.home():
                    done = carry_one(team.Session(guide.arm, guide.recorder, guide.finder.find, config, log, args.speed, args.step,
                                                  only=[name], resume=None if home is None else {name: home}), name, back)
                    say('끝났습니다' if done else '옮기지 않았습니다')
        except team.ERRORS as error:
            say(f'멈췄습니다: {error}')
            say('로봇은 지금 자세에 있습니다. 물건을 쥐고 있으면 손으로 받친 뒤 펜던트로 정리하세요')
            log.event('stopped', why=str(error))
        except (KeyboardInterrupt, EOFError):
            say('그만뒀습니다. 로봇은 지금 자세에 있습니다. 물건을 쥐고 있으면 손으로 받친 뒤 펜던트로 정리하세요')
            log.event('stopped', why='사람이 멈춤')
        finally:
            guide.close()
            log.close()
            node.destroy_node()
            rclpy.shutdown()
            say(f'기록: {folder}')
            sys.stdout = screen
    raise SystemExit(0 if done else 1)


if __name__ == '__main__':
    main()
