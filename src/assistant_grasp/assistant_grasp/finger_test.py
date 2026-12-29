"""RG2를 폭마다 여닫으며 손끝 높이를 자로 재서 남긴다. **그리퍼가 실제로 움직인다.** 로봇 팔은 움직이지 않는다.

RG2는 닫을수록 손끝이 내려온다. 얇은 물건을 바닥에서 집을 때 손끝이 바닥을 누르지 않게 하려고 잰다.
"""
import json
import time

import numpy as np

from .gripper import fingertip
from .hand_eye import wrist
from .record import read_gripper


def set_width(config, width):
    """약한 힘으로 width(mm)까지 움직이고, 멈춘 뒤의 상태를 반환한다."""
    from pymodbus.client import ModbusTcpClient
    client = ModbusTcpClient(config['host'], port=config['port'], timeout=1, retries=0)
    try:
        if not client.connect() or client.write_registers(
                address=0, values=[round(config['force'] * 10), round(width * 10), 16], slave=65).isError():
            raise RuntimeError('그리퍼에 명령하지 못했습니다')
    finally:
        client.close()
    for _ in range(30):
        time.sleep(.2)
        state = read_gripper(config)
        if state and not state['busy']:
            return state
    raise RuntimeError('그리퍼가 멈췄는지 확인하지 못했습니다')


def table(rows):
    """잰 [(폭, 바닥까지의 높이)]를 닫혔을 때가 0인 {폭: 손끝이 나온 거리}로 바꾼다."""
    rows = sorted(rows)
    return {round(width, 1): round(rows[0][1] - height, 1) for width, height in rows}


def measure(joints, config, folder, ask, shoot, move=set_width):
    """폭마다 묻고, 움직이고, 찍고, 잰 높이를 받아 folder에 남긴다. 그만두면 False다."""
    hand, tool = config['gripper'], wrist(joints)
    if tool[2, 2] > -.995:
        raise RuntimeError('그리퍼가 똑바로 아래를 보지 않습니다. HOME에서 재세요')
    high = (tool @ [0, 0, 209, 1])[2]
    if high < hand['min_height']:
        raise RuntimeError(f'손끝이 {high:.0f} mm로 낮습니다. 닫으면 더 내려오므로 HOME에서 재세요')
    rows = []
    for width in hand['widths']:
        if ask(f'\n그리퍼를 {width} mm로 움직입니다. 손과 물건을 빼고 Enter (다른 글자를 적으면 그만두기): '):
            return False
        state = move(hand, width)
        print(f'  폭 {state["width_mm"]} mm에서 멈췄습니다')
        if state['gripped']:
            raise RuntimeError('무언가를 잡았습니다. 손가락 사이를 비우고 다시 하세요')
        shoot(f'폭 {width}')
        while True:
            answer = ask('  자를 세워 손끝에서 바로 아래 바닥까지 재고 mm로 적으세요. 예) 187.5 (q는 그만두기): ')
            if answer == 'q':
                return False
            try:
                height = float(answer)
            except ValueError:
                continue
            if 0 < height < 400:
                break
        rows.append((max(state['width_mm'], 0), height))
    result = table(rows)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'fingertip.json').write_text(json.dumps(
        {'joints_deg': np.round(joints, 3).tolist(), 'tcp_height_mm': round(float(high), 1), 'rows': rows,
         'fingertip': result}, ensure_ascii=False, indent=1), encoding='utf-8')
    print('\n  폭(mm)  잰 높이  활짝 열었을 때보다 내려온 거리  모델 계산')
    widest = max(result)
    for width, height in sorted(rows, reverse=True):
        print(f'  {width:6.1f}  {height:7.1f}  {result[round(width, 1)] - result[widest]:12.1f}'
              f'  {fingertip(width) - fingertip(widest):24.1f}')
    print(f'  저장한 곳: {folder / "fingertip.json"}')
    if not ask('\n끝났습니다. 그리퍼를 다시 활짝 열려면 손을 빼고 Enter (다른 글자면 그대로 두기): '):
        move(hand, hand['widths'][0])
    return True
