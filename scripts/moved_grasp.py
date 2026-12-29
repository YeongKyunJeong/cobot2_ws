"""위치 1(잡는 곳)이 바뀌었을 때 위치 2(그 위)를 다시 만든다. 나머지 위치와 저장 파일은 바꾸지 않는다. 이동 명령은 없다."""
import numpy as np

HOLDER_GAP_MM = 100.  # 새 경로가 연필꽂이 중심에서 떨어져야 하는 수평 거리. 저장한 경로가 원래 더 가까우면 그 거리까지만 허용한다.


def add_option(parser):
    parser.add_argument('--at', type=float, nargs='+', metavar='값',
                        help='잡는 곳을 바꾼다: X Y [회전]. 베이스 기준 mm, 저장한 각도에서 더 돌릴 도')


def moved(poses, grasp, lift, at):
    """잡는 자세를 at=(X, Y[, 회전 도])로 옮긴 poses 사본을 만든다.

    높이와 기울기는 저장한 값을 쓴다. 위치 2는 새 위치 1에서 저장한 높이 차이만큼 곧게 올라간 곳이다.
    집게는 180도 돌아도 같으므로 회전은 -90~90도로 줄인다.
    """
    at = np.asarray(at, float)
    if at.shape not in ((2,), (3,)) or not np.isfinite(at).all():
        raise ValueError('--at은 X Y 또는 X Y 회전')
    turn = (at[2]+90) % 180-90 if len(at) == 3 else 0.
    low = np.array(poses[grasp]['tcp_base_mm_deg'], float)
    rise = poses[lift]['tcp_base_mm_deg'][2]-low[2]
    low[:2] = at[:2]
    low[3] = (low[3]+turn+180) % 360-180  # ZYZ의 첫 각은 베이스 Z축 회전이다.
    result = dict(poses)
    # 새 자세에는 찍은 관절값이 없다.
    result[grasp] = dict(poses[grasp], tcp_base_mm_deg=low.tolist(), joints_deg=None)
    result[lift] = dict(poses[lift], tcp_base_mm_deg=(low+[0, 0, rise, 0, 0, 0]).tolist(), joints_deg=None)
    print(f'바꾼 위치 1: {low[:3].round(1).tolist()}, 회전 {turn:.0f}도. 위치 2는 그 위 {rise:.0f} mm')
    return result


def gap(points, holder, fk):
    """[(동작, 시작 (TCP, 관절), 끝)] 구간들이 연필꽂이 중심과 가장 가까운 수평 거리(mm)를 구간별로 구한다."""
    found = []
    for action, (start, qa), (end, qb) in points:
        if action == 'J':
            path = np.array([fk(q)[:2] for q in np.linspace(qa, qb, 21)])
        else:
            path = np.linspace(start[:2], end[:2], 101)
        found.append(float(np.linalg.norm(path-np.asarray(holder)[:2], axis=1).min()))
    return found


def check_holder(arm, poses, points, steps, prefix, changed):
    """바뀐 위치를 지나는 구간이 저장한 경로보다 연필꽂이에 가까워지면 멈춘다."""
    from dsr_msgs2 import srv
    from assistant_robot.pen_path import require

    def fk(q):
        return np.array(arm.call('motion/fkin', srv.Fkin, pos=[float(v) for v in q], ref=0).conv_posx)

    def taught(name):
        if name == 'home':
            return points['home']
        saved = poses[prefix+name]
        return np.array(saved['tcp_base_mm_deg'], float), np.array(saved['joints_deg'], float)
    legs = [s for s in steps if s[1] != s[2] and {s[1], s[2]} & set(changed)]
    new = gap([(s[0], points[s[1]], points[s[2]]) for s in legs], poses['pen_grasp']['tcp_base_mm_deg'], fk)
    old = gap([(s[0], taught(s[1]), taught(s[2])) for s in legs], poses['pen_grasp']['tcp_base_mm_deg'], fk)
    for step, near, before in zip(legs, new, old):
        require(near >= min(HOLDER_GAP_MM, before-5),
                f'{step[1]} -> {step[2]} 연필꽂이와 가까움: {near:.0f} mm (저장한 경로 {before:.0f} mm)')
