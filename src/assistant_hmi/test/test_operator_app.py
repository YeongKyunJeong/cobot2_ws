"""화면 없이 관리자 앱을 켜고, 실제 백엔드·Neo4j와 함께 표시와 취소를 시험한다.

OPERATOR_SHOTS에 폴더를 지정하면 각 상황의 화면을 그림으로 저장한다.
"""
import gc
import os
import socket
import sys
import threading
import time
from traceback import format_exception
from uuid import uuid4

import httpx
import pytest
import uvicorn

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PyQt5.QtCore import QBuffer, QDateTime, Qt  # noqa: E402
from PyQt5.QtGui import QImage  # noqa: E402
from PyQt5.QtTest import QTest  # noqa: E402
from PyQt5.QtWidgets import QApplication, QLabel, QMessageBox  # noqa: E402

from assistant_hmi import path_study  # noqa: E402
from assistant_hmi.motion import Motion  # noqa: E402
from assistant_hmi.operator_app import STYLE, OperatorWindow  # noqa: E402
from assistant_hmi.operator_link import Api, StatusLink  # noqa: E402
from assistant_hmi.operator_pages import ai_tile  # noqa: E402
from assistant_hmi.plan_trace import PlanTrace  # noqa: E402
from assistant_hmi.records import connect  # noqa: E402
from assistant_hmi.server import create_app, load_yaml  # noqa: E402
from helpers import CONFIG, KEY, BreakableStore, add_student, login  # noqa: E402
from test_motion import BEGIN, add_photo, make_run, note_grasps, note_route  # noqa: E402


@pytest.fixture(autouse=True)
def no_hidden_error(monkeypatch):
    """화면을 그리다 난 오류는 PyQt가 삼켜 시험이 통과하므로, 모아 두었다가 실패로 알린다."""
    errors = []
    monkeypatch.setattr(sys, 'excepthook', lambda kind, error, trace: errors.append(''.join(format_exception(error))))
    yield
    assert not errors, errors[0]


@pytest.fixture
def desk():
    """임시 포트의 백엔드와 앱을 켜고 (앱, 창, 학생 접속, 저장소, 서버)를 제공한다."""
    student = f'test-{uuid4()}'
    real = connect(CONFIG)
    real.ensure_schema()
    store = BreakableStore(real)
    config = {**load_yaml('server.yaml'), 'save_retry_seconds': 0.05}
    add_student(real, student, '김시험')
    server = uvicorn.Server(uvicorn.Config(
        create_app(store, config, {**load_yaml('mock.yaml'), 'step_seconds': 0.15}, KEY,
                   {"id": "test", "units": [], "concepts": [], "edges": []}, {}),
        log_level='warning'))
    listener = socket.socket()
    listener.bind(('127.0.0.1', 0))
    address = '127.0.0.1:{}'.format(listener.getsockname()[1])
    thread = threading.Thread(target=server.run, kwargs={'sockets': [listener]})
    thread.start()
    while not server.started:
        time.sleep(0.01)
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(STYLE.read_text(encoding='utf-8'))
    window = OperatorWindow(StatusLink(address, KEY, 0.1), Api(address, KEY), '학습대 1')
    window.show()
    with httpx.Client(base_url=f'http://{address}') as client:
        login(client, student)
        yield app, window, client, store, (server, thread)
    window.close()
    store.down = False
    server.should_exit = True
    thread.join()
    with real.driver.session(database=real.database) as session:
        session.run('MATCH (u:Student {student_id: $id}) OPTIONAL MATCH (u)-[:STARTED]->(s) '
                    'OPTIONAL MATCH (s)-[:HAS_TASK]->(t) '
                    'OPTIONAL MATCH (t)-[:HAS_EVENT|HAS_RESULT]->(x) '
                    'OPTIONAL MATCH (s)-[:HAS_PROBLEM]->(p) OPTIONAL MATCH (s)-[:HAS_ATTEMPT]->(a) '
                    'DETACH DELETE u, s, t, x, p, a',
                    id=student).consume()
    real.close()


def until(app, condition):
    """앱을 움직이면서 조건이 참이 될 때까지 기다린다."""
    end = time.monotonic() + 8
    while not condition():
        assert time.monotonic() < end, '화면이 기대한 상태가 되지 않음'
        app.processEvents()
        time.sleep(0.005)


def cut_texts(window):
    """화면에 보이는 글자 중 자리가 모자라 잘린 것의 목록을 반환한다."""
    return [item.text() for item in window.findChildren(QLabel)
            if item.isVisible() and not item.wordWrap()
            and item.width() < item.sizeHint().width()]


def shoot(window, name):
    """배치가 끝난 화면에 잘린 글자가 없는지 확인하고, 요청했을 때만 그림으로 저장한다."""
    for _ in range(5):
        QApplication.sendPostedEvents()
        QApplication.processEvents()
    assert cut_texts(window) == []
    folder = os.environ.get('OPERATOR_SHOTS')
    if folder:
        window.grab().save(f'{folder}/{name}.png')


def ask(client, text, scenario='NORMAL'):
    """학생 웹처럼 모의 상황을 고르고 작업을 요청한다."""
    client.post('/api/mock/scenario', json={'name': scenario})
    reply = client.post('/api/tasks', json={'request_id': str(uuid4()), 'text': text})
    assert reply.status_code == 202
    return reply.json()['task_id']


def confirm(client):
    """현재 질문에 맞다고 답한다."""
    view = client.get('/api/current').json()
    assert client.post(f"/api/tasks/{view['task_id']}/answer", json={
        'prompt_id': view['prompt']['prompt_id'], 'choice_id': 'confirm'}).status_code == 200


def test_solve_question_and_connection_loss(desk):
    """질문 대기, 판서, 완료가 표시되고 연결이 끊기면 정상 상태로 보이지 않는다."""
    app, window, client, _, (server, thread) = desk
    page = window.status
    until(app, lambda: window.online)
    assert not page.cancel.isEnabled()
    task = ask(client, '이 문제 풀어 줘')
    until(app, lambda: page.phase.text() == '학생 응답 대기')
    assert '몇 번 문제' in page.notice.text()
    shoot(window, 'waiting')
    prompt = client.get('/api/current').json()['prompt']
    client.post(f'/api/tasks/{task}/answer', json={'prompt_id': prompt['prompt_id'],
                                                   'choice_id': '3'})
    until(app, lambda: '맞나요' in page.notice.text())
    confirm(client)
    until(app, lambda: page.values['M0609'].text() == '판서 중')
    assert page.values['RG2'].text() == '파지 확인' and page.problem.text() == '2x + 3 = 11'
    shoot(window, 'writing')
    assert {tile.property('tone') for tile in page.tiles.values()} == {'plain'}
    until(app, lambda: page.phase.text() == '완료')
    server.should_exit = True
    thread.join()
    until(app, lambda: not window.online)
    assert page.values['M0609'].text() == '확인 불가' and '마지막 수신' in window.connection.text()
    assert '확인 불가' in window.safety.text() and not page.cancel.isEnabled()
    assert not page.phase.isVisible()
    assert page.title.text() == '백엔드 연결 안 됨' and page.banner.property('tone') == 'bad'
    shoot(window, 'lost')


def test_robot_waits_for_enter(desk):
    """로봇 서버가 로봇 PC에서 Enter를 기다리면 관리자가 할 일로 바로 보인다."""
    app, window, *_ = desk
    until(app, lambda: window.online)
    page, view = window.status, window.view
    robot = {**view['equipment']['robot'], 'detail': '로봇 PC에서 Enter 확인을 기다립니다: 집게를 엽니다'}
    page.update_view({**view, 'equipment': {**view['equipment'], 'robot': robot}}, True)
    assert '확인을 기다리는 중' in page.title.text() and '집게를 엽니다' in page.notice.text()
    page.update_view(view, True)
    assert 'Enter' not in page.notice.text()


def test_robot_stop_recovery_and_diagnosis(desk, monkeypatch):
    """막힌 조건을 보여 주고, 복구가 실패하면 보류를 유지하며, 끝난 뒤에도 원인을 찾을 수 있다."""
    app, window, client, _, _ = desk
    page, events, panel = window.status, window.events, window.status.recovery
    until(app, lambda: window.online)
    assert panel.isHidden()
    task = ask(client, '수학 공부 준비해 줘', 'RECOVER_FAIL')
    until(app, lambda: page.phase.text() == '보류 · 현장 확인')
    assert '보호 정지' in window.safety.text() and '로봇 주변' in page.notice.text()
    assert page.values['잡고 있는 물건'].text() == '확인 불가'
    assert page.banner.property('tone') == 'bad' and page.cancel.isHidden()
    assert not panel.go.isEnabled() and '안전 정지(보호 정지됨)' in panel.blocked.text()
    assert '떨어질 수 있으며' in panel.warning.text()
    shoot(window, 'stopped')
    window.buttons.button(3).click()
    monkeypatch.setattr(window.manual, 'confirm', lambda *_: True)
    window.manual.unlock.click()
    window.buttons.button(0).click()
    until(app, lambda: panel.go.isEnabled())
    shoot(window, 'ready')
    panel.go.click()
    assert not panel.go.isEnabled()
    until(app, lambda: '복구 중단' in page.notice.text())
    assert '홈으로 가지 않음' in page.notice.text() and page.phase.text() == '보류 · 현장 확인'
    shoot(window, 'recovery_failed')
    client.post('/api/mock/scenario', json={'name': 'NORMAL'})
    until(app, lambda: panel.go.isEnabled())
    panel.go.click()
    until(app, lambda: panel.title.text() == '복구하는 중' and panel.go.isHidden())
    shoot(window, 'recovering')
    until(app, lambda: '복구 완료' in page.title.text() and window.view['unsaved'] == 0)
    assert page.values['RG2'].text() == '열림' and window.view['task']['phase'] == 'FAILED'
    shoot(window, 'recovered')
    window.buttons.button(1).click()
    until(app, lambda: task in [row['task_id'] for row in events.tasks])
    events.problems_only.setChecked(True)
    assert all(row['phase'] in ('FAILED', 'BLOCKED', 'CANCELED') for row in events.shown)
    events.list.selectRow([row['task_id'] for row in events.shown].index(task))
    gc.collect()  # 응답을 기다리는 동안 메모리를 정리해도 답을 받아야 한다.
    until(app, lambda: events.detail and events.detail['task_id'] == task)
    events.developer.setChecked(True)
    assert '로봇 주변' in events.guide.text() and task in events.summary.text()
    codes = [events.events.item(row, 3).text() for row in range(events.events.rowCount())]
    assert 'SAFETY_STOP' in codes
    shoot(window, 'events')
    assert events.events.columnWidth(2) >= events.events.sizeHintForColumn(2)


def test_database_outage_is_shown(desk):
    """DB가 꺼지면 저장 실패를 알리고, 돌아오면 정상으로 바뀐다."""
    app, window, client, store, _ = desk
    page = window.status
    store.down = True
    ask(client, '다 풀었어요')
    until(app, lambda: page.values['기록 저장'].text() == '저장 실패')
    until(app, lambda: page.phase.text() == '채점 · 안내')
    shoot(window, 'grading')
    until(app, lambda: page.phase.text() == '완료')
    assert 'DB에 연결할 수 없어' in page.notice.text()
    window.buttons.button(1).click()
    until(app, lambda: window.events.error.isVisible())
    store.down = False
    until(app, lambda: page.values['기록 저장'].text() == '정상' and not window.events.error.isVisible())


def test_reset_student_password(desk, monkeypatch):
    """학생을 찾아 임시 비밀번호를 만들면 한 번 보여 주고, 그 비밀번호로 로그인할 수 있다."""
    app, window, client, _, _ = desk
    page, student = window.accounts, client.get('/api/me').json()['login_id']
    window.buttons.button(2).click()
    until(app, lambda: student in [row['login_id'] for row in page.accounts])
    assert not page.reset.isEnabled()
    page.search.setText(student.upper())
    assert [row['name'] for row in page.shown] == ['김시험']
    page.list.selectRow(0)
    shoot(window, 'accounts')
    shown = []
    monkeypatch.setattr(QMessageBox, 'question', lambda *_: QMessageBox.Yes)
    monkeypatch.setattr(QMessageBox, 'information', lambda *args: shown.append(args[2]))
    page.reset.click()
    until(app, lambda: shown)
    password = shown[0].split('\n\n')[1]
    assert client.get('/api/me').status_code == 401
    assert client.post('/api/login', json={
        'login_id': student, 'password': password}).status_code == 200


def test_manual_control(desk, monkeypatch):
    """누르는 동안만 움직이고, 긴급 정지 뒤에는 확인하고 해제해야 다시 움직인다."""
    app, window, client, _, (server, _) = desk
    page = window.manual
    monkeypatch.setattr(page, 'confirm', lambda *_: True)
    monkeypatch.setattr(QMessageBox, 'question', lambda *_: QMessageBox.Yes)
    window.buttons.button(3).click()
    until(app, lambda: window.online)
    button = next(item for item in page.holds if item.accessibleName() == 'X +')
    assert not button.isEnabled()
    shoot(window, 'manual_off')
    page.power.click()
    until(app, button.isEnabled)
    start = window.view['manual']['position']['X']

    QTest.mousePress(button, Qt.LeftButton)
    until(app, lambda: window.view['manual']['position']['X'] > start + 6)
    assert not page.home.isEnabled() and button.isEnabled()
    shoot(window, 'manual_moving')
    QTest.mouseRelease(button, Qt.LeftButton)
    until(app, lambda: not window.view['manual']['moving'] and page.home.isEnabled())
    place = window.view['manual']['position']['X']

    QTest.mousePress(button, Qt.LeftButton)
    until(app, lambda: window.view['manual']['moving'] == 'X')
    window.stop.click()
    until(app, lambda: window.view['manual']['locked'])
    assert not button.isEnabled() and '긴급 정지됨' in window.safety.text()
    assert window.view['manual']['position']['X'] - place < 5
    shoot(window, 'manual_locked')
    QTest.mouseRelease(button, Qt.LeftButton)
    page.unlock.click()
    until(app, lambda: button.isEnabled() and not page.unlock.isVisible())

    page.clear.click()
    until(app, lambda: '이미 정상' in page.reason.text() and page.clear.isEnabled())
    robot = server.config.app.state.service.manual.robot
    robot.safety_state = 'PROTECTIVE_STOP'
    page.clear.click()
    until(app, lambda: '해제했습니다' in page.reason.text())
    assert robot.safety_state == 'NORMAL'
    shoot(window, 'manual_cleared')
    page.tell('')
    assert '해제했습니다' not in page.reason.text()

    page.method_buttons['TEACH'].click()
    until(app, lambda: window.view['manual']['method'] == 'TEACH' and page.guide.isEnabled())
    assert not button.isEnabled() and not page.home.isEnabled() and not page.open.isEnabled()
    assert page.guide.isVisible() and '직접교시 켜짐' == page.title.text()
    shoot(window, 'manual_teach')
    QTest.mousePress(page.guide, Qt.LeftButton)
    until(app, lambda: '손으로 움직이는 중' in page.title.text())
    assert not page.method_buttons['JOG'].isEnabled()
    shoot(window, 'manual_guided')
    QTest.mouseRelease(page.guide, Qt.LeftButton)
    until(app, page.method_buttons['JOG'].isEnabled)
    page.method_buttons['JOG'].click()
    until(app, lambda: button.isEnabled() and not page.guide.isVisible())

    page.home.click()                    # 한 번 누르면 손을 떼도 가고, 다시 누르면 멈춘다.
    until(app, lambda: window.view['manual']['moving'] == 'HOME' and '멈춤' in page.home.text())
    assert page.home.isEnabled() and not button.isEnabled()
    shoot(window, 'manual_homing')
    page.home.click()
    until(app, lambda: not window.view['manual']['moving'] and button.isEnabled())
    assert '한 번 누르면' in page.home.text()
    page.home.click()
    until(app, lambda: window.view['manual']['moving'] == 'HOME')
    window.buttons.button(0).click()
    until(app, lambda: not window.view['manual']['moving'])
    assert window.status.title.text() == '수동 조작 중'
    page.power.click()
    until(app, lambda: not window.view['manual']['on'])


def test_camera_page(desk, tmp_path):
    """왼쪽에 영상, 오른쪽에 로봇을 보여 준다. 끊기거나 실행을 바꾸면 앞의 그림을 남기지 않는다."""
    app, window, _, _, (server, _) = desk
    page = window.camera
    trace = PlanTrace(tmp_path / 'trace')
    server.config.app.state.motion = Motion(tmp_path / 'runs', trace)
    add_photo(make_run(tmp_path / 'runs'), second=3)
    window.buttons.button(4).click()
    until(app, lambda: '모의 환경에는 카메라가 없습니다' in page.screen.text() and page.runs.count() == 2)
    until(app, lambda: page.state.text() == '가짜 로봇')
    assert page.bar.isHidden() and not len(page.scene.points)
    shoot(window, 'camera_none')
    note_grasps(tmp_path / 'trace')                          # 계산이 시작되면 보이고, 끝나 버려지면 사라진다.
    until(app, lambda: page.scene.calc.playing())
    shoot(window, 'camera_calc')
    note_route(tmp_path / 'trace')
    until(app, lambda: (page.scene.calc.playing() or [{}])[0].get('trees'))      # 이어서 가지를 뻗어 길을 찾는다.
    shoot(window, 'camera_route')
    trace.drop_before(time.time())
    until(app, lambda: not page.scene.calc.order)
    legs, motion = path_study.study('eraser', [[480, -210, 90, 80, 80, 180]]), server.config.app.state.motion
    motion.studies = [(time.time_ns(), time.time(), {**legs[1], 'blind': False})]       # 길을 비교하는 과정이 끝까지 나온다.
    until(app, lambda: (page.scene.calc.playing() or [0, 0])[1] > .35)
    shoot(window, 'camera_study')
    page.scene.calc.begin -= 4
    until(app, lambda: (page.scene.calc.playing() or [0, 0])[1] > .8)
    shoot(window, 'camera_study_best')
    motion.studies = []
    until(app, lambda: not page.scene.calc.order)
    assert page.scene.calc.playing() is None
    page.picture_timer.stop()
    until(app, lambda: not page.camera.waiting)
    picture, data = QImage(640, 480, QImage.Format_RGB888), QBuffer()
    picture.fill(Qt.darkCyan)
    data.open(QBuffer.WriteOnly)
    picture.save(data, 'JPEG')
    page.got_camera('camera', bytes(data.data()), '')
    assert page.screen.pixmap().height() > 200 and page.rgb_note.text().startswith('실시간')
    page.got_camera('camera', None, '카메라 영상이 오지 않습니다')
    assert page.screen.text() == '카메라 영상이 오지 않습니다' and page.picture.isNull()

    page.runs.setCurrentIndex(1)
    page.choose()
    page.toggle()
    page.jump(60)
    until(app, lambda: page.title.text() == '빼기' and len(page.scene.points) and not page.picture.isNull())
    assert page.scene.moment['item']['held'] and page.rgb_note.text().startswith('그때 찍은 사진')
    shoot(window, 'camera_replay')
    page.jump(0)                                             # 사진을 찍기 전으로 가면 사진과 점이 없다.
    until(app, lambda: not len(page.scene.points) and page.picture.isNull())
    page.jump(60)
    until(app, lambda: len(page.scene.points))
    page.runs.setCurrentIndex(0)
    page.choose()
    assert not len(page.scene.points) and page.picture.isNull()
    until(app, lambda: page.state.text() == '가짜 로봇' and page.bar.isHidden())
    window.buttons.button(0).click()
    assert not page.timer.isActive() and not page.picture_timer.isActive()


def test_motion_page(desk, tmp_path):
    """지금 값을 보여 주고, 기록에서 기간과 데이터로 찾은 줄의 순간을 카메라 화면에서 연다."""
    app, window, _, _, (server, _) = desk
    page = window.motion
    server.config.app.state.motion = Motion(tmp_path, PlanTrace(tmp_path / 'trace'))
    folder = make_run(tmp_path)
    window.buttons.button(5).click()
    until(app, lambda: page.tiles['그리퍼 폭'].text().endswith('mm'))
    assert page.tiles['가장 큰 관절 토크'].text() == '-'       # 가짜 로봇은 토크를 모른다.
    assert not (tmp_path / 'trace').exists()                 # 계산 과정은 카메라 화면을 볼 때만 남긴다.
    os.utime(folder / 'robot.jsonl')                         # 기록이 늘어나는 중이면 그 값을 보인다.
    until(app, lambda: page.tiles['가장 큰 관절 토크'].text() == 'J2  -30.0 Nm')
    assert page.tiles['손끝 힘'].text() == '5.0 N' and page.tiles['그리퍼 폭'].text() == '22 mm'
    os.utime(folder / 'robot.jsonl', (BEGIN.timestamp() + 10,) * 2)
    page.follow.setChecked(False)
    page.begin.setDateTime(QDateTime(BEGIN))
    page.end.setDateTime(QDateTime(BEGIN.replace(second=10)))
    page.search()
    until(app, lambda: page.table.rowCount() == 100)
    assert not page.timer.isActive() and '-80 Nm' in page.peak.text() and '빼기' in page.peak.text()
    shoot(window, 'motion_log')
    page.data.setCurrentIndex(page.data.findData('events'))
    page.search()
    until(app, lambda: page.table.rowCount() == 8)
    assert page.graph.isHidden() and '놓쳤습니다' in page.table.item(0, 2).text()
    page.open_row(4, 0)
    until(app, lambda: window.camera.title.text() == '다가가기')
    assert window.camera.isVisible() and not window.camera.playing and not page.now_timer.isActive()


@pytest.mark.parametrize('name, state, text, tone', [
    ('grade', 'GRADING', '채점 중', 'info'), ('voice', 'SPEAKING', '음성 안내 중', 'info'), ('solve', 'SOLVING', '풀이 생성 중', 'info'),
    ('grade', 'ERROR', '채점 오류', 'bad'), ('camera', 'LOADING', '카메라 준비 중', 'warn'), ('vision', 'NEW', '물건 인식 NEW', 'info')])
def test_ai_tile_names_the_part_once(name, state, text, tone):
    """일하는 중에는 기능 이름을 두 번 적지 않고, 이상이나 준비 중이면 어느 기능인지 적는다."""
    assert ai_tile({'parts': {'interpret': {'state': 'READY'}, name: {'state': state}}}) == (text, tone)
