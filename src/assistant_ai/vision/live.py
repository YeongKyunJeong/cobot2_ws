#!/usr/bin/env python3
"""학습한 모델이 카메라 화면에서 찾은 물건의 윤곽을 실시간으로 보여 준다.

입력: live.yaml, 카메라 영상 토픽. 출력: 화면 창, 스페이스바를 누르면 원본 사진(png).
사진을 외부로 보내지 않으며 로봇을 움직이지 않는다.
"""
import sys
import time
from datetime import datetime

import cv2
import numpy as np
import yaml
from capture import HERE, open_topic
from ultralytics import YOLO

sys.path.insert(0, str(HERE.parent))
from assistant_ai.smooth import Smoother  # noqa: E402

ROOT = HERE.parents[2]
WINDOW = 'live'


def find_objects(model, image, config):
    """영상(BGR) 한 장에서 찾은 물건을 [(이름, 확신도, 윤곽 점 배열(픽셀))]로 반환한다."""
    result = model.predict(image, imgsz=config['imgsz'], conf=config['confidence'],
                           retina_masks=True, verbose=False)[0]
    if result.masks is None:
        return []
    return [(result.names[int(label)], float(score), points.round().astype(np.int32))
            for label, score, points in zip(result.boxes.cls, result.boxes.conf, result.masks.xy)
            if len(points) > 2]


def draw(image, objects, colors, text):
    """화면에 보여 줄 사본에 윤곽, 이름과 확신도, 안내 글을 그려 반환한다."""
    fill = image.copy()
    # 책 위의 작은 물건이 가려지지 않게 큰 물건부터 칠한다.
    objects = sorted(objects, key=lambda item: -cv2.contourArea(item[2]))
    for name, _, points in objects:
        cv2.fillPoly(fill, [points], colors[name])
    view = cv2.addWeighted(image, 0.6, fill, 0.4, 0)
    labels = [(text, (20, 40), (0, 255, 0))]
    for name, score, points in objects:
        cv2.polylines(view, [points], True, colors[name], 2)
        x, y = points.min(axis=0)
        labels.append((f'{name} {score:.2f}', (int(x), max(int(y) - 8, 70)), colors[name]))
    for label, place, color in labels:
        for shade, thickness in (((0, 0, 0), 5), (color, 2)):
            cv2.putText(view, label, place, cv2.FONT_HERSHEY_SIMPLEX, 0.8, shade, thickness)
    return view


def run(read, model, config):
    """창이 닫힐 때까지 찾은 결과를 보여 준다. 스페이스바는 원본 저장, q는 종료다."""
    folder = ROOT / config['save_dir']
    cv2.namedWindow(WINDOW, cv2.WINDOW_NORMAL)
    cv2.resizeWindow(WINDOW, 1280, 720)
    image, smoother = None, Smoother(config)
    while cv2.getWindowProperty(WINDOW, cv2.WND_PROP_VISIBLE) >= 1:
        frame = read()
        if frame is not None:
            image, start = frame, time.perf_counter()
            objects = smoother.update(find_objects(model, image, config))
            spent = (time.perf_counter() - start) * 1000
            cv2.imshow(WINDOW, draw(image, objects, config['colors'],
                                    f'{len(objects)} found  {spent:.0f} ms   SPACE save / q quit'))
        key = cv2.waitKey(1) & 0xFF
        if key == ord('q'):
            break
        if key == ord(' ') and image is not None:
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / f'{datetime.now():%m%d_%H%M%S_%f}.png'
            cv2.imwrite(str(path), image)
            print(f'저장 {path}', flush=True)


def main():
    """명령행 진입점. 모델을 불러와 한 번 돌려 준비한 뒤 카메라 영상을 기다린다."""
    config = yaml.safe_load((HERE / 'live.yaml').read_text())
    cameras = yaml.safe_load((HERE / 'capture.yaml').read_text())['cameras']
    model = YOLO(ROOT / config['weights'])
    find_objects(model, np.zeros((720, 1280, 3), np.uint8), config)
    print('카메라 영상을 기다립니다. 화면이 비어 있으면 카메라 노드가 켜져 있는지 확인하세요.', flush=True)
    try:
        run(open_topic(cameras[config['camera']]), model, config)
    except KeyboardInterrupt:
        pass
    finally:
        cv2.destroyAllWindows()


if __name__ == '__main__':
    main()
