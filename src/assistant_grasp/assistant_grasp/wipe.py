"""쥔 보드마카 지우개를 판에 일정한 힘으로 누르며 좌우로 문지른다. **실제 로봇이 움직인다.**

위아래는 힘으로, 나머지 방향은 위치로 제어한다. 판 높이를 몇 mm 잘못 알아도 누르는 힘은 같다. 무슨 일이 있어도 끝날 때는
힘 제어를 풀고, 예상보다 깊이 내려가면 판이 없는 것으로 보고 멈춘다.
"""
import time

import numpy as np

from .reach import hand_of

BASE = 0                                             # 두산의 DR_BASE
SOFT = [2000., 2000., 500., 200., 200., 200.]        # 방향마다의 뻣뻣함(N/m, N·m/rad). 두산 예제 값의 안쪽이다.


class Wiper:
    """힘 제어를 켜고 끄며 한 줄씩 문지른다."""

    def __init__(self, arm, config, log=lambda *_, **__: None):
        """arm은 드라이버 연결, config는 capture.yaml의 wipe 절, log는 기록 함수다."""
        self.arm, self.config, self.log = arm, config, log

    def tip(self):
        """지금 손끝의 위치(mm)를 관절 각도로 계산한다."""
        return hand_of(np.radians(self.arm.joints())[None])[0][:3, 3]

    def line(self, move, speed):
        """손 방향을 그대로 두고 move(mm)만큼 곧게 간다."""
        from dsr_msgs2 import srv
        far = float(np.linalg.norm(move))
        if far < .3:
            return
        try:
            self.arm.call('motion/move_line', srv.MoveLine, wait=far / speed * 2 + 10, pos=[*map(float, move), 0., 0., 0.],
                          vel=[float(speed), 20.], acc=[float(speed * 2), 40.], ref=BASE, mode=1)
        except BaseException:                                        # Ctrl+C를 눌러도 로봇은 혼자 계속 가므로 정지를 요청한다.
            self.arm.call('motion/move_stop', srv.MoveStop, stop_mode=1)
            raise

    def free(self):
        """힘 제어를 푼다. 하나가 실패해도 나머지를 마저 푼다."""
        from dsr_msgs2 import srv
        failed = []
        for name, kind, values in (('force/release_force', srv.ReleaseForce, {'time': .5}),
                                   ('force/release_compliance_ctrl', srv.ReleaseComplianceCtrl, {})):
            try:
                self.arm.call(name, kind, **values)
            except RuntimeError as error:
                failed.append(str(error))
        if failed:
            raise RuntimeError(f'힘 제어를 풀지 못했습니다. 비상정지를 누르세요: {failed}')

    def rub(self, stroke, speed):
        """지금 자리에서 눌러 stroke(y 방향 mm)만큼 갔다 오기를 되풀이한 뒤 들어 올린다. 잰 (높이, 누른 힘)을 반환한다."""
        from dsr_msgs2 import srv
        begin, seen = self.tip(), []
        self.arm.call('force/task_compliance_ctrl', srv.TaskComplianceCtrl, stx=SOFT, ref=BASE, time=.5)
        try:
            self.arm.call('force/set_desired_force', srv.SetDesiredForce, fd=[0., 0., -float(self.config['force']), 0., 0., 0.],
                          dir=[0, 0, 1, 0, 0, 0], ref=BASE, time=1., mod=0)
            time.sleep(self.config['settle'])
            self.check(begin, seen)
            for _ in range(self.config['trips']):
                for side in (stroke, -stroke):
                    self.line((0, side, 0), speed)
                    self.check(begin, seen)
        finally:
            self.free()
        self.line((0, 0, self.config['lift']), speed)
        return seen

    def check(self, begin, seen):
        """높이와 힘을 재서 남기고, 너무 내려갔거나 너무 세게 누르면 멈춘다."""
        from dsr_msgs2 import srv
        down = float(begin[2] - self.tip()[2])
        force = list(self.arm.call('aux_control/get_tool_force', srv.GetToolForce, ref=BASE).tool_force)
        seen.append((round(down, 1), round(force[2], 1)))
        self.log('press', down_mm=down, tool_force=force)
        if down > self.config['deepest']:
            raise RuntimeError(f'지우개가 {down:.0f} mm 내려갔습니다. 판이 없거나 지우개를 놓쳤습니다')
        if np.abs(force[:3]).max() > self.config['limit']:
            raise RuntimeError(f'힘이 {np.abs(force[:3]).max():.0f} N으로 너무 셉니다')
