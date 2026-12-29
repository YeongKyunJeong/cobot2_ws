"""여러 자세에서 찍은 사진으로 손목에 붙은 카메라의 위치를 구한다. 로봇에는 접근하지 않는다.

입력은 run.sh가 남긴 폴더, 출력은 손목 끝(link_6) 기준 카메라 자세(4×4, mm)다. TCP 설정에
따라 달라지지 않게 관절 각도로 계산한 손목 자세를 쓴다. 체커보드가 보이면 체커보드로, 없으면 고정된 물건의
무늬와 깊이로(scene_match.py) 계산한다.
"""
import json
from pathlib import Path

import cv2
import numpy as np
import yaml
from scipy.optimize import least_squares

from assistant_hmi.arm import frames

from .scene_match import pose_of, solve_scene

CONFIG = Path(__file__).parents[1] / 'config' / 'capture.yaml'
METHODS = {'PARK': cv2.CALIB_HAND_EYE_PARK, 'TSAI': cv2.CALIB_HAND_EYE_TSAI,
           'DANIILIDIS': cv2.CALIB_HAND_EYE_DANIILIDIS}
NEED = 8          # 계산에 필요한 최소 사진 수


def wrist(joints_deg):
    """관절 각도(도)에서 손목 끝의 자세(4×4, mm)를 반환한다."""
    result = frames(np.radians(joints_deg))[5].copy()
    result[:3, 3] *= 1000
    return result


def board_pose(image, lens, spread, board):
    """사진에서 체커보드의 카메라 기준 자세와 픽셀 오차를 찾는다. 보드가 안 보이면 None이다."""
    size = tuple(board['corners'])
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    found, corners = cv2.findChessboardCornersSB(gray, size, flags=cv2.CALIB_CB_ACCURACY)
    if not found:
        return None
    real = np.zeros((size[0] * size[1], 3), np.float32)
    real[:, :2] = np.mgrid[:size[0], :size[1]].T.reshape(-1, 2) * board['square']
    _, turn, move = cv2.solvePnP(real, corners, lens, spread)
    drawn = cv2.projectPoints(real, turn, move, lens, spread)[0]
    pose = np.eye(4)
    pose[:3, :3], pose[:3, 3] = cv2.Rodrigues(turn)[0], move[:, 0]
    return pose, float(np.sqrt(((drawn - corners) ** 2).sum(2).mean()))


def turn_angle(rotation):
    """회전 행렬이 도는 각도(도)를 반환한다."""
    return float(np.degrees(np.arccos(np.clip((np.trace(rotation) - 1) / 2, -1, 1))))


def same_side(wrists, boards, board):
    """180도 돌아간 채 인식된 보드를 바로잡아 반환한다.

    모서리가 8×6인 보드는 180도 돌려도 똑같이 생겨 사진마다 첫 모서리가 바뀔 수 있다. 카메라는 손목에
    고정되어 있으므로, 두 사진 사이에 손목이 돈 각도와 보드가 돌아 보인 각도가 같은 쪽을 고른다.
    """
    flip = np.diag([-1., -1, 1, 1])
    flip[:2, 3] = (np.array(board['corners']) - 1) * board['square']
    fixed = [boards[0]]
    for number in range(1, len(boards)):
        def mismatch(candidate):
            """앞에서 정한 모든 사진과 비교해 각도가 어긋난 정도를 반환한다."""
            return sum(abs(turn_angle(wrists[i][:3, :3].T @ wrists[number][:3, :3])
                           - turn_angle(fixed[i][:3, :3] @ candidate[:3, :3].T)) for i in range(number))
        fixed.append(min((boards[number], boards[number] @ flip), key=mismatch))
    return fixed


def solve(wrists, boards, board):
    """손목 자세들과 보드 자세들로 (카메라 자세, 보드 위치가 흩어진 정도 mm, 방법)을 구한다.

    보드는 움직이지 않았으므로, 모든 사진에서 계산한 보드의 위치가 한곳에 모이는 방법을 고른다.
    """
    if len(wrists) < NEED:
        raise ValueError(f'체커보드가 보이는 사진이 {len(wrists)}장뿐입니다. {NEED}장 이상 필요합니다')
    boards = same_side(wrists, boards, board)
    best = None
    for name, method in METHODS.items():
        turn, move = cv2.calibrateHandEye([w[:3, :3] for w in wrists], [w[:3, 3] for w in wrists],
                                          [b[:3, :3] for b in boards], [b[:3, 3] for b in boards], method=method)
        camera = np.eye(4)
        camera[:3, :3], camera[:3, 3] = turn, move[:, 0]
        if not np.isfinite(camera).all():
            continue
        places = np.array([(w @ camera @ b)[:3, 3] for w, b in zip(wrists, boards)])
        spread = float(np.sqrt(((places - places.mean(0)) ** 2).sum(1).mean()))
        if best is None or spread < best[1]:
            best = camera, spread, name
    camera, places = refine(wrists, boards, board, best[0])
    return camera, float(np.sqrt(((places - places.mean(0)) ** 2).sum(1).mean())), best[2]


def refine(wrists, boards, board, camera):
    """사진 위에서 어긋난 정도가 가장 작아지게 카메라 자세를 다듬어 (카메라 자세, 사진별 보드 위치)를 반환한다.

    보드를 비스듬히 본 각도의 작은 오차가 카메라 높이의 오차로 커지는 것을 줄인다.
    """
    wide, high = (np.array(board['corners']) - 1) * board['square']
    marks = np.array([[x, y, 0, 1] for x in (0, wide / 2, wide) for y in (0, high / 2, high)], float).T

    def flat(points):
        """카메라 기준 점들을 사진 위의 위치로 바꾼다."""
        return (points[:2] / points[2]).ravel()

    def vector(pose):
        """4×4 자세를 회전 벡터와 위치 여섯 값으로 바꾼다."""
        return [*cv2.Rodrigues(pose[:3, :3])[0][:, 0], *pose[:3, 3]]

    seen = np.concatenate([flat(b @ marks) for b in boards])

    def errors(values):
        """카메라와 보드의 자세로 다시 그린 보드가 실제 사진과 어긋난 정도(천 배)를 반환한다."""
        eye, place = pose_of(values[:6]), pose_of(values[6:])
        return (np.concatenate([flat(np.linalg.inv(w @ eye) @ place @ marks) for w in wrists]) - seen) * 1000

    start = [*vector(camera), *vector(wrists[0] @ camera @ boards[0])]
    camera = pose_of(least_squares(errors, start, loss='soft_l1', x_scale=([.01] * 3 + [1] * 3) * 2).x[:6])
    return camera, np.array([(w @ camera @ b)[:3, 3] for w, b in zip(wrists, boards)])


def load_shots(folder):
    """촬영 폴더에서 손목 자세들과 [(사진, 깊이들, 렌즈, 왜곡)]을 읽는다."""
    wrists, shots = [], []
    for path in sorted(folder.glob('*.json')):
        shot = json.loads(path.read_text(encoding='utf-8'))
        wrists.append(wrist(shot['joints_deg']))
        shots.append((cv2.imread(str(path.with_suffix('.png'))), np.load(path.with_suffix('.npz'))['depth_mm'],
                      np.array(shot['camera']['k'], float).reshape(3, 3), np.array(shot['camera']['d'], float)))
    return wrists, shots


def calibrate(folder, config):
    """폴더의 사진으로 카메라 위치를 구해 (카메라 자세, 정보)를 반환한다."""
    wrists, shots = load_shots(folder)
    seen = [(w, board_pose(image, lens, spread, config['board']))
            for w, (image, _, lens, spread) in zip(wrists, shots)]
    seen = [(w, found[0]) for w, found in seen if found]
    if len(seen) >= NEED:
        camera, spread, name = solve(*zip(*seen), config['board'])
        return camera, {'method': f'체커보드 {name}', 'photos': len(seen), 'spread_mm': spread}
    camera, info = solve_scene(wrists, shots, config['camera_guess'])
    return camera, {'method': '고정된 물건의 무늬', **info}


def save_calibration(records):
    """가장 최근의 calibration 촬영으로 카메라 위치를 구해 그 폴더의 hand_eye.yaml에 저장한다."""
    folders = sorted(records.glob('*_calibration'))
    if not folders:
        raise ValueError('calibration 사진이 없습니다. 그 장면에서 t를 눌러 먼저 찍으세요')
    folder = folders[-1]
    camera, info = calibrate(folder, yaml.safe_load(CONFIG.read_text(encoding='utf-8')))
    out = folder / 'hand_eye.yaml'
    out.write_text('# 손목 끝(link_6) 기준 카메라 자세. 위치는 mm\n' + yaml.safe_dump(
        {'camera_in_wrist': camera.round(6).tolist(), **info}, sort_keys=False, allow_unicode=True), encoding='utf-8')
    print(f'{info["method"]}, 사진 {info["photos"]}장\n카메라 위치 {camera[:3, 3].round(1).tolist()} mm, '
          f'같은 점이 흩어진 정도 {info["spread_mm"]:.1f} mm')
    if 'surface_z' in info:
        print('사진마다 계산한 바닥 물건의 높이:', info['surface_z'], 'mm')
    print('저장:', out)
    if info['spread_mm'] > 5:
        print('흩어짐이 5mm보다 큽니다. 바닥의 물건이 움직이지 않았는지 확인하고 다시 찍으세요.')
