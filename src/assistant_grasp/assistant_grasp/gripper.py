"""RG2를 여닫을 때 달라지는 손끝 위치를 계산한다. 그리퍼에는 접근하지 않는다.

RG2의 손가락은 원을 그리며 벌어져, 닫을수록 손끝이 앞으로 나온다. 로봇이 아는 끝점(TCP)은 그대로이므로
잡는 높이를 이만큼 바꿔야 한다. 입력과 출력은 mm다.
"""
import numpy as np

BAR = 55.0        # 손가락을 벌리는 막대의 길이. RG2 공개 모델의 값
OFFSET = -4.43    # 다 닫혔을 때 막대가 벌어져 있는 거리. RG2 드라이버의 값(-2.57)과 등록된 손끝 두께(7)로 구했고, 실물 사진과 1mm쯤 차이 났다.


def fingertip(width, measured=None):
    """열린 폭에서 손끝이 앞으로 나온 거리를 반환한다. 닫혔을 때가 0이고 열면 음수다.

    measured는 실제로 잰 {폭: 거리}다. 두 개 이상 있으면 모델 대신 그 사이를 이어 쓴다.
    """
    if measured and len(measured) >= 2:
        known = sorted((float(key), float(value)) for key, value in measured.items())
        if not known[0][0] <= width <= known[-1][0]:
            raise ValueError(f'손끝을 잰 범위 밖의 폭입니다: {width} mm')
        return float(np.interp(width, *zip(*known)))
    side = (OFFSET - width / 2) / BAR
    if not 0 <= width or side < -1:
        raise ValueError(f'RG2로 만들 수 없는 폭입니다: {width} mm')
    return float(BAR * (np.sqrt(1 - side ** 2) - np.sqrt(1 - (OFFSET / BAR) ** 2)))


def closing_push(open_width, closed_width, measured=None):
    """열린 폭에서 닫힌 폭까지 닫는 동안 손끝이 더 나아가는 거리를 반환한다."""
    return fingertip(closed_width, measured) - fingertip(open_width, measured)
