"""정해 둔 자세로 로봇을 천천히 옮기며 자세마다 한 장씩 찍는다. **실제 로봇이 움직인다.**

한 번 움직일 때마다 사람이 Enter를 눌러야 한다. 관절 이동만 쓰고 그리퍼는 건드리지 않는다. 관절 회전량과
손끝 높이는 미리 검사하지만 팔이 책꽂이나 사람에 닿는지는 검사하지 못하므로 현장에서 눈으로 본다.
"""
import time

import numpy as np

from assistant_hmi.arm import TOOL, Unreachable, frames, pose, solve


def camera_goal(aim, view, guess, home):
    """aim을 보는 카메라 자세가 되도록 하는 TCP 자세(4×4, m)를 반환한다. 회전은 HOME의 손목 방향이 기준이다."""
    distance, tilt, side, roll = view
    tilt, side, roll = np.radians([tilt, side, roll])
    back = np.array([np.sin(tilt) * np.cos(side), np.sin(tilt) * np.sin(side), np.cos(tilt)])
    z = -back                                                   # 카메라가 보는 방향 = 손끝 방향
    ahead = frames(np.radians(home))[5][:3, 0]
    x = np.array([[np.cos(roll), -np.sin(roll), 0], [np.sin(roll), np.cos(roll), 0], [0, 0, 1]]) @ ahead
    x -= z * (x @ z)
    x /= np.linalg.norm(x)
    turn = np.c_[x, np.cross(z, x), z]
    camera = np.array(aim) + back * distance
    return pose((camera - turn @ guess['position']) / 1000, turn) @ pose((0, 0, TOOL))


def nearest(goal, home):
    """goal 자세가 되는 관절 각도(도) 가운데 HOME에서 가장 적게 도는 것을 반환한다."""
    front = np.degrees(np.arctan2(goal[1, 3], goal[0, 3]))
    found = []
    for tilt in (0, 25, -25):
        for wrist in (90, 60, 120):
            for roll in (0, 90, -90):
                try:
                    joints = np.degrees(solve(goal, np.radians([front, tilt, 90, 0, wrist, roll])))
                except Unreachable:
                    continue
                joints = home + (joints - home + 180) % 360 - 180
                if 0 < joints[2] < 145:
                    found.append(joints)
    if not found:
        raise Unreachable('팔이 닿지 않는 위치입니다')
    return min(found, key=lambda joints: np.abs(joints - home).max())


def check(start, goal, limits):
    """관절 이동을 1도마다 계산해 회전량과 손끝 높이를 검사한다. 문제가 있으면 이유를 반환한다."""
    turns = np.abs(np.subtract(goal, start))
    joint = int((turns / limits['max_turn_deg']).argmax())       # 제한에 가장 가까운 관절
    turn = turns[joint]
    if turn > limits['max_turn_deg'][joint]:
        return f'{joint + 1}번 관절이 한 번에 {turn:.0f}도를 돕니다(지금 {start[joint]:.0f}도, 목표 {goal[joint]:.0f}도)'
    steps = np.linspace(start, goal, int(np.ceil(turns.max())) + 2)
    low = min(frames(np.radians(q))[-1][2, 3] for q in steps) * 1000
    return f'손끝이 {low:.0f} mm까지 내려갑니다' if low < limits['min_tcp_z'] else ''


def make_plan(config):
    """갈 수 있는 자세만 모아 [(이름, 관절 각도)]와 뺀 자세의 이유를 반환한다. 처음과 끝은 HOME이다."""
    limits, tour = config['move'], config['tour']
    home = [float(value) for value in limits['home']]
    route, skipped = [('home', home)], []
    goals = [('desk_all', limits['desk_all'])]
    for number, view in enumerate(tour['views'], 1):
        name = f'view_{number:02d}'
        try:
            goals.append((name, nearest(camera_goal(tour['aim'], view, config['camera_guess'], home), np.array(home))))
        except Unreachable:
            skipped.append((name, '팔이 닿지 않습니다'))
    for name, joints in goals:
        joints = [float(value) for value in joints]
        # 다음 자세로 바로 갈 수 있고, 그곳에서 HOME으로도 돌아올 수 있어야 한다.
        low = frames(np.radians(joints))[-1][2, 3] * 1000
        reason = (f'찍는 자세의 손끝이 {low:.0f} mm로 낮습니다' if low < limits['min_shot_z'] else '') \
            or check(route[-1][1], joints, limits) or check(joints, home, limits)
        if reason:
            skipped.append((name, reason))
        else:
            route.append((name, joints))
    return [*route, ('home', home)], skipped


STATES = {0: '초기화 중', 1: '대기', 2: '움직이는 중', 3: '서보 꺼짐', 4: '직접교시 중', 5: '안전 정지', 6: '비상정지',
          7: '원점 맞추는 중', 8: '복구 모드', 9: '안전 정지 2', 10: '서보 꺼짐 2', 15: '준비 안 됨'}


class Arm:
    """두산 드라이버의 상태 확인, 관절 이동, 정지만 쓰는 연결이다."""

    def __init__(self, node, config):
        """드라이버의 서비스 이름과 이동 제한을 보관한다."""
        self.node, self.config, self.clients = node, config, {}

    def call(self, name, kind, wait=5, **values):
        """드라이버에 요청하고 답을 반환한다. 답이 없거나 실패면 예외를 낸다."""
        import rclpy
        full = self.config['driver'] + name
        client = self.clients.setdefault(name, self.node.create_client(kind, full))
        if not client.wait_for_service(timeout_sec=5):
            raise RuntimeError(f'드라이버의 {name}이 보이지 않습니다')
        if self.node.count_services(full) != 1:
            raise RuntimeError('같은 이름의 드라이버가 둘 이상입니다. 하나만 켜세요')
        future = client.call_async(kind.Request(**values))
        rclpy.spin_until_future_complete(self.node, future, timeout_sec=wait)
        if not future.done() or not future.result().success:
            raise RuntimeError(f'{name} 요청이 실패했거나 답이 없습니다')
        return future.result()

    def joints(self):
        """현재 관절 각도(도)를 읽는다."""
        from dsr_msgs2 import srv
        return np.array(self.call('aux_control/get_current_posj', srv.GetCurrentPosj).pos, float)

    def alive(self):
        """드라이버의 관절 읽기 서비스가 준비됐으면 True를 반환한다."""
        return self.node.count_services(self.config['driver'] + 'aux_control/get_current_posj') > 0

    def manual(self):
        """직접교시를 할 수 있는 수동 모드면 True를 반환한다."""
        from dsr_msgs2 import srv
        return self.call('system/get_robot_mode', srv.GetRobotMode).robot_mode == 0

    def set_manual(self, manual):
        """수동 모드나 자동 모드로 바꾸고 바뀌었는지 확인한다. 모드만 바뀌고 로봇은 움직이지 않는다."""
        from dsr_msgs2 import srv
        try:
            self.call('system/set_robot_mode', srv.SetRobotMode, robot_mode=0 if manual else 1)
        except RuntimeError as error:
            raise RuntimeError(f'{error}. 로봇 상태: {self.state()}. 펜던트에서 알람을 풀고 서보를 켠 뒤 r을 누르세요')
        for _ in range(20):
            if self.manual() == manual:
                return
            time.sleep(0.1)
        raise RuntimeError(f'로봇 모드가 바뀌지 않았습니다. 로봇 상태: {self.state()}')

    def state(self):
        """로봇 상태를 사람이 읽을 말로 반환한다."""
        from dsr_msgs2 import srv
        number = self.call('system/get_robot_state', srv.GetRobotState).robot_state
        return STATES.get(number, f'기타({number})')

    def ready(self, expected):
        """움직여도 되는 상태이고 예상한 자세에 있는지 확인한다."""
        from dsr_msgs2 import srv
        if (state := self.state()) != '대기':
            raise RuntimeError(f'로봇이 대기 상태가 아닙니다(지금: {state}). 펜던트에서 알람과 서보를 확인하세요')
        if self.call('system/get_robot_mode', srv.GetRobotMode).robot_mode != 1:
            raise RuntimeError('로봇이 자동 모드가 아닙니다')
        name = self.call('tcp/get_current_tcp', srv.GetCurrentTcp).info
        if name != self.config['tcp_name']:
            raise RuntimeError(f'TCP가 {name}입니다. {self.config["tcp_name"]}이어야 합니다')
        # 툴 무게가 빠져 있으면 직접 교시 때 팔이 처지고, 힘을 재는 동작이 모두 틀어진다.
        name = self.call('tool/get_current_tool', srv.GetCurrentTool).info
        if not name.strip() or self.config['tool_name'] not in ('', name):
            raise RuntimeError(f'툴 무게가 {name or "비어 있음"}입니다. 펜던트에서 그리퍼에 맞는 툴 무게를 고르세요')
        if np.abs(self.joints() - expected).max() > 0.5:
            raise RuntimeError('로봇이 예상한 자세에 있지 않습니다. HOME으로 옮긴 뒤 다시 시작하세요')

    def move(self, start, goal, speed=None):
        """확인을 마친 뒤 goal로 천천히 간다. speed(도/초)가 없으면 설정값을 쓴다. 중간에 문제가 생기거나 Ctrl+C를 누르면 정지를 요청한다."""
        from dsr_msgs2 import srv
        limits = self.config['move']
        speed = speed or limits['speed_deg_s']
        self.ready(start)
        turn = np.abs(np.subtract(goal, start)).max()
        if turn / speed > 3:                                    # 짧은 이동이 이어질 때 화면이 넘치지 않게 한다.
            print(f'  로봇이 움직이는 중입니다 (약 {turn / speed + 1:.0f}초). 멈추려면 Ctrl+C, 위험하면 비상정지', flush=True)
        try:
            self.call('motion/move_joint', srv.MoveJoint, wait=turn / speed * 2 + 10,
                      pos=list(goal), vel=float(speed), acc=float(limits['acc_deg_s2']))
        except BaseException:
            try:
                self.call('motion/move_stop', srv.MoveStop, stop_mode=1)
                print('정지를 요청했습니다. 로봇이 멈췄는지 확인하세요')
            except BaseException:
                print('정지 요청에 답이 없습니다. 비상정지를 누르세요')
            raise
        if np.abs(self.joints() - goal).max() > 0.5:
            raise RuntimeError('목표 자세에 도착하지 않았습니다')


def lift(start, home, limits, step=.02, most=.3):
    """손끝이 낮아 HOME으로 바로 못 갈 때, 손 방향을 유지하고 위로 똑바로 올리는 관절 자세들을 반환한다. 방법이 없으면 None."""
    tip, path = frames(np.radians(start))[-1], [np.array(start, float)]
    for number in range(1, int(round(most / step)) + 1):
        goal = tip.copy()
        goal[2, 3] += number * step
        try:
            joints = np.degrees(solve(goal, np.radians(path[-1])))
        except Unreachable:
            return None
        joints = path[-1] + (joints - path[-1] + 180) % 360 - 180
        if np.abs(joints - path[-1]).max() > 15:                # 팔이 갑자기 다른 모양으로 바뀌면 쓰지 않는다.
            return None
        path.append(joints)
        if not check(joints, home, limits):
            return path[1:]
    return None


def go_home(arm, config, ask):
    """지금 자세에서 HOME까지 검사하고, 사람이 Enter를 누르면 천천히 간다. 이미 HOME이면 그대로 있는다.

    손끝이 낮으면 먼저 위로 똑바로 올린 뒤 간다.

    HOME에 있으면 True, 사람이 거절했으면 False를 반환한다.
    """
    now, home = arm.joints(), np.array(config['move']['home'], float)
    if np.abs(now - home).max() <= 0.5:
        print('로봇이 HOME에 있습니다')
        return True
    reason, up = check(now, home, config['move']), []
    if '내려' in reason:
        up = lift(now, home, config['move'])
    if reason and not up:
        raise RuntimeError(f'{reason}. 펜던트나 직접교시로 HOME에 가깝게 옮긴 뒤 다시 하세요')
    if up:
        high = (frames(np.radians(up[-1]))[-1][2, 3] - frames(np.radians(now))[-1][2, 3]) * 1000
        print(f'손끝이 낮아서, 먼저 위로 {high:.0f} mm 똑바로 올린 뒤 HOME으로 갑니다')
    if ask('로봇이 HOME으로 움직입니다. 길에 사람과 물건이 없는지 보고, 비상정지에 손을 두고 Enter (다른 글자를 적으면 안 움직임): '
           ).strip():
        print('움직이지 않았습니다')
        return False
    for goal in [*up, home]:
        arm.move(arm.joints(), goal)
    print('HOME에 도착했습니다')
    return True


def show(route, skipped):
    """갈 자세와 뺀 자세를 출력한다."""
    for name, joints in route:
        tip = frames(np.radians(joints))[-1][:3, 3] * 1000
        print(f'  {name:<9} 관절 {np.round(joints).astype(int).tolist()}  손끝 {tip.round().astype(int).tolist()} mm')
    for name, reason in skipped:
        print(f'  뺌 {name}: {reason}')


def tour(arm, recorder, route, ask):
    """자세마다 Enter를 받아 옮기고 찍는다. 찍기에 실패하면 다음으로 넘어가지 않고 다시 묻는다."""
    for (_, start), (name, goal) in zip(route, route[1:]):
        ask(f'\n{name}로 갑니다. 길에 사람과 물건이 없는지 보고, 비상정지에 손을 두고 Enter (그만두려면 Ctrl+C): ')
        arm.move(start, goal)
        time.sleep(1)                                           # 흔들림이 가라앉을 시간
        while name != 'home':
            try:
                recorder.shoot(name, asked=arm.joints())
                break
            except (TimeoutError, ValueError) as error:
                if ask(f'찍지 못했습니다: {error}\nEnter면 다시, s면 건너뛰기: ').strip() == 's':
                    break
