"""관리자 앱의 세 화면(운영 현황, 작업 이력, 학생 계정)을 그린다.

입력은 백엔드가 보낸 상태와 조회 결과다. 로봇에 직접 명령하지 않으며, 요청은 Api로만 보낸다.
"""
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (QCheckBox, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLineEdit,
                             QMessageBox, QPushButton, QSplitter, QVBoxLayout, QWidget)

from .operator_widgets import (AI, AI_PARTS, CHECKS, GRIPPER, INTENTS, MODES, OBJECTS, PHASES,
                               PROBLEM_PHASES, ROBOT, STEP_MARKS, UNKNOWN, VERDICTS, ChatView, card, clear,
                               event_row, fill, label, local_time, show, side_by_side, table)
from .path_block import NO_PATH


def set_tone(frame, tone):
    """상자의 바탕색을 정상, 확인, 이상 중 하나로 바꾼다."""
    if frame.property('tone') != tone:
        frame.setProperty('tone', tone)
        for widget in (frame, *frame.findChildren(QWidget)):
            widget.style().unpolish(widget)
            widget.style().polish(widget)


class RecoveryPanel(QFrame):
    """멈춘 작업의 복구. 실행 조건과 안내 바로 아래에 버튼 하나를 둔다."""

    def __init__(self, on_recover):
        """조건 칸, 안내, 실행 버튼, 진행을 배치한다."""
        super().__init__(objectName='card')
        self.title, self.received = label('', 'heading'), label('', 'muted')
        self.grid, self.steps = QGridLayout(), QHBoxLayout()
        self.grid.setHorizontalSpacing(28)
        self.warning, self.blocked = label('', 'notice'), label('')
        self.go = QPushButton('안전 확인 후 복구 실행 · 그리퍼 열기 → 홈 복귀', objectName='recover')
        self.go.clicked.connect(on_recover)
        for text in (self.warning, self.blocked):
            text.setWordWrap(True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 18, 24, 18)
        layout.setSpacing(12)
        layout.addLayout(side_by_side(self.title, None, self.received))
        layout.addLayout(self.grid)
        layout.addWidget(self.warning)
        layout.addLayout(side_by_side(self.go, None))
        layout.addWidget(self.blocked)
        layout.addLayout(self.steps)

    def update_view(self, recovery, online):
        """받은 조건과 진행을 표시한다. 실행할 수 없으면 확인되지 않은 조건을 버튼 옆에 적는다."""
        self.setVisible(bool(recovery))
        if not recovery:
            return
        done, running = recovery['done'], recovery['running']
        self.title.setText('복구 완료 · 새 요청 가능' if done else '복구하는 중' if running else '로봇 복구')
        self.received.setText(f"장비 상태 마지막 수신 {local_time(recovery['robot_at'], '%H:%M:%S')}"
                              if recovery['robot_at'] else '장비 상태 수신 없음')
        clear(self.grid)
        for column, row in enumerate(recovery['conditions']):
            value = label(row['value'], 'value')
            show(value, (row['value'], 'plain' if row['ok'] or running else 'bad'))
            self.grid.addWidget(label(row['name'], 'muted'), 0, column)
            self.grid.addWidget(value, 1, column)
        self.warning.setText(recovery['warning'])
        ready = online and recovery['ready']
        missing = [f"{row['name']}({row['value']})" for row in recovery['conditions'] if not row['ok']]
        self.go.setEnabled(bool(ready))
        self.blocked.setText('백엔드와 연결되지 않아 실행할 수 없습니다.' if not online else
                             '먼저 확인할 것: ' + ', '.join(missing))
        for widget, shown in ((self.warning, not done), (self.go, not done and not running),
                              (self.blocked, not (done or running or ready))):
            widget.setVisible(bool(shown))
        clear(self.steps)
        for step in recovery['steps'] if done or running else []:
            item = label(f"{STEP_MARKS[step['status']][0]}  {step['name']}", 'step')
            item.setProperty('state', step['status'])
            self.steps.addWidget(item, 1)


class StatusPage(QWidget):
    """운영 현황. 위에서부터 지금 할 일, 장비 상태, 판독과 최근 이력을 보여 준다."""

    def __init__(self, on_cancel, on_recover):
        """화면 요소를 배치하고 취소와 복구 버튼을 연결한다."""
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
        self.parts, self.part_values = QFrame(objectName='tile'), {}    # AI 기능별 상태. 팀과 연결했을 때만 보인다.
        parts = QHBoxLayout(self.parts)
        parts.setContentsMargins(14, 10, 14, 10)
        parts.setSpacing(18)
        for name, text in AI_PARTS.items():
            self.part_values[name] = label('', 'value')
            parts.addLayout(side_by_side(label(text, 'muted'), self.part_values[name], None), 1)
        tiles.addWidget(self.parts, 1, 0, 1, 6)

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
        self.chat = ChatView()
        bottom = QHBoxLayout()
        bottom.setSpacing(12)
        bottom.addWidget(self.reading, 2)
        bottom.addWidget(card(side_by_side(label('대화와 진행', 'heading'), None, self.ids),
                              self.chat), 3)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(12)
        self.recovery = RecoveryPanel(on_recover)
        layout.addWidget(self.banner)
        layout.addWidget(self.recovery)
        layout.addLayout(tiles)
        layout.addLayout(bottom, 1)

    def update_view(self, view, online):
        """받은 상태를 표시한다. 연결이 끊겼으면 장비 상태를 정상으로 보이지 않게 한다."""
        task = view and view['task']
        self._update_banner(view, task, online)
        self._update_devices(view, task, online)
        self.recovery.update_view(task and task['recovery'], online)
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
        self.chat.update_lines(view['log'] if view else [])

    def _update_banner(self, view, task, online):
        """지금 무엇을 하는지와 관리자가 할 일을 맨 위에 적고, 조치가 필요할 때만 색을 켠다."""
        notes = []
        if task:
            if task['phase'] == 'CANCELING' or task['stage'] == 'WAIT_ROBOT_READY':
                notes.append(task['waiting'])
            if task['question']:
                notes.append(f"학생에게 물은 말: {task['question']}")
            if task['source']:
                notes.append(f"원인: {task['source']} ({task['code']}) {task['detail']}")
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
        if task and task['phase'] == 'WAITING_USER' and task['stage'] == 'WAIT_ROBOT_READY':
            idle = '현장 안전 확인을 기다리는 중'
        recovery = task and task['recovery']
        if recovery and recovery['done']:
            idle, text, tone = '복구 완료 · 새 요청 가능', '중단된 작업은 실패로 기록', 'plain'
            notes = [f"멈춘 원인: {task['source']} ({task['code']}) {task['detail']}"]
        elif recovery and recovery['running']:
            idle = '로봇을 복구하는 중'
        if online and task and task['no_path'] and task['phase'] == 'FAILED':
            idle = NO_PATH
        if online and task and task['code'] == 'NOT_IMPLEMENTED':
            idle, tone = '아직 없는 기능입니다', 'plain'
            notes = [f"{task['detail']} 고장이 아닙니다.".strip()]
        waiting = view['equipment']['robot'].get('detail', '') if view else ''
        if online and 'Enter' in waiting:    # 로봇 서버는 움직이기 전마다 로봇 PC에서 확인을 받는다.
            idle, tone = '로봇 PC의 확인을 기다리는 중', 'warn'
            notes.append(f'할 일: {waiting}')
        # 작업이 끝난 뒤에도 로봇이 잠겨 있으면 그것이 지금 할 일이다.
        if online and manual['gate'] == 'MANAGER_OFFLINE':
            idle, tone = '작업 관리자 연결 안 됨', 'bad'
            notes = ['할 일: 작업 관리자가 켜져 있는지 확인하세요. 아래 작업은 마지막으로 받은 내용입니다.']
        elif online and manual['gate'] and not (task and (
                task['can_cancel'] or task['phase'] == 'BLOCKED')):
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
            'AI': ai_tile(ai),
            '풀이 검산': CHECKS.get(task['check_state'], UNKNOWN) if task else ('-', 'plain'),
            '기록 저장': ('저장 실패', 'bad') if view and (view['db_down'] or view['rejected'])
            else ('정상', 'plain')}
        self.values['M0609'].setToolTip(view['equipment']['robot'].get('detail', '') if view else '')
        self.parts.setVisible(bool(online and ai.get('parts')))
        for name, part in ai.get('parts', {}).items():
            # 켜지 않은 기능은 고장이 아닐 수 있어 색을 켜지 않는다.
            show(self.part_values[name], ('꺼짐', 'plain') if part['state'] == 'OFFLINE'
                 else AI.get(part['state'], (part['state'], 'plain')))
            self.part_values[name].setToolTip(' '.join(filter(None, (part['code'], part['detail']))))
        for name, value in values.items():
            # 연결이 끊긴 원인은 위쪽 한 곳만 색으로 알린다. 모든 칸이 켜지면 원인을 찾기 어렵다.
            text, tone = value if online else (UNKNOWN[0], 'plain')
            show(self.values[name], (text, tone))
            if name in self.tiles:
                set_tone(self.tiles[name], tone if tone in ('warn', 'bad') else 'plain')


def ai_tile(ai):
    """AI 칸에 보일 (글자, 색)을 반환한다. 이상, 준비 중, 일하는 중 순서로 하나를 고른다.

    모의 실행은 상태가 하나뿐이라 그대로 보인다. 켜지 않은 기능은 고장이 아닐 수 있어 세지 않는다.
    """
    if not ai.get('parts'):
        return AI.get(ai.get('state'), UNKNOWN)
    # '채점 중'처럼 일하는 중인 말에는 무슨 기능인지 이미 들어 있어 이름을 붙이지 않는다.
    working = {state: text for state, (text, tone) in AI.items() if tone == 'info'}
    states = [(working.get(part['state']) or f"{AI_PARTS[name]} {AI.get(part['state'], (part['state'],))[0]}", AI.get(part['state'], ('', 'info'))[1])
              for name, part in ai['parts'].items() if part['state'] != 'OFFLINE']
    for tone in ('bad', 'warn', 'info'):
        if found := [text for text, color in states if color == tone]:
            return found[0], tone
    return '대기', 'good'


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
        if task['completed_ids'] or task['unresolved_ids']:
            lines.append(' · '.join(f"{OBJECTS.get(item, item)} {result}" for result, items in (
                ('완료', task['completed_ids']), ('미확인', task['unresolved_ids'])) for item in items or ()))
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
