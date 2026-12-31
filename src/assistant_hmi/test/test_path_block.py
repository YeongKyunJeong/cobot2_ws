"""로봇의 길이 막혔을 때의 판단, 확대 사진, 학생에게 보내는 값을 시험한다."""
import os
import time

import cv2
import numpy as np
import pytest
import yaml

from assistant_hmi import path_block
from assistant_hmi.messages import student_message
from assistant_hmi.mock_manager import STATE_FIELDS
from assistant_hmi.operator_view import guide
from helpers import ask, login, wait

VIEW = path_block.ROOT / 'src/assistant_robot/config/view_poses.yaml'
LENS = np.array([[910., 0, 640], [0, 910., 360], [0, 0, 1]])


def ended(detail, phase='FAILED', code='PLAN_FAILED'):
    """막혀서 끝난 물건 옮기기의 상태를 만든다."""
    return {**STATE_FIELDS, 'phase': phase, 'intent': 'FETCH', 'code': code, 'detail': detail,
            'current_object_id': 'pen'}


# 앞의 문장들은 scripts/route_run.py가 실제로 내는 말이다.
@pytest.mark.parametrize('detail, words, clear', [
    ('가야 할 자리가 새 물건(520, -100)에 막힘. 치워 주세요', '지나갈 길이 막혔어요', True),
    ('피해 가는 길을 찾지 못함. 길을 막은 물건을 치워 주세요', '지나갈 길이 막혔어요', True),
    ('돌아가는 길에서 관절이 400도나 돎(한도 300도). 길을 막은 물건을 치워 주세요', '지나갈 길이 막혔어요', True),
    ('판서 보드나 그 바로 옆에 새 물건(520, 100)이 있음. 치워 주세요', '지나갈 길이 막혔어요', True),
    ('물건을 가까이서 볼 자리가 모두 막힘: 가야 할 자리가 새 물건(300, 20)에 막힘. 치워 주세요', '지나갈 길이', True),
    ('놓을 곳에 물건이나 책이 있음 / 둘레 26 cm 안에서 대신 놓을 빈 자리도 못 찾음', '놓을 자리가 막혔어요', True),
    ('곧게 가는 길이 cup에 막힘. 치워 주세요', '관리자에게', False)])
def test_blocked_words(detail, words, clear):
    """막힌 까닭에 맞게 말하고, 원래 있는 물건이면 학생에게 치우라고 하지 않는다."""
    state = ended(detail)
    assert path_block.is_blocked(state) and path_block.can_clear(state) is clear
    assert words in student_message(state) and ('치운 뒤' in guide(state)) is clear


def test_other_failures_and_holds_do_not_ask_to_clear():
    """다른 실패는 막힘이 아니고, 로봇이 보류 중이면 가까이 오게 하지 않는다."""
    assert not path_block.is_blocked(ended('팔이 막힘(뒤처짐 3.2도)'))
    assert not path_block.is_blocked(ended('물건을 찾거나 재지 못했습니다.'))
    held = ended('곧게 가는 길이 새 물건(1, 2)에 막힘. 치워 주세요', 'BLOCKED', 'GRIP_UNCERTAIN')
    assert path_block.is_blocked(held) and not path_block.can_clear(held)
    assert '가까이 가지 말고' in student_message(held)
    done = {**held, 'phase': 'FAILED', 'stage': 'RECOVERED'}      # 복구를 마친 상태에는 처음 원인이 남는다.
    assert not path_block.is_blocked(done) and '다시 준비됐어요' in student_message(done)


@pytest.fixture
def shot(tmp_path):
    """로봇이 책상 전체 자세에서 찍은 것처럼 사진과 자세를 남긴다. 두 물건에 빨간 상자가 있다."""
    tcp = np.array(yaml.safe_load(VIEW.read_text())['desk_all']['tcp_base_mm_deg'], float)
    np.savez(tmp_path / '20261231_120000.npz', lens=LENS, tcp=tcp)
    image, spots = np.full((720, 1280, 3), 200, np.uint8), {(400, 0): 60, (600, 150): 120}
    for spot, gray in spots.items():
        x, y = map(int, path_block.pixel_of(spot, tmp_path))
        assert 60 < x < 1220 and 60 < y < 660
        cv2.rectangle(image, (x - 40, y - 40), (x + 40, y + 40), (gray,) * 3, -1)
        cv2.rectangle(image, (x - 45, y - 45), (x + 45, y + 45), path_block.RED, 1)
    cv2.imwrite(str(tmp_path / 'last_look.png'), image)
    return tmp_path


def read(photo):
    """JPEG를 그림으로 되돌린다."""
    return cv2.imdecode(np.frombuffer(photo, np.uint8), cv2.IMREAD_GRAYSCALE)


def test_photo_shows_the_named_thing(shot):
    """이름에 적힌 위치의 물건만 확대하고, 위치를 모르면 표시된 물건을 모두 보인다."""
    for spot, gray in (((400, 0), 60), ((600, 150), 120)):
        image = read(path_block.take_photo('가야 할 자리가 새 물건({}, {})에 막힘'.format(*spot), 0, shot))
        middle = image[image.shape[0] // 2, image.shape[1] // 2]
        assert image.shape[1] < 400 and abs(int(middle) - gray) < 8
    both = read(path_block.take_photo('피해 가는 길을 찾지 못함. 길을 막은 물건', 0, shot))
    assert (abs(both.astype(int) - 60) < 8).sum() > 4000 and (abs(both.astype(int) - 120) < 8).sum() > 4000
    assert read(path_block.take_photo('놓을 곳에 물건이 있음', 0, shot)).shape == (720, 1280)


def test_old_or_missing_photo_is_not_used(shot, tmp_path):
    """이번 작업 전에 찍은 사진은 쓰지 않고, 자세 기록이 없어도 사진은 보인다."""
    old = time.time() - 100
    os.utime(shot / 'last_look.png', (old, old))
    assert path_block.take_photo('막힘', time.time() - 10, shot) is None
    assert path_block.take_photo('막힘', 0, tmp_path / 'none') is None
    (shot / '20261231_120000.npz').unlink()
    assert path_block.take_photo('새 물건(400, 0)에 막힘', 0, shot)


def test_student_gets_the_photo_until_the_next_task(env):
    """길이 막히면 본인에게만 사진을 주고, 새 작업이 시작되면 없앤다."""
    client, _, prefix = env
    login(client, prefix + 'a')
    client.post('/api/mock/scenario', json={'name': 'PATH_BLOCKED'})
    task = ask(client, '펜 가져다줘').json()['task_id']
    view, end = wait(client, 'FAILED'), time.monotonic() + 5
    while not view['blocked']['photo'] and time.monotonic() < end:
        time.sleep(.02)
        view = client.get('/api/current').json()
    assert view['blocked'] == {'place': False, 'photo': True} and '물건을 치우고' in view['message']
    photo = client.get(f'/api/tasks/{task}/blocked.jpg')
    assert photo.headers['content-type'] == 'image/jpeg' and read(photo.content) is not None
    login(client, prefix + 'b')
    assert client.get(f'/api/tasks/{task}/blocked.jpg').status_code == 404
    login(client, prefix + 'a')
    client.post('/api/mock/scenario', json={'name': 'NORMAL'})
    ask(client, '펜 가져다줘')
    assert wait(client, 'SUCCEEDED')['blocked'] is None
