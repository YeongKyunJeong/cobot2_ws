"""학습한 모델로 영상에서 물건의 윤곽을 찾는다. ROS 메시지를 쓰지 않아 확인용 프로그램도 함께 쓴다."""
import cv2
import numpy as np


def find_objects(model, image, config):
    """영상(BGR) 한 장에서 찾은 물건을 [(이름, 확신도, 윤곽 점 배열(픽셀))]로 반환한다."""
    result = model.predict(image, imgsz=config['imgsz'], conf=config['confidence'],
                           retina_masks=True, verbose=False)[0]
    if result.masks is None:
        return []
    return [(result.names[int(label)], float(score), points.round().astype(np.int32))
            for label, score, points in zip(result.boxes.cls, result.boxes.conf, result.masks.xy)
            if len(points) > 2]


def find_direction(contour, shape, min_long_ratio):
    """윤곽의 긴 쪽이 화면에서 향하는 각도(도, -90 초과 90 이하)를 반환한다. 알 수 없으면 None이다.

    0은 화면의 가로, 양수는 시계 방향이다. 양 끝은 구분하지 않는다. shape는 영상의 (높이, 너비)다.
    화면 끝에서 잘렸거나, 위에서 본 펜처럼 긴 쪽이 짧은 쪽의 min_long_ratio배보다 짧게 보이면 모른다.
    """
    if contour.min() <= 1 or (contour.max(axis=0) >= np.subtract(shape[::-1], 2)).any():
        return None
    _, (width, height), angle = cv2.minAreaRect(contour.astype(np.float32))
    if max(width, height) < min_long_ratio * max(min(width, height), 1):
        return None
    return 90 - (90 - (angle if width >= height else angle + 90)) % 180
