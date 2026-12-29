#!/usr/bin/env python3
"""세그멘테이션 모델을 같은 사진과 설정으로 학습시키고 성능을 비교한다.

입력: train.yaml, 사진과 정답 파일. 출력: 모델별 가중치(best.pt)와 results.json.
사진을 외부로 보내지 않으며 미리 학습된 가중치만 내려받는다.
"""
import argparse
import json
from collections import defaultdict
from pathlib import Path

import albumentations as A
import cv2
import numpy as np
import torch
import yaml
from ultralytics import YOLO

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]


def split_images(folder, ratio, scene_starts):
    """촬영 회차별로 앞부분은 학습용, 뒷부분은 시험용으로 나눠 두 목록을 반환한다.

    연달아 찍은 비슷한 사진이 양쪽에 섞이지 않도록 무작위로 섞지 않는다.
    scene_starts는 한 회차 안에서 장면이 바뀌는 사진 번호이며, 장면마다 따로 나눈다.
    """
    sessions = defaultdict(list)
    for path in sorted(folder.glob('*.png')):
        if not path.with_suffix('.txt').exists():
            continue  # 정답을 아직 안 그린 사진을 '물건 없음'으로 배우지 않게 뺀다
        session, number = path.stem.rsplit('_', 1)
        scene = sum(int(number) >= start for start in scene_starts.get(session, []))
        sessions[session, scene].append(path)
    train, val = [], []
    for paths in sessions.values():
        cut = len(paths) - round(len(paths) * ratio)
        train += paths[:cut]
        val += paths[cut:]
    return train, val


def write_dataset(config, output):
    """사진 목록과 data.yaml을 output에 쓰고 (data.yaml 경로, 시험용 사진 목록)을 반환한다."""
    output.mkdir(parents=True, exist_ok=True)
    parts = split_images(ROOT / config['data_dir'], config['val_ratio'],
                         config['scene_starts'])
    for name, paths in zip(('train', 'val'), parts):
        (output / f'{name}.txt').write_text('\n'.join(map(str, paths)))
    data = output / 'data.yaml'
    data.write_text(yaml.safe_dump({
        'path': str(output), 'train': 'train.txt', 'val': 'val.txt',
        'names': dict(enumerate(config['names']))}))
    print(f'학습용 {len(parts[0])}장, 시험용 {len(parts[1])}장', flush=True)
    return data, parts[1]


def read_truth(path, shape):
    """정답 txt를 읽어 [(종류 번호, 윤곽 마스크)]를 반환한다. shape는 (높이, 너비)다."""
    truth = []
    for line in path.with_suffix('.txt').read_text().splitlines():
        values = line.split()
        points = np.array(values[1:], float).reshape(-1, 2) * shape[::-1]
        mask = np.zeros(shape, np.uint8)
        cv2.fillPoly(mask, [points.round().astype(np.int32)], 1)
        truth.append((int(values[0]), mask.astype(bool)))
    return truth


def count_errors(model, images, config):
    """시험용 사진에서 회차·종류별 정답 수, 놓친 수, 잘못 찾은 수를 세어 dict로 반환한다."""
    counts = defaultdict(lambda: {'truth': 0, 'missed': 0, 'false': 0})
    for path in images:
        result = model.predict(path, imgsz=config['train']['imgsz'], conf=config['confidence'],
                               retina_masks=True, verbose=False)[0]
        session = path.stem.rsplit('_', 1)[0]
        found = [] if result.masks is None else list(zip(
            result.boxes.cls.int().tolist(), result.masks.data.cpu().numpy().astype(bool)))
        for label, mask in read_truth(path, result.orig_shape):
            row = counts[f"{session}/{config['names'][label]}"]
            row['truth'] += 1
            ious = [(mask & other).sum() / (mask | other).sum() if kind == label else 0
                    for kind, other in found]
            if ious and max(ious) >= config['match_iou']:
                found.pop(int(np.argmax(ious)))
            else:
                row['missed'] += 1
        for label, _ in found:
            counts[f"{session}/{config['names'][label]}"]['false'] += 1
    return dict(counts)


def evaluate(weights, data, images, config):
    """학습된 가중치의 정확도, 처리 시간(ms), 그래픽 메모리(MB)를 dict로 반환한다."""
    model = YOLO(weights)
    size = config['train']['imgsz']
    metrics = model.val(data=data, imgsz=size, batch=1, plots=False, verbose=False)
    model = YOLO(weights)
    torch.cuda.empty_cache()
    torch.cuda.reset_peak_memory_stats()
    counts = count_errors(model, images, config)
    memory = torch.cuda.max_memory_reserved() / 1e6
    # 첫 추론은 준비 시간이 섞이므로 위에서 이미 돌린 모델로 잰다.
    times = [sum(model.predict(path, imgsz=size, conf=config['confidence'],
                               verbose=False)[0].speed.values()) for path in images]
    return {'mask_map50_95': float(metrics.seg.map), 'mask_map50': float(metrics.seg.map50),
            'class_map50_95': dict(zip(config['names'], metrics.seg.maps.tolist())),
            'ms': float(np.median(times)), 'memory_mb': memory, 'counts': counts}


def main():
    """명령행 진입점. 모델을 차례로 학습·평가하고 끝날 때마다 results.json에 저장한다."""
    config = yaml.safe_load((HERE / 'train.yaml').read_text())
    parser = argparse.ArgumentParser(description='세그멘테이션 모델 학습과 비교')
    parser.add_argument('models', nargs='*', default=config['models'], help='기본값은 train.yaml')
    parser.add_argument('--epochs', type=int, default=config['train']['epochs'])
    parser.add_argument('--output', default=config['output_dir'], help='저장소 루트 기준 결과 폴더')
    args = parser.parse_args()
    output = ROOT / args.output
    data, images = write_dataset(config, output)
    changes = [A.OneOf([A.MotionBlur(blur_limit=7), A.GaussianBlur()], p=0.2),
               A.GaussNoise(std_range=(0.02, 0.08), p=0.2), A.RandomShadow(p=0.2)]
    saved = output / 'results.json'
    results = json.loads(saved.read_text()) if saved.exists() else {}
    for name in args.models:
        model = YOLO(output / f'{name}.pt')
        model.train(data=data, project=str(output), name=name, exist_ok=True,
                    augmentations=changes, **{**config['train'], 'epochs': args.epochs})
        results[name] = evaluate(output / name / 'weights/best.pt', data, images, config)
        saved.write_text(json.dumps(results, ensure_ascii=False, indent=2))
        print(f"완료 {name}: {results[name]['mask_map50_95']:.3f}", flush=True)


if __name__ == '__main__':
    main()
