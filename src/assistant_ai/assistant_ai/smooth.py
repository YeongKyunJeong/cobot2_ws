"""여러 화면의 물건 인식 결과를 모아 깜빡임을 거른다. 카메라·GPU·ROS를 사용하지 않는다.

물건 하나는 (이름, 확신도, 윤곽 점 배열(픽셀))이다.
"""
from collections import deque

import numpy as np


def overlap(first, second):
    """두 윤곽을 감싸는 사각형이 겹치는 비율(IoU, 0~1)을 반환한다."""
    low = np.maximum(first.min(axis=0), second.min(axis=0))
    high = np.minimum(first.max(axis=0), second.max(axis=0))
    shared = np.prod(np.clip(high - low, 0, None))
    return shared / (np.prod(np.ptp(first, axis=0)) + np.prod(np.ptp(second, axis=0)) - shared)


class Smoother:
    """최근 화면들의 결과를 모아 잠깐 놓치거나 잠깐 잘못 찾은 것을 걸러 내는 객체."""

    def __init__(self, config):
        """config의 history_frames, min_seen, match_iou를 쓴다."""
        self.history = deque(maxlen=config['history_frames'])
        self.min_seen, self.match_iou = config['min_seen'], config['match_iou']

    def update(self, objects):
        """새 화면의 결과를 받을 때마다 호출한다. min_seen장 이상에서 찾은 물건의 최신 결과를 반환한다."""
        self.history.append(objects)
        kept = []
        for frame in reversed(self.history):
            for item in frame:
                if any(self.same(item, other) for other in kept):
                    continue
                seen = sum(any(self.same(item, other) for other in past) for past in self.history)
                if seen >= self.min_seen:
                    kept.append(item)
        return kept

    def same(self, first, second):
        """이름이 같고 자리가 겹치면 같은 물건으로 보고 True를 반환한다."""
        return first[0] == second[0] and overlap(first[2], second[2]) >= self.match_iou
