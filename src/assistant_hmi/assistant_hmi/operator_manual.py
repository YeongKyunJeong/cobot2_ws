"""관리자 앱의 로봇 조작 화면. 누르고 있는 동안만 움직이는 버튼, 한 번 누르는 홈, 정지 해제를 그린다.

입력은 백엔드의 상태, 출력은 백엔드에 보내는 요청이다. 허용 여부와 속도는 백엔드가 정한다.
"""
from uuid import uuid4

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtWidgets import (QButtonGroup, QCheckBox, QDialog, QDialogButtonBox, QFrame,
                             QGridLayout, QHBoxLayout, QMessageBox, QPushButton, QVBoxLayout,
                             QWidget)

from .operator_pages import set_tone
from .operator_widgets import GRIPPER, OBJECTS, UNKNOWN, card, label, show, side_by_side

NOTE_MS = 8000    # 안전모드 해제의 결과를 화면 위에 남겨 두는 시간
SIGNAL_MS = 100   # 누르고 있다는 신호를 보내는 간격. 백엔드의 hold_timeout_seconds보다 충분히 짧다.
METHODS = {'JOG': '버튼 조작', 'TEACH': '직접교시'}
HOME = ('한 번 누르면 홈으로', '가는 중 · 누르면 멈춤')     # 서 있을 때, 홈으로 가는 동안
SPEEDS = {'SLOW': '천천히', 'NORMAL': '보통', 'FAST': '빠르게'}
MOVES = (('위치', ('X', 'Y', 'Z', 'RX', 'RY', 'RZ')), ('관절', ('J1', 'J2', 'J3', 'J4', 'J5', 'J6')))
HINTS = {'X': '앞뒤', 'Y': '좌우', 'Z': '위아래', 'RX': '기울기', 'RY': '기울기', 'RZ': '회전'}
# 누르고 있는데 로봇이 스스로 멈췄을 때 알릴 이유
STOPS = {'LOST': '신호가 늦어 로봇을 멈췄습니다. 다시 누르세요.',
         'LIMIT': '더 갈 수 없는 위치라 멈췄습니다. 반대 방향이나 다른 축으로 움직이세요.'}
CHECKS = ('로봇이 닿는 곳에 사람이 없습니다', '로봇이 잡고 있거나 부딪힌 물건을 확인했습니다',
          '현장의 비상정지 버튼에 바로 손이 닿습니다')
# 직접교시는 사람이 로봇을 잡으므로 확인할 것이 다르다.
TEACH_CHECKS = ('로봇 옆에는 팔을 잡을 한 사람만 있습니다', '그리퍼가 잡고 있는 물건이 없거나 떨어져도 괜찮습니다',
                '설정된 툴 무게가 지금 달린 그리퍼와 같습니다', '현장의 비상정지 버튼에 바로 손이 닿습니다')


class CheckDialog(QDialog):
    """모든 항목을 직접 확인해야 다음으로 넘어갈 수 있는 창이다."""

    def __init__(self, parent, title, note, action, checks=CHECKS):
        """확인할 항목과 실행 버튼을 배치한다."""
        super().__init__(parent)
        self.setWindowTitle(title)
        self.boxes = [QCheckBox(text) for text in checks]
        buttons = QDialogButtonBox()
        self.go = buttons.addButton(action, QDialogButtonBox.AcceptRole)
        buttons.addButton('그만두기', QDialogButtonBox.RejectRole).setDefault(True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        self.go.setAutoDefault(False)
        self.go.setEnabled(False)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(26, 22, 26, 22)
        layout.setSpacing(14)
        for widget in (label(title, 'heading'), *self.boxes, label(note, 'muted'), buttons):
            layout.addWidget(widget)
        for box in self.boxes:
            box.toggled.connect(self.update_go)

    def update_go(self):
        """모두 확인했을 때만 실행 버튼을 켠다."""
        self.go.setEnabled(all(box.isChecked() for box in self.boxes))


class ManualPage(QWidget):
    """로봇 조작. 수동 모드, 이동, 홈, 그리퍼, 정지 해제를 한 화면에 둔다."""

    def __init__(self, api):
        """화면 요소를 배치하고 누름 신호를 보낼 타이머를 준비한다."""
        super().__init__()
        self.api, self.view, self.online = api, None, False
        self.motion, self.held, self.waiting = None, None, False
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.signal)

        self.title, self.reason = label('', 'headline'), label('', 'notice')
        self.reason.setWordWrap(True)
        self.power = QPushButton('', objectName='cancel')
        self.power.clicked.connect(self.toggle)
        self.unlock = QPushButton('정지 해제', objectName='cancel')
        self.unlock.clicked.connect(self.ask_unlock)
        self.clearing = False       # 안전모드 해제의 답을 기다리는 중인지
        self.note, self.note_timer = '', QTimer(self)      # 상태가 새로 와도 잠시 남겨 둘 안내
        self.note_timer.setSingleShot(True)
        self.note_timer.timeout.connect(lambda: self.tell(''))
        self.clear = QPushButton('안전모드 해제', objectName='cancel')
        self.clear.clicked.connect(self.ask_clear)
        self.banner = QFrame(objectName='banner')
        banner = QVBoxLayout(self.banner)
        banner.setContentsMargins(24, 18, 24, 18)
        banner.addLayout(side_by_side(self.title, None, self.clear, self.unlock, self.power))
        banner.addWidget(self.reason)

        methods, self.method_buttons = self._choices(METHODS, 'JOG', self.choose_method)
        self.speed = 'SLOW'
        speeds, self.speed_buttons = self._choices(SPEEDS, self.speed, self.choose_speed)
        self.speed_note = label('', 'muted')

        self.values, self.holds = {}, []
        self.guide = self._hold('누르는 동안 손으로 미는 흉내 (모의)', 'GUIDE')
        moves = QHBoxLayout()
        moves.setSpacing(12)
        for title, axes in MOVES:
            moves.addWidget(card(label(title, 'heading'), self._axes(axes)), 3)
        self.home = QPushButton(HOME[0], objectName='hold')
        self.home.setFocusPolicy(Qt.NoFocus)
        self.home.clicked.connect(self.toggle_home)
        self.holds.append(self.home)
        self.home.setMinimumHeight(64)
        home_note = label('팔이 홈보다 낮으면 홈 높이까지 먼저 올라갑니다.', 'muted')
        home_note.setWordWrap(True)
        self.gripper = label('', 'value')
        self.open, self.close_grip = QPushButton('열기'), QPushButton('닫기')
        self.open.clicked.connect(self.ask_open)
        self.close_grip.clicked.connect(lambda: self.send('gripper', {'on': False}))
        side = QVBoxLayout()
        side.setSpacing(12)
        side.addWidget(card(label('홈 위치', 'heading'), self.home, home_note))
        side.addWidget(card(side_by_side(label('그리퍼', 'heading'), None, self.gripper),
                            self._pair(self.open, self.close_grip)))
        side.addStretch()
        moves.addLayout(side, 2)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(12)
        layout.addWidget(self.banner)
        self.speed_row = self._box(side_by_side(label('속도', 'heading'), speeds, self.speed_note))
        self.how = label('', 'phase')
        layout.addLayout(side_by_side(label('조작 방법', 'heading'), methods, self.speed_row,
                                      self.guide, None, self.how))
        layout.addLayout(moves)
        layout.addStretch()
        layout.addWidget(label('위쪽의 긴급 정지는 프로그램으로 멈추는 기능입니다. 위험하면 '
                               '현장의 비상정지 버튼을 누르세요.', 'muted'))
        self.update_view(None, False)

    def _box(self, layout):
        """배치를 다른 배치 안에 넣을 수 있는 부품으로 감싸 반환한다."""
        box = QWidget()
        layout.setContentsMargins(0, 0, 0, 0)
        box.setLayout(layout)
        return box

    def _pair(self, *buttons):
        """버튼들을 같은 너비로 나란히 놓아 반환한다."""
        row = QHBoxLayout()
        for button in buttons:
            row.addWidget(button, 1)
        return self._box(row)

    def _choices(self, names, chosen, choose):
        """하나만 고르는 버튼들을 붙여 놓고 (부품, {이름: 버튼})을 반환한다."""
        group, row, buttons = QButtonGroup(self), QHBoxLayout(), {}
        row.setSpacing(0)
        for name, text in names.items():
            button = QPushButton(text, objectName='choice', checkable=True)
            button.setChecked(name == chosen)
            button.clicked.connect(lambda _, picked=name: choose(picked))
            group.addButton(button)
            row.addWidget(button)
            buttons[name] = button
        return self._box(row), buttons

    def _hold(self, text, axis, direction=1):
        """누르는 동안 움직이는 버튼을 만든다. 키보드로 실수로 눌리지 않게 한다."""
        button = QPushButton(text, objectName='hold')
        button.setFocusPolicy(Qt.NoFocus)
        button.pressed.connect(lambda: self.press(button, axis, direction))
        button.released.connect(self.let_go)
        button.setAccessibleName(f"{axis} {'+' if direction > 0 else '-'}")
        self.holds.append(button)
        return button

    def _axes(self, axes):
        """축마다 이름, 빼기, 현재 값, 더하기를 한 줄로 놓아 반환한다."""
        grid = QGridLayout()
        grid.setSpacing(8)
        for row, axis in enumerate(axes):
            self.values[axis] = label('', 'value')
            self.values[axis].setAlignment(Qt.AlignCenter)
            grid.addWidget(label(axis, 'value'), row, 0)
            grid.addWidget(label(HINTS.get(axis, ''), 'muted'), row, 1)
            grid.addWidget(self._hold('−', axis, -1), row, 2)
            grid.addWidget(self.values[axis], row, 3)
            grid.addWidget(self._hold('+', axis), row, 4)
        grid.setColumnStretch(3, 1)
        return self._box(grid)

    def choose_method(self, name):
        """직접교시는 확인한 뒤, 버튼 조작은 바로 바꾼다. 선택 표시는 백엔드가 받아들인 것을 따른다."""
        now = self.view['manual']['method']
        self.method_buttons[now].setChecked(True)
        if name != now and (name == 'JOG' or self.confirm(
                '직접교시로 바꾸기', '바꿔도 로봇은 저절로 움직이지 않습니다. 화면의 이동 버튼과 그리퍼는 잠깁니다.',
                '직접교시 시작', TEACH_CHECKS)):
            self.send('method', {'method': name})

    def choose_speed(self, name):
        """다음에 누를 이동의 속도를 고른다."""
        self.speed = name
        self.show_speed()

    def show_speed(self):
        """고른 속도의 실제 값을 적는다."""
        limits = self.view['manual']['speeds'][self.speed] if self.view else None
        self.speed_note.setText('{linear}mm/초 · {joint}도/초'.format(**limits) if limits else '')

    def update_view(self, view, online):
        """받은 상태로 제목, 이유, 위치, 버튼의 켜짐을 바꾼다."""
        self.view, self.online = view, online
        manual = view['manual'] if view else {
            'available': False, 'on': False, 'locked': False, 'moving': '', 'position': {}, 'method': 'JOG',
            'guided': False, 'can_pretend': False}
        robot, task = (view['equipment']['robot'], view['task']) if view else ({}, None)
        busy = bool(task and task['phase'] not in (
            'SUCCEEDED', 'PREVIEWED', 'CANCELED', 'FAILED'))
        real = 'safety_state' in manual     # 실제 로봇은 로봇 서버가 꺼져 있어도 백엔드가 직접 읽은 상태를 쓴다.
        if real:
            robot = {**robot, 'safety_state': manual['safety_state']}
            if robot.get('gripper_state') in (None, 'UNKNOWN'):
                robot['gripper_state'] = manual['gripper_state']
        unsure = robot.get('gripper_state') == 'UNKNOWN' and not real
        ready = online and manual['on'] and not manual['locked']
        teach = manual['method'] == 'TEACH'
        title, reason, tone = self._situation(manual, robot, busy, unsure)
        self.title.setText(title)
        self.reason.setText(self.note or reason)
        set_tone(self.banner, tone)
        self.power.setText('수동 모드 끄기' if manual['on'] else '수동 모드 켜기')
        self.power.setEnabled(bool(online and manual['available'] and (manual['on'] or not busy)))
        self.clear.setEnabled(bool(online and manual['available'] and not manual['moving'] and not self.clearing))
        self.unlock.setVisible(bool(online and manual['locked']))
        self.unlock.setEnabled(bool((manual['on'] or busy) and robot.get('safety_state')
                                    not in ('EMERGENCY_STOP', 'UNKNOWN')))
        if self.held and not ready:
            self.let_go()
        for button in self.holds:
            button.setEnabled(bool(ready and (button is self.guide) == teach
                                   and (self.held is None or button is self.held)))
        for button in (self.open, self.close_grip):
            button.setEnabled(bool(ready and not teach and not manual['moving']))
        for name, button in self.method_buttons.items():
            button.setChecked(name == manual['method'])
            button.setEnabled(bool(ready and not manual['moving'] and not manual['guided']))
        self.home.setText(HOME[self.held is self.home])
        self.speed_row.setVisible(not teach)
        self.guide.setVisible(bool(teach and manual['can_pretend']))
        self.how.setText('로봇을 잡은 사람만 움직입니다' if teach else '이동 버튼은 누르고 있는 동안만 움직입니다')
        for axis, value in self.values.items():
            known = online and axis in manual['position']
            unit = 'mm' if axis in ('X', 'Y', 'Z') else '°'
            value.setText(f"{manual['position'][axis]:.1f}{unit}" if known else '-')
        show(self.gripper, GRIPPER.get(robot.get('gripper_state'), UNKNOWN) if online else UNKNOWN)
        self.show_speed()

    def _situation(self, manual, robot, busy, unsure):
        """화면 맨 위의 (제목, 할 일, 색)을 정한다."""
        if not self.online:
            return ('백엔드 연결 안 됨', '로봇 상태를 알 수 없어 조작할 수 없습니다. 위험하면 현장의 '
                    '비상정지 버튼을 누르세요.', 'bad')
        if not manual['available']:
            return '여기서는 로봇을 조작할 수 없습니다', manual.get('problem', ''), 'plain'
        if manual['locked']:
            if robot.get('safety_state') == 'EMERGENCY_STOP':
                return ('비상정지 버튼이 눌려 있습니다',
                        '할 일: 주변을 확인하고 현장의 버튼을 직접 풀어 주세요.', 'bad')
            step = '정지 해제를 누른 뒤 운영 현황에서 복구를 실행하세요.' if busy else \
                '정지 해제를 누르고 주변을 확인하세요.' if manual['on'] else '수동 모드를 켜세요.'
            problem = manual.get('problem')
            return '로봇이 멈춰 있습니다', f"{problem + ' ' if problem else ''}할 일: {step}", 'bad'
        if manual.get('problem'):
            return '수동 조작을 확인하세요', manual['problem'], 'warn'
        if busy:
            return ('자동 작업 중이라 잠겨 있습니다',
                    '작업이 끝나거나 취소된 뒤 수동 모드를 켤 수 있습니다.', 'plain')
        if unsure:
            step = '물건을 받친 뒤 그리퍼를 열거나 닫으세요.' if manual['on'] else \
                '수동 모드를 켜고 그리퍼를 확인하세요.'
            return '그리퍼 상태를 알 수 없습니다', f'할 일: {step}', 'warn'
        if manual['guided']:
            return ('직접교시 · 손으로 움직이는 중', '아래에서 지금 위치를 볼 수 있습니다. 손을 떼면 그 자리에 멈춥니다.',
                    'warn')
        if manual['method'] == 'TEACH':
            return ('직접교시 켜짐', '로봇의 직접교시 버튼을 누른 채 팔을 잡고 움직이세요. 끝나면 버튼 조작으로 '
                    '바꾸세요.', 'warn')
        if manual['on']:
            return ('수동 모드 켜짐', '학생의 새 요청은 받지 않습니다. 끝나면 수동 모드를 끄세요.', 'warn')
        return '수동 모드 꺼짐', '로봇을 직접 움직이려면 수동 모드를 켜세요.', 'plain'

    def press(self, button, axis, direction):
        """누를 때마다 새 조작 번호를 만들고 신호를 보내기 시작한다."""
        self.let_go()
        self.held = button
        self.motion = {'motion_id': uuid4().hex, 'axis': axis, 'direction': direction,
                       'speed': self.speed}
        self.waiting = False
        self.signal()
        self.timer.start(SIGNAL_MS)

    def toggle_home(self):
        """한 번 누르면 홈까지 가고, 가는 중에 누르면 멈춘다. 앱이 꺼지면 신호가 끊겨 로봇도 멈춘다."""
        if self.held is self.home:
            self.let_go()
        else:
            self.press(self.home, 'HOME', 1)
            self.home.setText(HOME[1])

    def signal(self):
        """누르고 있다고 알린다. 앞선 답이 늦으면 보내지 않아 백엔드가 스스로 멈추게 한다."""
        if self.waiting:
            return
        self.waiting, motion = True, self.motion

        def answered(reply, error):
            """로봇이 멈췄거나 거절됐으면 신호를 그만 보내고, 필요한 이유만 알린다."""
            if motion is not self.motion:
                return
            self.waiting = False
            if error or not reply['moving']:
                self.let_go()
                if text := error or STOPS.get(reply['reason']):
                    self.reason.setText(text)
        self.api.post('robot/hold', answered, motion)

    def let_go(self):
        """신호를 멈추고 정지를 요청한다. 정지 요청이 실패해도 신호가 끊겨 백엔드가 멈춘다."""
        self.timer.stop()
        if self.motion:
            self.send('release', {'motion_id': self.motion['motion_id']})
        self.motion, self.held = None, None
        self.home.setText(HOME[0])

    def hideEvent(self, event):
        """다른 화면으로 옮기면 누르고 있던 조작을 끝낸다."""
        self.let_go()
        super().hideEvent(event)

    def send(self, path, body):
        """요청을 보내고 거절되면 이유를 알린다."""
        def answered(_, error):
            """실패했을 때만 이유를 화면 위에 적는다."""
            if error:
                self.reason.setText(error)
        self.api.post(f'robot/{path}', answered, body)

    def toggle(self):
        """수동 모드를 켜기 전에는 주변을 확인하게 하고, 끌 때는 바로 끈다."""
        if self.view['manual']['on']:
            self.send('manual', {'on': False})
        elif self.confirm('수동 모드 켜기', '켜져 있는 동안 학생의 새 요청은 받지 않습니다.', '켜기'):
            self.send('manual', {'on': True})

    def ask_unlock(self):
        """현장을 확인한 뒤 정지를 해제한다. 해제해도 로봇은 움직이지 않는다."""
        if self.confirm('정지 해제', '해제해도 로봇은 저절로 움직이지 않습니다.', '정지 해제'):
            self.send('unlock', {})

    def ask_clear(self):
        """현장을 확인한 뒤 제어기의 안전모드를 풀고 결과를 적는다."""
        if not self.confirm('안전모드 해제', '안전 정지, 서보 꺼짐, 복구 모드를 풉니다. 이동 명령은 보내지 않지만, '
                            '서보가 켜질 때 팔이 조금 움찔할 수 있습니다.', '안전모드 해제'):
            return

        def answered(_, error):
            """풀렸는지, 풀리지 않았으면 왜인지 알린다."""
            self.clearing = False
            self.tell(error or '안전모드를 해제했습니다. 로봇은 그 자리에 있습니다.')
            self.note_timer.start(NOTE_MS)
        self.clearing = True
        self.note_timer.stop()
        self.tell('안전모드를 해제하고 있습니다. 몇 초 걸릴 수 있습니다.')
        self.api.post('robot/clear', answered)

    def tell(self, note):
        """화면 위에 안내를 남긴다. 비우면 지금 상태의 설명으로 돌아간다."""
        self.note = note
        self.update_view(self.view, self.online)

    def ask_open(self):
        """잡은 물건이 떨어질 수 있으면 한 번 더 묻고 그리퍼를 연다."""
        robot = self.view['equipment']['robot']
        held = OBJECTS.get(robot['held_object_id'], robot['held_object_id'])
        if (held or robot['gripper_state'] in ('UNKNOWN', 'HOLDING', 'CLOSED')) \
                and QMessageBox.question(
                    self, '그리퍼 열기', f"{held or '잡고 있는 물건'}이(가) 떨어질 수 있습니다. "
                    '물건을 받치고 있나요?') != QMessageBox.Yes:
            return
        self.send('gripper', {'on': True})

    def confirm(self, title, note, action, checks=CHECKS):
        """확인 창을 열고 모든 항목을 확인했는지 반환한다."""
        return CheckDialog(self, title, note, action, checks).exec_() == QDialog.Accepted
