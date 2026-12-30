"""현장 관리자가 보는 PC 앱의 창을 만들고 실행한다.

입력은 백엔드가 보낸 상태, 출력은 화면이다. 로봇에 직접 명령하지 않으며,
작업 취소도 백엔드를 통해 작업 관리자에게 요청한다.
"""
import ipaddress
import sys
from datetime import datetime
from pathlib import Path

import yaml
from PyQt5.QtCore import QEvent, QTimer
from PyQt5.QtGui import QIcon
from PyQt5.QtWidgets import (QApplication, QButtonGroup, QHBoxLayout, QMainWindow, QMessageBox,
                             QPushButton, QScrollArea, QStackedWidget, QVBoxLayout, QWidget)

from . import operator_token
from .operator_camera import CameraPage
from .operator_link import Api, StatusLink
from .operator_manual import ManualPage
from .operator_motion import MotionPage
from .operator_pages import AccountsPage, EventsPage, StatusPage
from .operator_widgets import MODES, SAFETY, UNKNOWN, label, show, side_by_side

CONFIG = Path(__file__).parents[1] / 'config' / 'operator.yaml'
STYLE = Path(__file__).with_name('operator.qss')
LOGO = Path(__file__).parents[1] / 'web' / 'icon.svg'
NAME = LOGO.with_name('wordmark.svg')


class OperatorWindow(QMainWindow):
    """어느 화면에서나 보이는 상태 막대와 메뉴, 화면들을 담은 앱의 창이다."""

    def __init__(self, link, api, desk_name):
        """상태 수신과 요청 창구를 화면에 연결하고 수신을 시작한다."""
        super().__init__()
        self.link, self.api = link, api
        self.view, self.online, self.last_received = None, False, None
        self.setWindowTitle('Doorain 관제')
        self.resize(1280, 860)

        self.mode, self.desk = label('환경 확인 중', 'chip'), label(desk_name, 'muted')
        self.connection, self.safety, self.clock = label(), label(), label('', 'muted')
        top = QWidget(objectName='top')
        logo = label()
        logo.setPixmap(QIcon(str(LOGO)).pixmap(36, 36))
        name = label()
        name.setPixmap(QIcon(str(NAME)).pixmap(104, 26))
        name.setAccessibleName('Doorain')
        self.setWindowIcon(QIcon(str(LOGO)))
        self.stop = QPushButton('긴급 정지', objectName='stop')
        self.stop.setToolTip('프로그램으로 로봇을 멈춥니다. 현장의 비상정지 버튼을 대신하지 않습니다.')
        self.stop.clicked.connect(self.stop_robot)
        top.setLayout(side_by_side(logo, name, label('관제', 'brand'), self.desk, self.mode,
                                   None, self.connection, self.safety, self.clock, self.stop))
        top.layout().setContentsMargins(24, 12, 24, 12)
        top.layout().setSpacing(22)

        self.status, self.events = StatusPage(self.ask_cancel, self.recover), EventsPage(api)
        self.accounts, self.manual = AccountsPage(api), ManualPage(api)
        self.camera, self.motion = CameraPage(api), MotionPage(api, self.open_moment)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.status)
        self.pages = QStackedWidget()
        self.buttons = QButtonGroup(self)
        menu = QHBoxLayout()
        menu.setContentsMargins(24, 0, 24, 0)
        menu.setSpacing(4)
        for page in (scroll, self.events, self.accounts, self.manual, self.camera, self.motion):
            self.pages.addWidget(page)
        for number, name in ((0, '운영 현황'), (4, '카메라'), (5, '로봇 동작'), (3, '로봇 조작'), (1, '작업 이력'), (2, '학생 계정')):
            button = QPushButton(name, objectName='menu', checkable=True)
            self.buttons.addButton(button, number)
            menu.addWidget(button)
        menu.addStretch()
        self.buttons.button(0).setChecked(True)
        self.buttons.idClicked.connect(self.open_page)
        bar = QWidget(objectName='menubar')
        bar.setLayout(menu)

        body = QWidget(objectName='body')
        layout = QVBoxLayout(body)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(top)
        layout.addWidget(bar)
        layout.addWidget(self.pages, 1)
        self.setCentralWidget(body)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(1000)
        self.tick()
        self.render()
        link.received.connect(self.receive)
        link.lost.connect(self.lose)
        link.start()

    def open_page(self, number):
        """메뉴에서 고른 화면을 열고, 목록이 있는 화면이면 최신 내용을 불러온다."""
        self.pages.setCurrentIndex(number)
        if number in (1, 2):
            (self.events if number == 1 else self.accounts).refresh()

    def open_moment(self, run, at):
        """로봇 동작 화면에서 고른 순간을 카메라 화면에서 보여 준다."""
        self.buttons.button(4).setChecked(True)
        self.open_page(4)
        self.camera.open_at(run, at)

    def receive(self, view):
        """백엔드가 보낸 상태를 표시하고, 저장이 끝난 시점에 열려 있는 목록을 갱신한다."""
        saved = view['unsaved'] == 0 and (not self.view or self.view['unsaved'] > 0)
        self.view, self.online, self.last_received = view, True, datetime.now()
        self.render()
        if saved and self.pages.currentIndex() == 1:
            self.events.refresh()

    def lose(self):
        """연결이 끊기면 마지막 정상 상태를 현재 상태처럼 보이지 않게 바꾼다."""
        self.online = False
        self.render()

    def render(self):
        """위쪽 막대와 운영 현황을 현재 정보로 다시 그린다."""
        robot = self.view['equipment']['robot'] if self.view else {}
        self.mode.setText(MODES.get(self.view['mode'], '환경 미확인')
                          if self.view else '환경 확인 중')
        if not self.online:
            last = f" · 마지막 수신 {self.last_received:%H:%M:%S}" if self.last_received else ''
            show(self.connection, (f'백엔드 연결 안 됨{last}', 'bad'))
            show(self.safety, ('보호 상태 확인 불가', 'warn'))
        else:
            connected = robot['driver_connected']
            show(self.connection, ('제어부 연결됨', 'good') if connected
                 else ('제어부 연결 안 됨', 'bad'))
            text, tone = SAFETY.get(robot['safety_state'], UNKNOWN) if connected else UNKNOWN
            if robot['motion_inhibited'] and robot['safety_state'] == 'NORMAL':
                text, tone = '긴급 정지됨', 'bad'
            show(self.safety, (f'보호 상태  {text}', tone))
        self.status.update_view(self.view, self.online)
        self.manual.update_view(self.view, self.online)

    def tick(self):
        """1초마다 시계를 갱신한다."""
        self.clock.setText(datetime.now().strftime('%H:%M:%S'))

    def stop_robot(self):
        """묻지 않고 바로 로봇 정지를 요청한다. 연결이 끊긴 것처럼 보여도 보내 본다."""
        self.manual.let_go()
        self.api.post('robot/stop', self._stopped)

    def _stopped(self, _, error):
        """정지 요청이 전달되지 않았으면 현장의 버튼을 누르도록 크게 알린다."""
        if error:
            QMessageBox.critical(self, '정지 요청 실패', '로봇에 정지를 전달하지 못했습니다.\n\n'
                                 '지금 현장의 비상정지 버튼을 누르세요.')

    def changeEvent(self, event):
        """다른 창으로 옮겨 가면 누르고 있던 수동 조작을 끝낸다."""
        if event.type() == QEvent.ActivationChange and not self.isActiveWindow():
            self.manual.let_go()
        super().changeEvent(event)

    def ask_cancel(self):
        """확인한 뒤 화면에 보이던 작업의 취소를 요청한다. 멈췄는지는 이후 상태로 표시한다."""
        task_id = self.view['task']['task_id']
        answer = QMessageBox.question(
            self, '작업 취소 요청', '진행 중인 작업의 취소를 요청할까요?\n\n'
            '비상정지가 아닙니다. 위험하면 현장의 비상정지 버튼을 누르세요.')
        if answer == QMessageBox.Yes:
            self.api.post(f'tasks/{task_id}/cancel', self._canceled)

    def recover(self):
        """화면에 보이는 보류 작업의 복구를 한 번 요청한다. 답이 올 때까지 다시 누를 수 없다."""
        self.status.recovery.go.setEnabled(False)
        self.api.post(f"tasks/{self.view['task']['task_id']}/recover", self._recovering)

    def _recovering(self, _, error):
        """복구가 접수되지 않았으면 이유를 알리고 버튼을 현재 조건에 맞게 되돌린다."""
        if error:
            QMessageBox.warning(self, '복구를 시작하지 못했습니다', error)
            self.render()

    def _canceled(self, _, error):
        """취소가 접수되지 않았을 때만 이유를 알린다."""
        if error:
            QMessageBox.warning(self, '취소하지 못했습니다', error)

    def closeEvent(self, event):
        """창을 닫을 때 상태 수신을 끝낸다. 진행 중인 작업은 계속된다."""
        self.manual.let_go()
        self.link.stop()
        event.accept()


def main():
    """설정과 접속 키를 읽고 앱을 실행한다."""
    config = yaml.safe_load(CONFIG.read_text(encoding='utf-8'))
    if not ipaddress.ip_address(config['server'].rsplit(':', 1)[0]).is_loopback:
        raise SystemExit('config/operator.yaml의 server는 127.0.0.1이어야 합니다.')
    try:
        token = operator_token.load()
    except FileNotFoundError:
        raise SystemExit('백엔드를 먼저 실행하세요: ./src/assistant_hmi/run_server.sh') from None
    app = QApplication(sys.argv)
    app.setStyleSheet(STYLE.read_text(encoding='utf-8'))
    window = OperatorWindow(StatusLink(config['server'], token, config['reconnect_seconds']),
                            Api(config['server'], token), config['desk_name'])
    window.show()
    sys.exit(app.exec_())


if __name__ == '__main__':
    main()
