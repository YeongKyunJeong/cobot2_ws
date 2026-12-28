"""Fixed-orientation pen. All poses are measured with the same active TCP."""
import numpy as np
from scipy.spatial.transform import Rotation
from .pen_route import pen_strokes
from .pen_board import Board

# 두산 제어기의 movesx 배열 크기(DRFC.h). 드라이버가 개수를 검사하지 않아 여기서 막는다.
MAX_SPLINE_POINT = 100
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


def tip_direction(clock):
    """위에서 본 펜촉의 방향(Base XY 단위벡터). 페이지 위쪽이 12시, 오른쪽이 3시다."""
    turn = np.radians(90-30*float(clock))
    return np.array([np.cos(turn), np.sin(turn), 0.])


def writing_angle(cfg, pose, normal):
    """보드 표면과 펜 축 사이 각도(도). 거치대에서 펜이 Base Z로 곧게 서 있다고 가정한다."""
    pick, now = (Rotation.from_euler('ZYZ', vector(p, 6)[3:], degrees=True)
                 for p in (cfg['pick'], pose))
    axis = (now*pick.inv()).apply([0, 0, 1])
    clock = cfg.get('pen_tip_clock')
    if clock is not None:
        # 설정을 바꾸고 높이를 다시 재지 않았을 때 예전 자세로 쓰는 것을 막는다.
        lean, wanted = -axis[:2]/max(np.linalg.norm(axis[:2]), 1e-9), tip_direction(clock)[:2]
        require(lean @ wanted > np.cos(np.radians(25)), f'펜촉 방향이 설정한 {clock:g}시와 다름. 높이를 다시 측정하세요')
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
    """페이지 중앙의 추정 보드면 위 50 mm. 파지 자세에서 펜촉이 pen_tip_clock 방향을 향하게 기울인다."""
    tilt = 90-float(cfg['writing_angle_deg'])
    pick = Rotation.from_euler('ZYZ', vector(cfg['pick'], 6)[3:], degrees=True)
    # 보드 법선에 펜을 맞춘 뒤 펜 윗부분을 펜촉 반대쪽으로 기울인다. 기본값 3시는 로봇 쪽(-X)이다.
    lean = Rotation.from_rotvec(np.cross([0, 0, 1], -tip_direction(cfg.get('pen_tip_clock') or 3))*np.radians(tilt))
    cross = np.cross([0, 0, 1], board.normal)
    size = np.linalg.norm(cross)
    level = Rotation.from_rotvec(cross/max(size, 1e-12)*np.arctan2(size, board.normal[2]))
    abc = (lean*level*pick).as_euler('ZYZ', degrees=True)
    return np.r_[board.point((150, 120), 50), abc]


def place_pose(cfg):
    """펜을 놓는 자세. 바닥을 누르지 않도록 집은 높이보다 place_lift_mm 위에서 놓아 내려앉게 한다."""
    pose = vector(cfg['pick'], 6).copy()
    lift = float(cfg.get('place_lift_mm', 0.))
    require(0 <= lift <= 5, 'place_lift_mm는 0~5 mm')
    pose[2] += lift
    return pose


def pickup_top(cfg):
    top = vector(cfg['pick'], 6).copy()
    top[2] += 50.
    if cfg.get('above') is not None:
        taught = vector(cfg['above'], 6)
        require(np.linalg.norm(taught[:3]-top[:3]) < .5 and angle(taught, top) < .25,
                'above conflicts with 50 mm lift')
    return top


def waypoints(steps):
    """그리퍼 단계를 빼고, 곡선 단계는 지나가는 점마다 풀어서 자세 목록으로 반환한다."""
    return [pose for _, target in steps if target is not None for pose in np.atleast_2d(target)]


def generate(cfg, home, lines, *, preview=False):
    strokes = pen_strokes(lines, cfg)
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
        if cfg.get('surface'):
            board.level(cfg['surface'])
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
    via = pose(strokes[0][0][0], 50) if cfg.get('via') is None else vector(cfg['via'], 6)
    require((via[:3]-board.center)@board.normal >= 30 and angle(via, pose((150, 120), 0)) < .25,
            'via must be above board at writing orientation')
    begin, finish = strokes[0][0][0], strokes[-1][-1][-1]
    first = pose(begin, 20)
    # 측정한 접촉 높이는 이미 눌린 위치라서, 쓸 때는 보드 법선 방향으로 조금 든다.
    relief = float(cfg.get('contact_lift_mm', 0.))
    require(0 <= relief <= 3, 'contact_lift_mm는 0~3 mm')
    steps = [('open', None), ('joint approach', above), ('pick', pick), ('grip', None),
             ('lift', above), ('transfer', via), ('approach board', first)]
    # 획 사이에 펜을 드는 높이. 낮을수록 천천히 내려오는 구간이 짧아진다.
    up = float(cfg.get('pen_up_mm', 10.))
    require(relief+2 <= up <= 20, 'pen_up_mm는 contact_lift_mm+2 이상 20 mm 이하')
    for stroke in strokes:
        steps.append(('clear', pose(stroke[0][0], up)))
        steps.append(('stroke', pose(stroke[0][0], relief)))
        for section in stroke:
            if len(section) == 2:
                steps.append(('stroke', pose(section[1], relief)))
            else:
                # 현재 위치인 첫 점은 빼고, 지나갈 점들을 한 번에 이어서 보낸다.
                require(len(section) <= MAX_SPLINE_POINT, '곡선 점이 너무 많음')
                steps.append(('curve', np.array([pose(xy, relief) for xy in section[1:]])))
        steps.append(('clear', pose(stroke[-1][-1], up)))
    steps.append(('retract', pose(finish, 20)))
    if finish != begin:
        steps.append(('return above board', first))
    steps.extend([('transfer', via), ('approach', above), ('replace', place_pose(cfg)),
                  ('release', None), ('lift', above), ('home', start)])
    previous = start
    if cfg.get('minimum') is not None and cfg.get('maximum') is not None:
        low, high = (vector(cfg[k], 3) for k in ('minimum', 'maximum'))
        for p in [start, *waypoints(steps)]:
            require(np.all(low <= p[:3]) and np.all(p[:3] <= high), 'outside TCP limits')
        if cfg.get('contact') is not None:
            require(np.all(low <= anchor[:3]) and np.all(anchor[:3] <= high), 'contact outside TCP limits')
    for label, p in steps:
        for p in waypoints([(label, p)]):
            board.guard(previous, p)
            require(np.linalg.norm(previous[:3]-p[:3]) <= 500 and
                    angle(previous, p) <= 45, 'excessive travel: '+label)
            previous = p
    return steps
