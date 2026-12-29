"""관리자 앱의 세 화면(운영 현황, 작업 이력, 학생 계정)을 그린다.

입력은 백엔드가 보낸 상태와 조회 결과다. 로봇에 직접 명령하지 않으며, 요청은 Api로만 보낸다.
"""
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (QCheckBox, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLineEdit,
                             QMessageBox, QPushButton, QSplitter, QVBoxLayout, QWidget)

from .operator_widgets import (AI, CHECKS, GRIPPER, INTENTS, MODES, OBJECTS, PHASES,
                               PROBLEM_PHASES, ROBOT, STEP_MARKS, UNKNOWN, VERDICTS, card, clear, event_row,
                               fill, label, local_time, show, side_by_side, table)


def set_tone(frame, tone):
    """상자의 바탕색을 정상, 확인, 이상 중 하나로 바꾼다."""
    if frame.property('tone') != tone:
        frame.setProperty('tone', tone)
        for widget in (frame, *frame.findChildren(QWidget)):
            widget.style().unpolish(widget)
            widget.style().polish(widget)


class StatusPage(QWidget):
    """운영 현황. 위에서부터 지금 할 일, 장비 상태, 판독과 최근 이력을 보여 준다."""

    def __init__(self, on_cancel):
        """화면 요소를 배치하고 취소 버튼을 연결한다."""
        super().__init__()
        self.title, self.phase = label('', 'headline'), label('', 'phase')
        self.request, self.notice = label('', 'request'), label('', 'notice')
        self.notice.setWordWrap(True)
        self.ids = label('', 'muted')
        self.ids.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.cancel = QPushButton('작업 취소 요청', objectName='cancel')
        self.cancel.clicked.connect(on_cancel)
        self.steps = QHBoxLayout()
        self.steps.setSpacing(6)
        self.banner = QFrame(objectName='banner')
        banner = QVBoxLayout(self.banner)
        banner.setContentsMargins(24, 20, 24, 20)
        banner.setSpacing(12)
        banner.addLayout(side_by_side(self.title, self.phase, None, self.cancel))
        banner.addWidget(self.request)
        banner.addWidget(self.notice)
        banner.addLayout(self.steps)

        self.values, self.tiles = {}, {}
        tiles = QGridLayout()
        tiles.setSpacing(10)
        for column, name in enumerate(('M0609', 'RG2', '잡고 있는 물건', '카메라', 'AI', '기록 저장')):
            self.values[name] = label('', 'value')
            self.tiles[name] = QFrame(objectName='tile')
            box = QVBoxLayout(self.tiles[name])
            box.setContentsMargins(14, 12, 14, 12)
            box.addWidget(label(name, 'muted'))
            box.addWidget(self.values[name])
            tiles.addWidget(self.tiles[name], 0, column)
            tiles.setColumnStretch(column, 1)

        self.problem_number, self.problem = label('', 'muted'), label('', 'formula')
        self.problem.setWordWrap(True)
        self.values['풀이 검산'] = label('', 'value')
        self.lines, self.solution = QVBoxLayout(), QWidget()
        self.lines.setSpacing(4)
        solution = QVBoxLayout(self.solution)
        solution.setContentsMargins(0, 0, 0, 0)
        solution.addLayout(side_by_side(label('풀이 검산', 'muted'), self.values['풀이 검산'], None))
        solution.addWidget(label('판서할 줄', 'muted'))
        solution.addLayout(self.lines)
        self.reading = card(label('읽은 문제와 판서', 'heading'), self.problem_number, self.problem,
                            self.solution)
        self.reading.layout().addStretch()
        self.history = table(['시각', '상태', '내용'], 2)
        self.history.setMinimumHeight(220)
        bottom = QHBoxLayout()
        bottom.setSpacing(12)
        bottom.addWidget(self.reading, 2)
        bottom.addWidget(card(side_by_side(label('이번 작업의 진행', 'heading'), None, self.ids),
                              self.history), 3)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(12)
        layout.addWidget(self.banner)
        layout.addLayout(tiles)
        layout.addLayout(bottom, 1)

    def update_view(self, view, online):
        """받은 상태를 표시한다. 연결이 끊겼으면 장비 상태를 정상으로 보이지 않게 한다."""
        task = view and view['task']
        self._update_banner(view, task, online)
        self._update_devices(view, task, online)
        found = bool(task and task['problem_text'])
        self.problem_number.setText(f"{task['problem_number']}번" if found else '아직 읽은 문제가 없습니다')
        self.problem.setText(task['problem_text'] if found else '')
        self.problem.setVisible(found)
        self.solution.setVisible(found)
        clear(self.lines)
        for text in task['board_lines'] if task else []:
            self.lines.addWidget(label(text, 'board'))
        self.ids.setText('작업 {}   세션 {}'.format(task['task_id'][:10], task['session_id'][:10])
                         if task else '')
        self.ids.setToolTip('작업 {task_id}\n세션 {session_id}\n관측 {observation_id}'.format(**task)
                            if task else '')
        fill(self.history, [event_row(event) for event in reversed(view['events'])] if view else [])

    def _update_banner(self, view, task, online):
        """지금 무엇을 하는지와 관리자가 할 일을 맨 위에 적고, 조치가 필요할 때만 색을 켠다."""
        notes = []
        if task:
            if task['phase'] == 'CANCELING':
                notes.append(task['waiting'])
            if task['question']:
                notes.append(f"학생에게 물은 말: {task['question']}")
            if task['guide']:
                notes.append(f"할 일: {task['guide']}")
        text, tone = PHASES.get(task['phase'], (task['phase'], 'plain')) if task else ('', 'plain')
        if view and view['db_down']:
            notes.append(f"DB에 연결할 수 없어 기록 {view['unsaved']}건을 다시 저장하고 있습니다. "
                         '작업은 계속됩니다.')
            tone = tone if tone == 'bad' else 'warn'
        if view and view['rejected']:
            notes.append('저장하지 못한 기록이 있습니다. 백엔드 로그를 확인하세요: '
                         + ', '.join(view['rejected']))
            tone = 'bad'
        if not online:
            notes = ['장비와 작업의 현재 상태를 알 수 없습니다. 아래 내용은 마지막으로 받은 것입니다. '
                     '현장을 직접 확인하세요.']
            tone = 'bad'
        manual = view['manual'] if view else None
        idle = VERDICTS.get(task['phase'], '정상 진행 중') if task else '새 요청을 기다리는 중'
        if online and task and task['code'] == 'NOT_IMPLEMENTED':
            idle, tone = '아직 없는 기능입니다', 'plain'
            notes = ['작업 관리자에 아직 만들어지지 않았습니다. 고장이 아닙니다.']
        # 작업이 끝난 뒤에도 로봇이 잠겨 있으면 그것이 지금 할 일이다.
        if online and manual['gate'] == 'MANAGER_OFFLINE':
            idle, tone = '작업 관리자 연결 안 됨', 'bad'
            notes = ['할 일: 작업 관리자가 켜져 있는지 확인하세요. 아래 작업은 마지막으로 받은 내용입니다.']
        elif online and manual['gate'] and not (task and task['can_cancel']):
            idle, step, tone = (
                ('로봇이 멈춰 있습니다', '주변을 확인하고 정지를 해제하세요.', 'bad') if manual['locked']
                else ('수동 조작 중', '점검을 마치면 수동 모드를 끄세요.', 'warn') if manual['on']
                else ('그리퍼 상태를 알 수 없습니다', '수동 모드를 켜고 그리퍼를 확인하세요.', 'warn'))
            notes = [f'할 일: ‘로봇 조작’에서 {step}']
        self.title.setText('백엔드 연결 안 됨' if not online else idle)
        self.phase.setText(text)
        self.phase.setVisible(bool(online and task))
        self.request.setText(f"{task['title']}  ·  “{task['request_text']}”" if task else '')
        self.request.setVisible(bool(task))
        if online and tone not in ('warn', 'bad'):
            notes.append('지금 조치할 것은 없습니다.')
        self.notice.setText('\n'.join(notes))
        self.cancel.setVisible(bool(task and task['can_cancel']))
        self.cancel.setEnabled(bool(online and task and task['can_cancel']))
        set_tone(self.banner, tone if tone in ('warn', 'bad') else 'plain')
        clear(self.steps)
        for step in task['steps'] if task else []:
            item = label(f"{STEP_MARKS[step['status']][0]}  {step['name']}", 'step')
            item.setProperty('state', step['status'])
            self.steps.addWidget(item, 1)

    def _update_devices(self, view, task, online):
        """장비 칸을 채운다. 이상이 있는 칸만 색이 켜진다."""
        robot, ai = (view['equipment']['robot'], view['equipment']['ai']) if view else ({}, {})
        held = robot.get('held_object_id')
        values = {
            'M0609': ROBOT.get(robot.get('state'), UNKNOWN) if robot.get('driver_connected')
            else ('연결 안 됨', 'bad'),
            'RG2': GRIPPER.get(robot.get('gripper_state'), UNKNOWN)
            if robot.get('gripper_connected') else ('연결 안 됨', 'bad'),
            '잡고 있는 물건': (OBJECTS.get(held, held), 'plain') if held else
            UNKNOWN if robot.get('gripper_state') == 'UNKNOWN' else ('없음', 'plain'),
            '카메라': UNKNOWN if ai.get('camera_ready') is None else
            ('준비됨', 'plain') if ai['camera_ready'] else ('사용 불가', 'bad'),
            'AI': AI.get(ai.get('state'), UNKNOWN),
            '풀이 검산': CHECKS.get(task['check_state'], UNKNOWN) if task else ('-', 'plain'),
            '기록 저장': ('저장 실패', 'bad') if view and (view['db_down'] or view['rejected'])
            else ('정상', 'plain')}
        for name, value in values.items():
            # 연결이 끊긴 원인은 위쪽 한 곳만 색으로 알린다. 모든 칸이 켜지면 원인을 찾기 어렵다.
            text, tone = value if online else (UNKNOWN[0], 'plain')
            show(self.values[name], (text, tone))
            if name in self.tiles:
                set_tone(self.tiles[name], tone if tone in ('warn', 'bad') else 'plain')


class EventsPage(QWidget):
    """작업 이력. 저장된 작업을 고르면 단계별 이력과 확인할 내용을 보여 준다."""

    def __init__(self, api):
        """작업 목록과 상세 이력을 좌우로 배치한다."""
        super().__init__()
        self.api, self.tasks, self.detail, self.selected = api, [], None, None
        self.problems_only = QCheckBox('실패·보류·취소만 보기')
        self.problems_only.toggled.connect(self.show_tasks)
        self.developer = QCheckBox('개발자 상세 보기')
        self.developer.toggled.connect(self.show_detail)
        refresh = QPushButton('새로고침')
        refresh.clicked.connect(self.refresh)
        self.error = label('', 'notice')
        self.error.hide()
        self.list = table(['요청 시각', '종류', '요청', '결과'], 2)
        self.list.itemSelectionChanged.connect(self.select)
        self.heading, self.summary = label('작업을 선택하세요', 'heading'), label('', 'muted')
        self.summary.setWordWrap(True)
        self.summary.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.guide = label('', 'notice')
        self.guide.setWordWrap(True)
        self.guide.hide()
        self.events = table(['시각', '상태', '내용', '코드', '단계 ID'], 2)
        split = QSplitter()
        split.addWidget(card(label('작업 목록', 'heading'), self.list))
        split.addWidget(card(self.heading, self.summary, self.guide, self.events))
        split.setSizes([500, 560])
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(16)
        layout.addLayout(side_by_side(label('작업 이력', 'title'), None, self.problems_only,
                                      self.developer, refresh))
        layout.addWidget(self.error)
        layout.addWidget(split, 1)

    def refresh(self):
        """저장된 작업 목록을 다시 불러온다. 화면을 열거나 기록이 바뀌면 호출한다."""
        self.api.get('tasks', self._got_tasks)

    def _got_tasks(self, tasks, error):
        """목록을 표시한다. 실패하면 이전 목록이 최신이 아닐 수 있음을 알린다."""
        self.error.setVisible(bool(error))
        self.error.setText(f'{error} · 아래 목록은 최신이 아닐 수 있습니다' if error else '')
        if not error:
            self.tasks = tasks
            self.show_tasks()

    def show_tasks(self):
        """선택한 조건의 작업만 표에 그리고, 보던 작업의 선택을 유지한다."""
        self.shown = [task for task in self.tasks if not self.problems_only.isChecked()
                      or task['phase'] in PROBLEM_PHASES]
        self.list.blockSignals(True)
        fill(self.list, [[
            local_time(task['requested_at'], '%m-%d %H:%M'), INTENTS.get(task['intent'], '-'),
            task['request_text'] or '-', PHASES.get(task['phase'], (task['phase'] or '-', 'plain'))]
            for task in self.shown])
        self.list.clearSelection()
        ids = [task['task_id'] for task in self.shown]
        if self.selected in ids:
            self.list.selectRow(ids.index(self.selected))
            self.load()
        self.list.blockSignals(False)

    def select(self):
        """목록에서 고른 작업의 상세 이력을 요청한다."""
        rows = self.list.selectionModel().selectedRows()
        if rows:
            self.selected = self.shown[rows[0].row()]['task_id']
            self.load()

    def load(self):
        """선택한 작업을 불러온다. 도중에 다른 작업을 골랐으면 늦은 응답을 버린다."""
        wanted = self.selected

        def got(detail, error):
            """응답이 지금 고른 작업의 것일 때만 표시한다."""
            if wanted == self.selected:
                self.detail = detail
                self.heading.setText(error or '')
                self.show_detail()
        self.api.get(f'tasks/{wanted}', got)

    def show_detail(self):
        """상세 이력을 그린다. 개발자 보기에서는 코드와 단계 ID도 보여 준다."""
        for column in (3, 4):
            self.events.setColumnHidden(column, not self.developer.isChecked())
        # 칸이 늘어나는 개발자 보기에서는 내용을 줄이지 않고 옆으로 넘겨 볼 수 있게 한다.
        self.events.horizontalHeader().setSectionResizeMode(
            2, QHeaderView.ResizeToContents if self.developer.isChecked() else QHeaderView.Stretch)
        task = self.detail
        if not task:
            self.summary.clear()
            self.guide.hide()
            self.events.setRowCount(0)
            return
        self.heading.setText(task['request_text'] or '요청 문장 없음')
        lines = [f"{MODES.get(task['mode'], '환경 미확인')} · "
                 f"{PHASES.get(task['phase'], (task['phase'] or '-',))[0]}"]
        if task['problem_text']:
            lines.append(f"판독: {task['problem_number']}번  {task['problem_text']} · 검산 "
                         f"{CHECKS.get(task['check_state'] or '', UNKNOWN)[0]}")
        if self.developer.isChecked():
            lines += [f"작업 {task['task_id']}", f"세션 {task['session_id'] or '-'}"]
        self.summary.setText('\n'.join(lines))
        # 문제가 생긴 뒤 취소로 끝난 작업도 원인을 볼 수 있게 이력에서 마지막 안내를 찾는다.
        guides = [event['guide'] for event in task['events'] if event['guide']]
        self.guide.setVisible(bool(guides))
        self.guide.setText(guides[-1] if guides else '')
        fill(self.events, [event_row(event) + [event['code'], event['step_id'][:13] or '-']
                           for event in task['events']])


class AccountsPage(QWidget):
    """학생 계정. 가입한 학생을 찾고, 비밀번호를 잊은 학생에게 임시 비밀번호를 만들어 준다."""

    def __init__(self, api):
        """찾기 칸과 계정 표를 배치한다."""
        super().__init__()
        self.api, self.accounts, self.shown = api, [], []
        self.search = QLineEdit(placeholderText='이름이나 아이디로 찾기')
        self.search.setFixedWidth(280)
        self.search.textChanged.connect(self.show_accounts)
        self.reset = QPushButton('임시 비밀번호 만들기')
        self.reset.clicked.connect(self.ask_reset)
        self.reset.setEnabled(False)
        self.count, self.error = label('', 'muted'), label('', 'notice')
        self.error.hide()
        self.list = table(['이름', '아이디', '가입한 때', '마지막 로그인'], 1)
        self.list.itemSelectionChanged.connect(self.select)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(12)
        layout.addLayout(side_by_side(label('학생 계정', 'title'), self.count, None, self.search,
                                      self.reset))
        layout.addWidget(self.error)
        layout.addWidget(card(self.list), 1)
        layout.addWidget(label('이 화면에서는 학생의 학습 기록을 볼 수 없습니다.', 'muted'))

    def refresh(self):
        """계정 목록을 다시 불러온다. 화면을 열 때 호출한다."""
        self.api.get('accounts', self._got)

    def _got(self, accounts, error):
        """목록을 표시한다. 실패하면 이유를 알리고 이전 목록을 남긴다."""
        self.error.setVisible(bool(error))
        self.error.setText(error or '')
        if not error:
            self.accounts = accounts
            self.show_accounts()

    def show_accounts(self):
        """찾는 말이 이름이나 아이디에 들어 있는 계정만 표시한다."""
        word = self.search.text().strip().casefold()
        self.shown = [row for row in self.accounts
                      if word in row['name'].casefold() or word in row['login_id']]
        self.count.setText(f'{len(self.shown)}명')
        self.list.clearSelection()
        fill(self.list, [[row['name'], row['login_id'],
                          local_time(row['created_at'], '%Y-%m-%d'),
                          local_time(row['last_login_at'], '%Y-%m-%d %H:%M')]
                         for row in self.shown])
        self.select()

    def select(self):
        """한 명을 골랐을 때만 임시 비밀번호 버튼을 켠다."""
        self.reset.setEnabled(bool(self.list.selectionModel().selectedRows()))

    def ask_reset(self):
        """누구의 비밀번호를 바꾸는지 확인한 뒤 임시 비밀번호를 요청한다."""
        account = self.shown[self.list.selectionModel().selectedRows()[0].row()]
        who = f"{account['name']}({account['login_id']})"
        if QMessageBox.question(self, '임시 비밀번호 만들기', f'{who} 학생의 지금 비밀번호는 '
                                '더 쓸 수 없게 되고, 로그인도 풀립니다. 계속할까요?') != QMessageBox.Yes:
            return

        def done(reply, error):
            """만든 비밀번호를 한 번만 보여 준다. 저장하지 않으므로 닫으면 다시 볼 수 없다."""
            if error:
                QMessageBox.warning(self, '만들지 못했습니다', error)
            else:
                QMessageBox.information(
                    self, '임시 비밀번호', f"{who}\n\n{reply['password']}\n\n지금만 볼 수 있습니다. "
                    '학생에게 알려 주고, 로그인한 뒤 새 비밀번호로 바꾸게 하세요.')
        self.api.post(f"accounts/{account['student_id']}/password", done)
