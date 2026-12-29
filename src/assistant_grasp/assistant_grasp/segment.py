"""팀이 학습한 모델로 사진에서 물건의 이름과 영역을 찾는다. GPU, ROS, 인터넷을 쓰지 않는다.

모델은 src/assistant_ai/models/study_items.pt를 ONNX로 바꾼 models/study_items.onnx다. 바꾸는 법은 README에 있다.
"""
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

MODEL = Path(__file__).parents[1] / 'models' / 'study_items.onnx'
NAMES = ['math_book', 'pen', 'eraser', 'board_eraser']          # 모델이 학습한 번호 순서
LABELS = {'math_book': '수학책', 'pen': '펜', 'eraser': '지우개', 'board_eraser': '보드마카 지우개'}
COLORS = {'math_book': (0, 200, 0), 'pen': (0, 0, 255), 'eraser': (0, 200, 255), 'board_eraser': (255, 0, 255)}


@dataclass
class Found:
    """찾은 물건 하나. mask는 사진과 같은 크기의 참/거짓 배열, box는 (왼쪽, 위, 오른쪽, 아래) 픽셀이다."""
    name: str
    score: float
    box: tuple
    mask: np.ndarray


class Segmenter:
    """모델을 한 번 불러와 사진마다 물건을 찾는다."""

    def __init__(self, path=MODEL, threads=6):
        """모델을 연다. 로봇 드라이버가 느려지지 않게 쓰는 CPU 수를 제한한다."""
        import onnxruntime
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = threads
        self.model = onnxruntime.InferenceSession(str(path), options, providers=['CPUExecutionProvider'])
        self.input = self.model.get_inputs()[0]

    def find(self, image, confidence=0.5, overlap=0.7):
        """BGR 사진에서 확신도가 confidence 이상인 물건을 확신도 순서로 반환한다."""
        high, wide = self.input.shape[2:]
        height, width = image.shape[:2]
        scale = min(high / height, wide / width)
        new = round(width * scale), round(height * scale)
        left, top = round((wide - new[0]) / 2 - .1), round((high - new[1]) / 2 - .1)
        page = np.full((high, wide, 3), 114, np.uint8)            # 비율을 지키고 남는 곳은 회색으로 채운다.
        page[top:top + new[1], left:left + new[0]] = cv2.resize(image, new, interpolation=cv2.INTER_LINEAR)
        data = page[:, :, ::-1].transpose(2, 0, 1)[None].astype(np.float32) / 255
        rows, shapes = self.model.run(None, {self.input.name: data})
        rows, shapes = rows[0].T, shapes[0]
        scores, kinds = rows[:, 4:4 + len(NAMES)].max(1), rows[:, 4:4 + len(NAMES)].argmax(1)
        keep = scores >= confidence
        rows, scores, kinds = rows[keep], scores[keep], kinds[keep]
        corners = rows[:, :2] - rows[:, 2:4] / 2
        result = []
        for kind in np.unique(kinds):
            mine = np.flatnonzero(kinds == kind)
            boxes = np.c_[corners[mine], rows[mine, 2:4]].tolist()
            for index in np.ravel(cv2.dnn.NMSBoxes(boxes, scores[mine].tolist(), confidence, overlap)).astype(int):
                row = rows[mine[index]]
                small = np.tensordot(row[4 + len(NAMES):], shapes, 1).astype(np.float32)
                full = cv2.resize(small, (wide, high), interpolation=cv2.INTER_LINEAR)
                full = cv2.resize(full[top:top + new[1], left:left + new[0]], (width, height))
                low = (row[:2] - row[2:4] / 2 - (left, top)) / scale
                box = np.r_[low, low + row[2:4] / scale].round().astype(int)
                x1, y1, x2, y2 = np.clip(box, 0, (width, height, width, height)).tolist()
                mask = np.zeros((height, width), bool)
                mask[y1:y2, x1:x2] = full[y1:y2, x1:x2] > 0
                if mask.any():
                    result.append(Found(NAMES[kind], float(scores[mine[index]]), (x1, y1, x2, y2), mask))
        return sorted(result, key=lambda found: -found.score)


def draw(image, objects):
    """사진의 사본에 물건 영역과 이름, 확신도를 그려 반환한다. 작은 물건이 가려지지 않게 큰 것부터 그린다."""
    view = image.copy()
    objects = sorted(objects, key=lambda found: -found.mask.sum())
    for found in objects:
        view[found.mask] = (view[found.mask] * .6 + np.array(COLORS[found.name]) * .4).astype(np.uint8)
    for found in objects:
        lines = cv2.findContours(found.mask.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]
        cv2.drawContours(view, lines, -1, COLORS[found.name], 2)
        place = found.box[0], max(found.box[1] - 8, 24)
        for color, thick in (((0, 0, 0), 5), (COLORS[found.name], 2)):
            cv2.putText(view, f'{found.name} {found.score:.2f}', place, cv2.FONT_HERSHEY_SIMPLEX, .8, color, thick)
    return view


def tell(objects):
    """찾은 물건을 한 줄로 적는다."""
    return ', '.join(f'{LABELS[found.name]} {found.score:.2f}' for found in objects) or '없음'
