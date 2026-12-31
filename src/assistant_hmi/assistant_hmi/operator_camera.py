"""관리자 앱의 카메라 화면. 왼쪽에 D435i의 RGB 영상(로봇이 판을 찍으면 잠시 보드 판정), 오른쪽에 포인트클라우드와 로봇을 입체로 보여 준다.

로봇이 길을 계산하면 오른쪽에 그 과정과 피해 갈 물건, 지금 지나는 길이 나온다. 모드 2면 잡을 곳을 고르는 과정도 나온다. 지난 실행을 고르면 그때 찍은 사진과 움직임을 다시 본다.
입력은 백엔드의 camera와 motion 창구다. 보기만 하며, 화면이 열려 있을 때만 받는다.
"""
from datetime import datetime
from urllib.parse import urlencode

from PyQt5.QtCore import QElapsedTimer, Qt, QTimer
from PyQt5.QtGui import QPixmap
from PyQt5.QtWidgets import QComboBox, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QSlider, QVBoxLayout, QWidget

from .operator_board import BoardShow
from .operator_link import Latest
from .operator_scene import SceneView
from .operator_widgets import STEP_MARKS, choices, clear, gap_text, label, local_time, show, side_by_side

PICTURE_MS, MOMENT_MS = 100, 200     # 영상과 로봇 모습을 새로 요청하는 간격. 앞의 답이 늦으면 건너뛴다.
SPEEDS = (1, 4, 16)
SOURCES = {'RECORD': '모드 2 실기 중', 'MOCK': '가짜 로봇', 'ROS': '로봇 연결됨', 'CAMERA': '카메라만 연결됨 · 로봇 위치는 HOME으로 가정',
           'NONE': '연결된 로봇 없음'}


class CameraPage(QWidget):
    """RGB와 입체 화면을 나란히 보여 준다. 두 화면은 늘 같은 때의 것이다."""

    def __init__(self, api):
        """고르는 상자, 두 화면, 단계 줄, 재생 막대를 배치한다."""
        super().__init__()
        self.api, self.picture = api, QPixmap()
        self.at, self.length, self.playing, self.clock = 0.0, 0.0, False, QElapsedTimer()
        self.shown_photo = self.shown_cloud = ''
        self.camera = Latest(api.picture, self.got_camera)
        self.photo, self.cloud = Latest(api.picture, self.got_photo), Latest(api.picture, self.got_cloud)
        self.moments = Latest(api.get, self.got_moment)
        self.board = BoardShow(api, self.board_changed)

        self.runs = QComboBox()
        self.runs.setFixedWidth(330)
        self.runs.addItem('지금 (실시간)', '')
        self.runs.activated.connect(self.choose)
        self.state, self.when = label('', 'value'), label('', 'muted')
        self.rgb_note, self.scene_note = label('', 'muted'), label('', 'muted')
        self.screen = QLabel(objectName='camera', alignment=Qt.AlignCenter)
        self.screen.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.screen.setWordWrap(True)
        self.scene = SceneView()
        self.rgb_name, self.board_text = label('RGB', 'heading'), label('', 'value')
        self.board_text.setWordWrap(True)            # 설명이 길어도 왼쪽 칸이 넓어지지 않는다.
        self.board_text.hide()
        halves = QHBoxLayout()
        halves.setSpacing(12)
        for name, note, view in ((self.rgb_name, self.rgb_note, self.screen), (label('포인트클라우드 3D', 'heading'), self.scene_note, self.scene)):
            half = QVBoxLayout()
            half.setSpacing(8)
            half.addLayout(side_by_side(name, note, None))
            half.addWidget(view, 1)
            if view is self.screen:
                half.addWidget(self.board_text)
            halves.addLayout(half, 1)

        self.title, self.note, self.gap = label('', 'phase'), label('', 'muted'), label('', 'value')
        self.steps, self.shown_steps = QHBoxLayout(), None
        self.steps.setSpacing(4)
        self.play = QPushButton('재생')
        self.play.clicked.connect(self.toggle)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.sliderMoved.connect(self.jump)
        self.slider.sliderPressed.connect(self.pause)
        self.speed, speeds = choices(*(f'{speed}배' for speed in SPEEDS))
        self.bar = QWidget()
        bar = QHBoxLayout(self.bar)
        bar.setContentsMargins(0, 0, 0, 0)
        bar.setSpacing(14)
        bar.addWidget(self.play)
        bar.addWidget(self.slider, 1)
        bar.addLayout(speeds)
        self.bar.hide()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 14, 24, 16)
        layout.setSpacing(10)
        layout.addLayout(side_by_side(self.runs, self.state, None, self.when))
        layout.addLayout(halves, 1)
        layout.addLayout(side_by_side(self.title, self.note, None, self.gap))
        layout.addLayout(self.steps)
        layout.addWidget(self.bar)
        self.picture_timer, self.timer = QTimer(self), QTimer(self)
        self.picture_timer.setInterval(PICTURE_MS)
        self.picture_timer.timeout.connect(self.ask_picture)
        self.timer.setInterval(MOMENT_MS)
        self.timer.timeout.connect(self.tick)

    @property
    def run(self):
        """고른 실행의 번호를 반환한다. 비어 있으면 지금이다."""
        return self.runs.currentData()

    # 열고 닫기, 고르기 --------------------------------------------------------

    def showEvent(self, event):
        """화면을 열면 지난 것을 지우고 새로 받기 시작한다."""
        super().showEvent(event)
        self.wipe()
        self.api.get('motion/runs', self.got_runs)
        self.picture_timer.start()
        self.timer.start()
        self.refresh()

    def hideEvent(self, event):
        """다른 화면으로 옮기면 그만 받는다. 백엔드도 잠시 뒤 카메라 구독을 끝낸다."""
        super().hideEvent(event)
        self.picture_timer.stop()
        self.timer.stop()
        self.scene.follow_calc([])
        self.board.stop()

    def wipe(self):
        """보던 것을 바꿀 때 앞의 사진, 점, 계산을 모두 지운다."""
        self.picture, self.shown_photo, self.shown_cloud = QPixmap(), '', ''
        self.screen.clear()
        self.rgb_note.clear()
        self.scene.show_cloud(b'')
        self.scene.follow_calc([])
        self.board.stop()

    def got_runs(self, runs, error):
        """지난 실행 목록을 바꾼다. 고르고 있던 것은 그대로 둔다."""
        if error:
            return
        chosen = self.run
        self.runs.clear()
        self.runs.addItem('지금 (실시간)', '')
        for run in runs:
            what = ' '.join([*run['things'], run['result']])
            self.runs.addItem(f"{local_time(run['begin'], '%m-%d %H:%M')}  {what}", run['id'])
        self.runs.setCurrentIndex(max(0, self.runs.findData(chosen)))

    def choose(self):
        """고른 실행을 처음부터 보여 준다. 지금을 고르면 실시간으로 돌아간다."""
        self.at, self.playing = 0.0, bool(self.run)
        self.clock.start()
        self.wipe()
        self.refresh()

    def open_at(self, run, at):
        """로봇 동작 화면에서 고른 순간을 멈춘 채로 보여 준다."""
        if self.runs.findData(run) < 0:
            self.runs.addItem(run, run)
        self.runs.setCurrentIndex(self.runs.findData(run))
        self.at, self.playing = at, False
        self.wipe()
        self.refresh()

    def toggle(self):
        """재생하거나 멈춘다. 끝까지 봤으면 처음부터 다시 재생한다."""
        self.playing = not self.playing
        if self.playing and self.at >= self.length:
            self.at = 0.0
        self.clock.start()
        self.refresh()

    def pause(self):
        """막대를 잡으면 재생을 멈춘다."""
        self.playing = False
        self.play.setText('재생')

    def jump(self, value):
        """막대를 옮긴 곳의 모습을 보여 준다."""
        self.at = value / 10
        self.refresh()

    # 요청 ------------------------------------------------------------------

    def tick(self):
        """지금 모습을 새로 받거나, 재생 중이면 흐른 시간만큼 앞으로 간다."""
        if self.run and not self.playing:
            return
        if self.run:
            self.at += self.clock.restart() / 1000 * SPEEDS[self.speed.checkedId()]
            if self.at >= self.length > 0:
                self.at, self.playing = self.length, False
        self.refresh()

    def path(self):
        """보고 있는 순간의 요청 경로를 반환한다."""
        chosen = {'run': self.run, 'at': round(self.at, 2)} if self.run else {'cloud': 1}
        return f"motion/view?{urlencode({'data': 'gap', **chosen})}"

    def refresh(self):
        """보고 있는 순간을 요청한다."""
        self.moments.ask(self.path())

    def ask_picture(self):
        """실시간이면 카메라의 새 영상을 요청한다."""
        if not self.run:
            self.camera.ask('camera')

    # 받은 것 그리기 -----------------------------------------------------------

    def got_camera(self, _, data, error):
        """실시간 영상을 그린다. 끊기면 마지막 영상을 지워 지금 모습으로 잘못 보지 않게 한다."""
        if self.board.now():                       # 판정을 다 보인 뒤 영상으로 돌아온다.
            return
        if self.run or not error and self.draw_picture(data, f'실시간 · {datetime.now():%H:%M:%S}'):
            if not self.run:
                self.shown_photo = ''
            return
        if not self.shown_photo:                   # 모드 2가 찍은 사진이 있으면 그것을 대신 보인다.
            self.picture = QPixmap()
            self.screen.setText(error or '영상을 읽을 수 없습니다')
            show(self.rgb_note, ('영상 없음', 'warn'))

    def got_photo(self, path, data, error):
        """그때 찍은 사진을 그린다."""
        if not error and self.shown_photo and not self.board.now():
            self.draw_picture(data, f'그때 찍은 사진 · {self.photo_at}')

    def board_changed(self):
        """왼쪽 화면을 보드 판정의 지금 단계로 바꾼다. 끝났으면 영상을 다시 받을 때까지 비워 둔다."""
        shown = self.board.now()
        self.rgb_name.setText(f'보드 판정 · {shown[1]}' if shown else 'RGB')
        self.board_text.setVisible(bool(shown))
        self.picture = shown[0] if shown else QPixmap()
        if shown:
            show(self.board_text, (shown[2], shown[3]))
            self.fit()
        else:
            self.shown_photo = ''
            self.screen.clear()
        self.rgb_note.clear()

    def draw_picture(self, data, note):
        """영상을 바꾼다. 읽을 수 없는 영상이면 False를 반환한다."""
        picture = QPixmap()
        if not picture.loadFromData(data):
            return False
        self.picture = picture
        show(self.rgb_note, (note, ''))
        self.fit()
        return True

    def got_cloud(self, path, data, error):
        """점들을 바꾼다. 받지 못했으면 옛 점을 남기지 않는다."""
        if self.shown_cloud:
            self.scene.show_cloud(b'' if error else data)

    def got_moment(self, path, moment, error):
        """받은 모습을 그린다. 기다리는 동안 다른 실행을 골랐으면 버린다."""
        if ('run=' in path) != bool(self.run) or self.run and urlencode({'run': self.run}) not in path:
            return self.refresh()
        self.bar.setVisible(bool(self.run))
        self.play.setText('멈춤' if self.playing else '재생')
        if not error and not self.run:
            self.board.follow(moment.get('board'))
        if error or moment['source'] == 'NONE':
            self.wipe_scene(error or '연결된 로봇과 카메라가 없습니다. 위에서 지난 실행을 골라 볼 수 있습니다.')
            return
        show(self.state, (SOURCES[moment['source']] if moment['live'] else '다시 보기', ''))
        self.when.setText(local_time(moment['clock'], '%Y-%m-%d %H:%M:%S'))
        self.scene.show_moment(moment)
        for number in self.scene.follow_calc(moment['calc']):
            self.api.get(f'motion/calc/{number}', lambda item, error, number=number: error or self.scene.calc.add(number, item))
        self.follow_files(moment)
        show(self.title, (moment['title'], moment['tone']))
        self.note.setText(moment['note'] or '')
        show(self.gap, gap_text(moment['gap'], '계획한 길과의 차이  '))
        self.show_steps(moment['steps'])
        if self.run:
            self.length = moment['length']
            self.slider.setRange(0, int(self.length * 10))
            if not self.slider.isSliderDown():
                self.slider.setValue(int(self.at * 10))

    def wipe_scene(self, text):
        """보일 로봇이 없을 때 오른쪽과 아래의 옛 내용을 지운다."""
        show(self.state, (SOURCES['NONE'], 'warn'))
        self.shown_cloud = ''
        self.scene.show_cloud(b'')
        self.scene.follow_calc([])
        self.scene.show_moment({'joints': None, 'empty': text})
        for target in (self.title, self.note, self.gap, self.when, self.scene_note):
            show(target, ('', ''))
        self.show_steps([])

    def follow_files(self, moment):
        """사진이나 점이 바뀌었을 때만 새로 받는다. 없어졌으면 화면에서도 지운다."""
        where = urlencode({'run': moment['id'], 'at': round(moment['at'], 2)}) if moment['source'] == 'RECORD' else ''
        if moment['cloud'] != self.shown_cloud:
            self.shown_cloud = moment['cloud']
            self.cloud.ask(f'motion/cloud?{where}') if self.shown_cloud else self.scene.show_cloud(b'')
        self.scene_note.setText('' if self.shown_cloud else '아직 찍은 깊이가 없음')
        live_picture = not self.run and self.rgb_note.text().startswith('실시간')
        if moment['photo'] != self.shown_photo and not live_picture:
            self.shown_photo = moment['photo']
            self.photo_at = local_time(moment['photo_at'])
            if self.shown_photo:
                self.photo.ask(f'motion/photo?{where}')
            elif self.run:
                self.picture = QPixmap()
                self.screen.setText('아직 찍은 사진이 없습니다')
                self.rgb_note.clear()

    def show_steps(self, steps):
        """지금 계획의 단계를 한 줄로 그린다. 많으면 지금 단계 둘레만 보인다."""
        now = next((number for number, (_, state) in enumerate(steps) if state in ('ACTIVE', 'STOPPED')), len(steps) - 1)
        first = max(0, min(now - 3, len(steps) - 7))
        steps = steps[first:first + 7]
        if steps == self.shown_steps:
            return
        self.shown_steps = steps
        clear(self.steps)
        for name, state in steps:
            row = label(f'{STEP_MARKS[state][0]}  {name}', 'step')
            row.setProperty('state', state)
            row.setProperty('small', True)
            self.steps.addWidget(row, 1)

    def resizeEvent(self, event):
        """창 크기가 바뀌면 영상도 맞춘다."""
        super().resizeEvent(event)
        self.fit()

    def fit(self):
        """가로세로 비율을 지켜 자리에 맞게 그린다."""
        if not self.picture.isNull():
            self.screen.setPixmap(self.picture.scaled(self.screen.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))
