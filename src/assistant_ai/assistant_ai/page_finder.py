"""로봇이 한 쪽을 찍는 동안, 저장되는 사진에서 미리 문제를 찾아 둔다. ROS와 OCR 모델을 직접 부르지 않는다."""
import threading
import time

import cv2
import numpy as np

PNG_END = b'\x00\x00\x00\x00IEND\xaeB`\x82'  # 끝까지 저장된 PNG 파일의 마지막 12바이트
LOOK_SECONDS = 0.1  # 새 사진이 생겼는지 보는 간격. 사진은 약 0.8초마다 한 장씩 생긴다


def load_photo(path):
    """사진(BGR)을 반환한다. 아직 저장하는 중이거나 깨진 파일이면 None이다. 덜 저장된 사진은 아래쪽이 비어 있다."""
    data = path.read_bytes()
    return cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR) if data.endswith(PNG_END) else None


class PageFinder:
    """촬영 한 번의 사진을 PageGrader에 한 장씩 넣는다. 미리 넣은 사진은 다시 넣지 않는다.

    start를 부르면 저장되는 대로 뒤에서 넣는다. 부르지 않아도 finish가 모두 넣으므로 결과는 같고 시간만 다르다.
    """

    def __init__(self, name, folder, grader, lock):
        """name은 촬영의 이름, folder는 사진이 저장되는 곳, lock은 모델을 한 번에 하나만 쓰게 하는 잠금이다."""
        self.name, self.folder, self.grader, self.lock = name, folder, grader, lock
        self.done = set()  # 문제를 다 찾은 사진의 이름
        self.stopping, self.thread = threading.Event(), None

    def start(self, idle_seconds):
        """촬영이 시작되면 호출한다. 새 사진이 idle_seconds 동안 없으면 촬영이 중단된 것으로 보고 스스로 멈춘다."""
        self.thread = threading.Thread(target=self.watch, args=(idle_seconds,), daemon=True)
        self.thread.start()

    def watch(self, idle_seconds):
        """뒤에서 도는 스레드. 새 사진을 한 장씩 넣고, 새 사진이 없는 틈에는 로봇이 지나간 문제를 미리 읽는다."""
        last = time.monotonic()
        while time.monotonic() - last < idle_seconds and not self.stopping.wait(LOOK_SECONDS):
            for path in sorted(self.folder.glob('*.png')):
                if self.stopping.is_set():
                    return
                with self.lock:
                    added = self.add(path)
                if added:
                    last = time.monotonic()
            with self.lock:
                self.grader.read_ahead()

    def add(self, path):
        """사진 한 장에서 문제를 찾는다. 새로 넣었는지를 반환한다. 도중에 예외가 나면 넣지 않은 것으로 남는다."""
        if path.name in self.done or (image := load_photo(path)) is None:
            return False
        self.grader.add(image, path.name)
        self.done.add(path.name)
        return True

    def stop(self):
        """미리 찾기를 끝낸다. 보고 있던 사진 한 장은 마친 뒤 돌아온다. lock을 잡고 부르면 안 된다."""
        self.stopping.set()
        if self.thread:
            self.thread.join()

    def finish(self, photos):
        """stop 뒤에 lock을 잡고 호출한다. 사진 경로 목록에서 아직 안 본 것을 모두 넣는다."""
        for path in photos:
            self.add(path)
