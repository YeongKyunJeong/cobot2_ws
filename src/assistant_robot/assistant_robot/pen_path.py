"""Fixed-orientation pen. All poses are measured with the same active TCP."""
import numpy as np
from scipy.spatial.transform import Rotation
from .pen_route import optimize
from .pen_board import Board

POINTS = ('pick', 'above', 'via', 'contact', 'p0', 'p1', 'p3')


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def vector(values, n):
    a = np.asarray(values, dtype=float)
    require(a.shape == (n,) and np.isfinite(a).all(), 'invalid coordinate')
    return a


def angle(a, b):
    r, s = Rotation.from_euler('ZYZ', [a[3:], b[3:]], degrees=True)
    return np.degrees((r.inv()*s).magnitude())


def writing_angle(cfg, pose, normal):
    """보드 표면과 펜 축 사이 각도(도). 거치대에서 펜이 Base Z로 곧게 서 있다고 가정한다."""
    pick, now = (Rotation.from_euler('ZYZ', vector(p, 6)[3:], degrees=True)
                 for p in (cfg['pick'], pose))
    axis = (now*pick.inv()).apply([0, 0, 1])
    return float(np.degrees(np.arcsin(np.clip(axis @ normal, -1, 1))))


def check_writing_angle(cfg, pose, normal):
    """contact 기록과 경로 생성 전에 필기 각도를 검사하고 측정 각도(도)를 반환한다."""
    actual = writing_angle(cfg, pose, normal)
    target = cfg.get('writing_angle_deg')
    if target is not None:
        tolerance = cfg['writing_angle_tolerance_deg']
        require(abs(actual-target) <= tolerance,
                f'필기 각도 {actual:.1f}도, 허용 {target:g}±{tolerance:g}도')
    return actual


def board_ready_pose(cfg, board):
    """페이지 중앙의 추정 보드면 위 50 mm. 파지 자세에서 펜 윗부분을 로봇 쪽(-X)으로 기울인다."""
    tilt = 90-float(cfg['writing_angle_deg'])
    pick = Rotation.from_euler('ZYZ', vector(cfg['pick'], 6)[3:], degrees=True)
    # 보드 법선에 펜을 맞춘 뒤 Base Y축으로 기울인다.
    cross = np.cross([0, 0, 1], board.normal)
    size = np.linalg.norm(cross)
    level = Rotation.from_rotvec(cross/max(size, 1e-12)*np.arctan2(size, board.normal[2]))
    abc = (Rotation.from_euler('y', -tilt, degrees=True)*level*pick).as_euler('ZYZ', degrees=True)
    return np.r_[board.point((150, 120), 50), abc]


def pickup_top(cfg):
    top = vector(cfg['pick'], 6).copy()
    top[2] += 50.
    if cfg.get('above') is not None:
        taught = vector(cfg['above'], 6)
        require(np.linalg.norm(taught[:3]-top[:3]) < .5 and angle(taught, top) < .25,
                'above conflicts with 50 mm lift')
    return top


def generate(cfg, home, lines, contact=False, preview=False):
    strokes = optimize(lines)
    corners = np.array([vector(cfg[f'p{i}'], 6) for i in range(4)])
    board = Board(corners, cfg)
    pick = vector(cfg['pick'], 6)
    start = vector(home['home_tcp_base_mm_deg'], 6)
    require(cfg['tcp'] == home['tcp_name'], 'home TCP mismatch')
    wait = cfg.get('pick_wait_s', 2.)
    require(0.5 <= wait <= 10, 'invalid pick wait')
    missing = [k for k in ('contact', 'minimum', 'maximum', 'open_mm', 'close_mm',
                           'force_n') if cfg.get(k) is None]
    if not preview:
        require(not missing, '미측정: ' + ', '.join(missing))
    if not missing:
        if cfg.get('held_mm') is not None:
            require(0 < cfg['held_mm'] < cfg['open_mm'], 'invalid calibrated grip width')
        require(0 <= cfg['close_mm'] < cfg['open_mm']-3 <= 107 and
                3 <= cfg['force_n'] <= 40 and 3 <= cfg.get('open_force_n', 20.) <= 40, 'invalid RG2 settings')
    if cfg.get('contact') is not None:
        anchor = vector(cfg['contact'], 6)
        board.calibrate(anchor)
        check_writing_angle(cfg, anchor, board.normal)
        orientation = anchor[3:]
    else:
        orientation = corners[0, 3:]  # display only
    if preview:
        print(f'PLAN ONLY | plane error {board.error:.2f} mm | page scale {board.scale:.3f}'
              f' | pick wait {wait} s | missing: {missing}')
        print('page center XY', board.point((150, 120))[:2].round(2),
              'page mm', (board.scale*np.array([300, 240])).round(1))
        if cfg.get('contact') is None:
            print('UNVERIFIED: nominal height and orientation only')
    def pose(xy, lift):
        return np.r_[board.point(xy, lift), orientation]
    above = pickup_top(cfg)
    via = pose(strokes[0][0], 50) if cfg.get('via') is None else vector(cfg['via'], 6)
    require((via[:3]-board.center)@board.normal >= 30 and angle(via, pose((150, 120), 0)) < .25,
            'via must be above board at writing orientation')
    first = pose(strokes[0][0], 20)
    steps = [('open', None), ('joint approach', above), ('pick', pick), ('grip', None),
             ('lift', above), ('transfer', via), ('approach board', first)]
    for stroke in strokes:
        steps.append(('clear', pose(stroke[0], 10)))
        steps.extend(('stroke', pose(xy, 0 if contact else 5)) for xy in stroke)
        steps.append(('clear', pose(stroke[-1], 10)))
    steps.append(('retract', pose(strokes[-1][-1], 20)))
    if strokes[-1][-1] != strokes[0][0]:
        steps.append(('return above board', first))
    steps.extend([('transfer', via), ('approach', above), ('replace', pick),
                  ('release', None), ('lift', above), ('home', start)])
    previous = start
    if cfg.get('minimum') is not None and cfg.get('maximum') is not None:
        low, high = (vector(cfg[k], 3) for k in ('minimum', 'maximum'))
        for p in [start] + [p for _, p in steps if p is not None]:
            require(np.all(low <= p[:3]) and np.all(p[:3] <= high), 'outside TCP limits')
        if cfg.get('contact') is not None:
            require(np.all(low <= anchor[:3]) and np.all(anchor[:3] <= high), 'contact outside TCP limits')
    for label, p in steps:
        if p is not None:
            board.guard(previous, p)
            require(np.linalg.norm(previous[:3]-p[:3]) <= 500 and
                    angle(previous, p) <= 45, 'excessive travel: '+label)
            previous = p
    return steps
