"""카메라의 색상 영상과 모델이 찾은 물건을 창으로 보여 준다. 보기만 하며 저장이나 로봇 제어는 하지 않는다."""
import os
import sys
import threading
import time

import numpy as np
from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtGui import QImage, QPixmap
from PyQt5.QtWidgets import QApplication, QCheckBox, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from .record import load_config
from .segment import MODEL, Segmenter, draw, tell



class Finder(threading.Thread):
    """가장 새 사진에서 물건을 찾는 일을 화면과 따로 한다. 느려도 영상이 끊기지 않는다."""

    def __init__(self):
        """모델을 불러올 준비를 한다."""
        super().__init__(daemon=True)
        self.image, self.objects, self.ready, self.running = None, [], threading.Event(), True

    def run(self):
        """새 사진이 올 때마다 물건을 찾는다."""
        model = Segmenter()
        while self.running:
            if self.ready.wait(0.2):
                self.ready.clear()
                self.objects = model.find(self.image)

    def give(self, image):
        """새 사진을 건넨다. 앞의 일이 안 끝났으면 가장 새 사진만 남는다."""
        self.image = image
        self.ready.set()


class Viewer(QWidget):
    """실시간 영상과 초당 장수를 보여 주는 창. 영상이 끊기면 붉은 글씨로 알린다."""

    def __init__(self, node, topic):
        """영상을 구독하고 화면을 만든다. 밀린 영상은 건너뛰고 가장 새것만 보인다."""
        from rclpy.qos import QoSProfile, ReliabilityPolicy
        from sensor_msgs.msg import Image
        super().__init__()
        self.node, self.message, self.pixmap, self.last, self.times = node, None, None, 0.0, []
        self.picture, self.status = QLabel(alignment=Qt.AlignCenter), QLabel('영상을 기다리는 중')
        self.picture.setMinimumSize(480, 270)
        self.picture.setStyleSheet('background: #111')
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 6)
        layout.addWidget(self.picture, 1)
        self.show_objects = QCheckBox('물건 표시', checked=MODEL.exists(), enabled=MODEL.exists())
        self.finder = Finder() if MODEL.exists() else None
        if self.finder:
            self.finder.start()
        bottom = QHBoxLayout()
        bottom.setContentsMargins(10, 0, 10, 0)
        bottom.addWidget(self.status, 1)
        bottom.addWidget(self.show_objects)
        layout.addLayout(bottom)
        self.setWindowTitle('D435i 카메라')
        self.setGeometry(964, 60, 950, 455)                          # 화면 오른쪽 위. 그 아래에 계산 과정 창(watch.rviz)이 온다.
        node.create_subscription(Image, topic, self.keep,
                                 QoSProfile(depth=1, reliability=ReliabilityPolicy.BEST_EFFORT))
        self.timer = QTimer(self, interval=15, timeout=self.tick)
        self.timer.start()

    def keep(self, message):
        """새 영상을 받아 둔다."""
        self.message = message

    def tick(self):
        """새 영상이 있으면 그리고, 끊겼는지 확인한다."""
        import rclpy
        rclpy.spin_once(self.node, timeout_sec=0)
        now = time.time()
        if self.message is not None:
            message, self.message = self.message, None
            image = np.frombuffer(message.data, np.uint8).reshape(message.height, message.step)
            image = image[:, :message.width * 3].reshape(message.height, message.width, 3)
            if message.encoding == 'rgb8':
                image = image[:, :, ::-1]
            found = ''
            if self.show_objects.isChecked():
                self.finder.give(image)
                objects = [item for item in self.finder.objects if item.mask.shape == image.shape[:2]]
                image, found = draw(image, objects), f' · 찾은 물건: {tell(objects)}'
            data = np.ascontiguousarray(image)
            self.pixmap = QPixmap.fromImage(QImage(data.tobytes(), message.width, message.height, message.width * 3,
                                                   QImage.Format_BGR888))
            self.last = now
            self.times = [*[old for old in self.times if now - old < 1], now]
            self.draw()
            self.status.setStyleSheet('')
            self.status.setText(f'{message.width}×{message.height} · 초당 {len(self.times)}장{found}')
        elif self.last and now - self.last > 1.5:
            self.status.setStyleSheet('color: #c62828; font-weight: bold')
            self.status.setText(f'영상이 {now - self.last:.0f}초째 멈춰 있습니다. 카메라 USB를 확인하세요')

    def draw(self):
        """창 크기에 맞춰 비율을 지켜 그린다."""
        if self.pixmap is not None:
            self.picture.setPixmap(self.pixmap.scaled(self.picture.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def resizeEvent(self, event):
        """창 크기가 바뀌면 다시 그린다."""
        super().resizeEvent(event)
        self.draw()


def main():
    """창을 띄운다. 창을 닫거나 촬영 프로그램이 끝내면 꺼진다."""
    import rclpy
    rclpy.init()
    node = rclpy.create_node('grasp_viewer')
    os.environ.setdefault('QT_QPA_PLATFORM', 'xcb')                  # Wayland에서는 창이 뜰 자리를 정할 수 없다.
    app = QApplication(sys.argv[:1])
    window = Viewer(node, load_config()['topics']['color'])
    window.show()
    from rclpy.executors import ExternalShutdownException
    sys.excepthook = lambda kind, error, trace: app.quit() if issubclass(
        kind, (KeyboardInterrupt, ExternalShutdownException)) or not rclpy.ok() else sys.__excepthook__(kind, error, trace)
    app.exec_()
    window.timer.stop()
    if window.finder:
        window.finder.running = False
        window.finder.join(2)
    node.destroy_node()
    rclpy.try_shutdown()


if __name__ == '__main__':
    main()
