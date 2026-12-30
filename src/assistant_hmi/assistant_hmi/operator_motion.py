"""관리자 앱의 로봇 동작 화면. 토크 같은 로봇의 값을 실시간으로 보고, 기간과 데이터 이름으로 지난 값을 찾는다.

입력은 백엔드의 motion 창구다. 보기만 하며 로봇에 명령하지 않는다. 화면이 열려 있을 때만 받는다.
"""
from datetime import datetime, timedelta
from urllib.parse import urlencode

from PyQt5.QtCore import QDateTime, QTimer
from PyQt5.QtWidgets import QComboBox, QDateTimeEdit, QFrame, QGridLayout, QPushButton, QVBoxLayout, QWidget

from .motion_log import KINDS
from .operator_link import Latest
from .operator_plot import Plot
from .operator_widgets import card, fill, gap_text, label, local_time, show, side_by_side, table

NOW_MS, SEARCH_MS = 300, 1000      # 지금 값과, 실시간으로 볼 때 그래프와 표를 새로 받는 간격
FOLLOW_ROWS = 60                   # 실시간으로 볼 때 표에 적는 줄 수. 많으면 화면이 버벅인다.
TILES = ('하는 일', '계획한 길과의 차이', '그리퍼 폭', '가장 큰 관절 토크', '손끝 힘')
SPANS = (('1분', timedelta(minutes=1)), ('10분', timedelta(minutes=10)), ('오늘', None), ('7일', timedelta(days=7)))


class MotionPage(QWidget):
    """위에는 지금 값, 아래에는 고른 기간과 데이터의 그래프와 표를 보여 준다."""

    def __init__(self, api, on_open):
        """값 칸, 거르는 칸, 그래프, 표를 배치한다. on_open은 고른 줄의 (실행, 시각)으로 모습을 여는 함수다."""
        super().__init__()
        self.on_open, self.rows = on_open, []
        self.now, self.found = Latest(api.get, self.got_now), Latest(api.get, self.got_found)
        self.tiles, tiles = {}, QGridLayout()
        tiles.setSpacing(10)
        for column, name in enumerate(TILES):
            self.tiles[name], tile = label('-', 'value'), QFrame(objectName='tile')
            box = QVBoxLayout(tile)
            box.setContentsMargins(14, 10, 14, 10)
            box.addWidget(label(name, 'muted'))
            box.addWidget(self.tiles[name])
            tiles.addWidget(tile, 0, column)
            tiles.setColumnStretch(column, 1)

        self.data = QComboBox()
        for code, kind in KINDS.items():
            self.data.addItem(f'{kind.name} ({kind.unit})', code)
        self.data.addItem('판단과 단계', 'events')
        self.data.activated.connect(self.search)
        self.begin, self.end = QDateTimeEdit(), QDateTimeEdit()
        for box in (self.begin, self.end):
            box.setDisplayFormat('yyyy-MM-dd HH:mm:ss')
            box.setCalendarPopup(True)
            box.editingFinished.connect(self.search)
        self.follow = QPushButton('실시간', checkable=True, checked=True)
        self.follow.setToolTip('고른 길이의 기간을 지금까지로 계속 옮기며 새로 받습니다.')
        self.follow.toggled.connect(self.follow_now)
        quick = []
        for name, span in SPANS:
            button = QPushButton(name)
            button.clicked.connect(lambda _, span=span: self.recent(span))
            quick.append(button)
        self.count = label('', 'muted')
        self.count.setWordWrap(True)
        self.peak, self.plot = label('', 'value'), Plot()
        self.peak.setWordWrap(True)
        self.graph = card(self.peak, self.plot)
        self.graph.setFixedHeight(290)
        self.table = table(['시각', '하던 단계', '값'], 2)
        self.table.cellDoubleClicked.connect(self.open_row)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 16, 24, 16)
        layout.setSpacing(10)
        layout.addLayout(tiles)
        layout.addLayout(side_by_side(self.data, self.follow, *quick, self.begin, label('~'), self.end, None))
        layout.addWidget(self.graph)
        layout.addWidget(self.count)
        layout.addWidget(card(self.table), 1)
        self.now_timer, self.timer = QTimer(self), QTimer(self)
        self.now_timer.setInterval(NOW_MS)
        self.now_timer.timeout.connect(self.ask_now)
        self.timer.setInterval(SEARCH_MS)
        self.timer.timeout.connect(self.search)
        self.set_period(timedelta(minutes=1))
        self.follow_now(True)

    def showEvent(self, event):
        """화면을 열면 받기 시작한다."""
        super().showEvent(event)
        self.now_timer.start()
        self.ask_now()
        self.follow_now(self.follow.isChecked())
        self.search()

    def hideEvent(self, event):
        """다른 화면으로 옮기면 그만 받는다."""
        super().hideEvent(event)
        self.now_timer.stop()
        self.timer.stop()

    def ask_now(self):
        """지금 값을 요청한다."""
        self.now.ask('motion/view?data=gap')

    def got_now(self, _, moment, error):
        """지금 값을 칸에 적는다. 연결이 없으면 옛 값을 남기지 않는다."""
        if error or moment['source'] in ('NONE', 'CAMERA'):
            moment = {'title': '연결된 로봇 없음', 'tone': 'warn', 'gap': None, 'width': None, 'values': {}, 'ages': {}}
        torque, force = moment['values'].get('joint_torque'), moment['values'].get('force')

        def old(kind):
            """값이 1초 넘게 지난 것이면 그만큼을 적는다. 움직이는 동안에는 드라이버가 토크를 드물게 답한다."""
            return f" ({moment['ages'][kind]:.0f}초 전)" if moment['ages'].get(kind, 0) >= 1 else ''
        axis = max(range(6), key=lambda number: abs(torque[number])) if torque else None
        width = moment['width']
        for name, value in zip(TILES, (
                (moment['title'], moment['tone']), gap_text(moment['gap']), ('-' if width is None else f'{width:.0f} mm', ''),
                ('-' if axis is None else f"J{axis + 1}  {torque[axis]:.1f} Nm{old('joint_torque')}", ''),
                (f"{sum(one * one for one in force) ** .5:.1f} N{old('force')}" if force else '-', ''))):
            show(self.tiles[name], value)

    def follow_now(self, on):
        """실시간이면 기간을 잠그고 되풀이해 받는다."""
        self.begin.setEnabled(not on)
        self.end.setEnabled(not on)
        self.timer.start() if on and self.isVisible() else self.timer.stop()

    def set_period(self, span):
        """기간을 지금까지의 span으로 바꾼다. span이 없으면 오늘 0시부터다."""
        now = datetime.now()
        self.span = span or now - now.replace(hour=0, minute=0, second=0, microsecond=0)
        self.begin.setDateTime(QDateTime(now - self.span))
        self.end.setDateTime(QDateTime(now + timedelta(seconds=1)))

    def recent(self, span):
        """기간 버튼을 누르면 바꾸고 바로 찾는다. 긴 기간은 한 번만 찾는다."""
        self.follow.setChecked(span is not None and span < timedelta(hours=1))
        self.set_period(span)
        self.search()

    def search(self):
        """지금 조건으로 찾는다."""
        if self.follow.isChecked():
            self.set_period(self.span)
        self.found.ask('motion/log?' + urlencode({'data': self.data.currentData(), **{
            name: box.dateTime().toPyDateTime().astimezone().isoformat() for name, box in (('begin', self.begin), ('end', self.end))}}))

    def got_found(self, path, found, error):
        """찾은 값을 그래프와 표로 그린다. 그사이 다른 데이터를 골랐으면 버린다."""
        data = self.data.currentData()
        if urlencode({'data': data}) + '&' not in path + '&':
            return
        found = found or {'count': 0, 'rows': [], 'peaks': [], 'chart': None}
        kind, live = KINDS.get(data), self.follow.isChecked()
        self.rows = found['rows'][:FOLLOW_ROWS] if live else found['rows']
        self.graph.setVisible(kind is not None)
        more = f' · 최신 {len(self.rows)}개만 표에 적음' if found['count'] > len(self.rows) else ''
        self.count.setText(error or (
            f"{found['count']:,}개{more} · 줄을 두 번 누르면 카메라 화면에서 그때 모습을 봅니다" if self.rows else
            '이 기간에는 값이 없습니다. 토크와 단계는 모드 2 실기에서 나옵니다. 지난 기록은 ‘오늘’이나 ‘7일’을 누르세요.'))
        if kind:
            peak = max(found['peaks'], key=lambda one: abs(one['value']), default=None)
            self.peak.setText('' if peak is None else
                              f"가장 큰 값  {peak['name']} {peak['value']:g} {kind.unit} · "
                              f"{local_time(peak['at'], '%m-%d %H:%M:%S')} · {peak['stage'] or '단계 없음'}")
            now = self.end.dateTime().toMSecsSinceEpoch() / 1000
            self.plot.show_values(found['chart'], kind.axes, kind.unit,
                                  (now - self.span.total_seconds(), now) if live else None)
        self.table.setHorizontalHeaderLabels(['시각', '하던 단계' if kind else '무슨 일', '값' if kind else '내용'])
        fill(self.table, [[local_time(row['at'], '%m-%d %H:%M:%S.%f')[:-5],
                           row['stage'] or '-' if kind else (row['stage'], row['tone']),
                           '    '.join(f'{name} {value:g}' for name, value in zip(kind.axes, row['values'])) if kind
                           else row['note'] or '-'] for row in self.rows])

    def open_row(self, number, _):
        """고른 줄의 순간을 카메라 화면에서 연다. 기록이 없는 로봇의 값은 열 수 없다."""
        if self.rows[number]['session']:
            self.on_open(self.rows[number]['session'], self.rows[number]['t'])
