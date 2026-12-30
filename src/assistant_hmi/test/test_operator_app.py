"""화면 없이 관리자 앱을 켜고, 실제 백엔드·Neo4j와 함께 표시와 취소를 시험한다.

OPERATOR_SHOTS에 폴더를 지정하면 각 상황의 화면을 그림으로 저장한다.
"""
import gc
import os
import socket
import threading
import time
from uuid import uuid4

import httpx
import pytest
import uvicorn

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PyQt5.QtCore import QBuffer, Qt  # noqa: E402
from PyQt5.QtGui import QImage  # noqa: E402
from PyQt5.QtTest import QTest  # noqa: E402
from PyQt5.QtWidgets import QApplication, QLabel, QMessageBox  # noqa: E402

from assistant_hmi.operator_app import STYLE, OperatorWindow  # noqa: E402
from assistant_hmi.operator_link import Api, StatusLink  # noqa: E402
from assistant_hmi.records import connect  # noqa: E402
from assistant_hmi.server import create_app, load_yaml  # noqa: E402
from helpers import CONFIG, KEY, BreakableStore, add_student, login  # noqa: E402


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
    app, window, client, _, _ = desk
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

    QTest.mousePress(page.home, Qt.LeftButton)
    until(app, lambda: window.view['manual']['moving'] == 'HOME')
    window.buttons.button(0).click()
    until(app, lambda: not window.view['manual']['moving'])
    assert window.status.title.text() == '수동 조작 중'
    page.power.click()
    until(app, lambda: not window.view['manual']['on'])


def test_camera_page(desk, monkeypatch):
    """모의 환경에서는 카메라가 없다고 알리고, 영상이 오면 그리며, 끊기면 마지막 영상을 지운다."""
    app, window, _, _, _ = desk
    page = window.camera
    window.buttons.button(4).click()
    until(app, lambda: '모의 환경에는 카메라가 없습니다' in page.screen.text())
    shoot(window, 'camera_none')
    page.timer.stop()
    until(app, lambda: not page.waiting)
    picture, data = QImage(640, 480, QImage.Format_RGB888), QBuffer()
    picture.fill(Qt.darkCyan)
    data.open(QBuffer.WriteOnly)
    picture.save(data, 'JPEG')
    page.receive(bytes(data.data()), '')
    assert page.screen.pixmap().height() > 300 and '마지막 수신' in page.received.text()
    shoot(window, 'camera')
    page.receive(None, '카메라 영상이 오지 않습니다')
    assert page.screen.text() == '카메라 영상이 오지 않습니다' and page.picture.isNull()
    page.timer.start()
    window.buttons.button(0).click()
    assert not page.timer.isActive()
