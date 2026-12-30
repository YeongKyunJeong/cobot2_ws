"""관리자 앱의 카메라 화면. 화면을 열어 둔 동안에만 D435i의 컬러 영상을 받아 보여 준다."""
from datetime import datetime

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtGui import QPixmap
from PyQt5.QtWidgets import QLabel, QSizePolicy, QVBoxLayout, QWidget

from .operator_widgets import label, show, side_by_side

INTERVAL_MS = 100    # 다음 영상을 요청하는 간격. 앞의 답이 늦으면 건너뛴다.


class CameraPage(QWidget):
    """카메라 영상 하나와 마지막으로 받은 시각을 보여 준다."""

    def __init__(self, api):
        """영상 자리와 요청 타이머를 준비한다."""
        super().__init__()
        self.api, self.picture, self.waiting = api, QPixmap(), False
        self.state, self.received = label('', 'heading'), label('', 'muted')
        self.screen = QLabel(objectName='camera', alignment=Qt.AlignCenter)
        self.screen.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(12)
        layout.addLayout(side_by_side(self.state, None, self.received))
        layout.addWidget(self.screen, 1)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)

    def showEvent(self, event):
        """화면을 열면 영상을 받기 시작한다."""
        self.picture = QPixmap()
        self.received.clear()
        self.screen.clear()
        show(self.state, ('카메라에 연결하는 중', 'plain'))
        self.timer.start(INTERVAL_MS)
        super().showEvent(event)

    def hideEvent(self, event):
        """다른 화면으로 옮기면 그만 받는다. 백엔드도 잠시 뒤 카메라 구독을 끝낸다."""
        self.timer.stop()
        super().hideEvent(event)

    def refresh(self):
        """새 영상을 요청한다."""
        if not self.waiting:
            self.waiting = True
            self.api.picture('camera', self.receive)

    def receive(self, data, error):
        """받은 영상을 그린다. 끊기면 마지막 영상을 지워 지금 모습으로 잘못 보지 않게 한다."""
        self.waiting = False
        picture = QPixmap()
        if error or not picture.loadFromData(data):
            self.picture = QPixmap()
            self.screen.setText(error or '영상을 읽을 수 없습니다')
            return show(self.state, ('영상 없음', 'warn'))
        self.picture = picture
        show(self.state, ('D435i 컬러 영상', 'plain'))
        self.received.setText(f'마지막 수신 {datetime.now():%H:%M:%S}')
        self.fit()

    def resizeEvent(self, event):
        """창 크기가 바뀌면 영상도 맞춘다."""
        super().resizeEvent(event)
        self.fit()

    def fit(self):
        """가로세로 비율을 지켜 자리에 맞게 그린다."""
        if not self.picture.isNull():
            self.screen.setPixmap(self.picture.scaled(
                self.screen.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))
