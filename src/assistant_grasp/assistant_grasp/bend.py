"""책이 휘는 정도를 사진의 곡선에서 구한다. 로봇과 Gazebo를 쓰지 않는다.

한쪽을 쥔 얇은 판이 제 무게로 처지는 모양은 값 하나, a = (길이당 무게 × 길이³) / 휨 강성으로 정해진다. 사진에서
따라 그린 곡선과 가장 잘 맞는 a를 찾으면 책의 무게를 몰라도 모양을 재현할 수 있다.
"""
import numpy as np
from scipy.integrate import solve_ivp
from scipy.optimize import brentq, minimize

# 사진 IMG_6485(가로 1300픽셀로 줄인 것)에서 따라 그린 책의 가운데 선. 쥔 손 바로 앞에서 책 끝까지다.
CURVE = np.array([[518, 450], [567, 476], [605, 520], [640, 580], [667, 640], [690, 700], [712, 755], [729, 844]], float)
HELD = 178.0                  # 쥔 쪽 끝에서 곡선이 시작하는 곳까지의 픽셀
WIDTH = 220.0                 # 책의 너비(mm)


def shape(a, first, count=60):
    """처지는 정도 a와 쥔 곳의 각도 first(rad, 아래가 양수)에서 길이 1인 판의 모양 (count, 2)를 반환한다."""
    def end(moment):
        """쥔 곳의 굽힘이 moment일 때 끝에 남는 굽힘을 반환한다. 0이어야 맞다."""
        return solve(moment).y[1, -1]

    def solve(moment, points=None):
        """쥔 곳에서 끝까지 각도와 굽힘을 적분한다."""
        return solve_ivp(lambda s, y: [y[1], -a * (1 - s) * np.cos(y[0])], (0, 1), [first, moment], t_eval=points,
                         rtol=1e-8, atol=1e-10)
    grid = np.linspace(0, a, 40)
    ends = [end(m) for m in grid]
    index = next(i for i in range(len(grid) - 1) if ends[i] <= 0 < ends[i + 1])
    s = np.linspace(0, 1, count)
    angle = solve(brentq(end, grid[index], grid[index + 1]), s).y[0]
    step = np.diff(s)
    mean = (angle[1:] + angle[:-1]) / 2
    return np.r_[[[0, 0]], np.cumsum(np.c_[np.cos(mean) * step, np.sin(mean) * step], 0)]


def fit(curve=CURVE, held=HELD):
    """사진의 곡선에 맞는 (a, 쥔 곳의 각도, 남은 오차 mm, 처진 쪽 길이 mm)를 반환한다."""
    lengths = np.r_[0, np.cumsum(np.linalg.norm(np.diff(curve, axis=0), axis=1))]
    scale = WIDTH / (lengths[-1] + held)                             # 픽셀을 mm로
    unit = (curve - curve[0]) / lengths[-1]

    def error(values):
        """그린 곡선과 계산한 모양이 떨어진 거리의 제곱 평균이다."""
        try:
            model = shape(np.exp(values[0]), values[1])
        except StopIteration:
            return 1.0
        spots = np.stack([np.interp(lengths / lengths[-1], np.linspace(0, 1, len(model)), model[:, k]) for k in (0, 1)], 1)
        return float(((spots - unit) ** 2).sum(1).mean())
    best = min((minimize(error, [np.log(a), t], method='Nelder-Mead', options={'xatol': 1e-3, 'fatol': 1e-8})
                for a in (3, 10) for t in (.1, .5)), key=lambda one: one.fun)
    return float(np.exp(best.x[0])), float(best.x[1]), np.sqrt(best.fun) * lengths[-1] * scale, lengths[-1] * scale


def hinge(a, free, mass, width, strips):
    """책을 너비 방향으로 strips개 띠로 나눌 때 이음매 하나의 스프링 상수(N·m/rad)를 반환한다."""
    weight = mass * 9.81 / (width / 1000)                            # 너비 1m당 무게
    stiff = weight * (free / 1000) ** 3 / a                          # 휨 강성 EI
    return stiff / (width / 1000 / strips)
