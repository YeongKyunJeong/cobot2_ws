#!/usr/bin/env python3
"""사용자 앞의 지우개를 집어 제자리에 돌려놓는다. 움직이기 전마다 Enter를 기다리며, --auto면 기다리지 않는다.

사용법: python3 scripts/eraser_return.py plan     계산만. 이동 없음
        python3 scripts/eraser_return.py cycle    HOME -> 위치 4에서 집기 -> 3 -> 2 -> 1에 놓기 -> HOME
        python3 scripts/eraser_return.py resume   멈춘 위치에서 이어서 끝까지
        뒤에 --at X Y [회전]을 붙이면 잡는 곳(위치 4)만 바뀐다. resume에도 같은 값을 붙인다
지우개를 잡았는지는 확인하지 않는다(작업자 결정). 빈손이어도 끝까지 간다.
갖다주기는 eraser_give.py
"""
from eraser_give import GRIP, main

# eraser_give.STEPS의 반대 순서. 갈 때도 연필꽂이를 피해 위치 2를 거친다.
STEPS = (
    ('open', 'home', 'home', False, '그리퍼를 96 mm로 엽니다'),
    ('J', 'home', 'lift', False, '위치 2로 갑니다. 가는 길에 물건과 사람이 없어야 합니다'),
    ('L', 'lift', 'carry', False, '지우개 위(위치 3)로 갑니다'),
    ('S', 'carry', 'place', False, '지우개(위치 4)로 내려갑니다'),
    ('close', 'place', 'place', False, GRIP),
    ('S', 'place', 'carry', True, '지우개를 들어 올립니다(위치 3)'),
    ('L', 'carry', 'lift', True, '높이를 유지하며 제자리 위(위치 2)로 옮깁니다'),
    ('S', 'lift', 'grasp', True, '제자리(위치 1)로 내려갑니다'),
    ('open', 'grasp', 'grasp', True, '그리퍼를 96 mm로 열어 지우개를 놓습니다'),
    ('L', 'grasp', 'lift', False, '위로 빠집니다(위치 2)'),
    ('J', 'lift', 'home', False, 'HOME으로 갑니다'),
)


if __name__ == '__main__':
    main(STEPS, __doc__, 'eraser_return', ('place', 'carry'))
