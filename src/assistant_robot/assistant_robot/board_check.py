"""판서 요청의 수식을 로봇의 글씨체로 쓸 수 있는지 마카를 집기 전에 검사한다. 장비와 ROS 통신을 쓰지 않는다.

실제 경로, 보드 범위, 팔이 닿는지는 scripts/board_write.py가 실측 설정으로 한 번 더 검사한다.
"""
from .math_font import write_math

CODES = {'EMPTY_LINE': ('EMPTY_BOARD_LINES', '판서할 줄이 비어 있습니다.'),
         'OUT_OF_BOARD': ('BOARD_BOUNDS_EXCEEDED', '수식이 보드보다 큽니다.')}


def check_lines(lines):
    """쓸 수 없는 수식이면 (코드, 이유)를, 쓸 수 있으면 None을 반환한다. 목표를 받을 때 호출한다."""
    try:
        write_math(list(lines))
    except ValueError as error:
        return CODES.get(str(error), ('UNSUPPORTED_GLYPH', f'쓸 수 없는 글자나 수식이 있습니다: {error}'))
    return None
