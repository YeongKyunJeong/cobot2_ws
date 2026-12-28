#!/usr/bin/env bash
# HOME에서 펜 집기 → 판서 → 반납 → HOME을 한 번에 실행한다. 확인 질문 없이 실제 로봇이 움직인다.
# 사용법: bash scripts/pen_write.bash 123        여러 줄: bash scripts/pen_write.bash '2x=10' 'x=5'
source "$HOME/cobot2_ws/scripts/pen_env.bash" || exit 1
[[ $# -gt 0 ]] || set -- 123
PEN=install/assistant_robot/lib/assistant_robot/pen_real

run() {
    echo; echo "=== $1 ==="
    "$PEN" "$@" && return
    echo; echo "[$1] 실패. 멈췄습니다. 그리퍼를 열지 말고 현장 상태를 확인하세요."
    exit 1
}

# 펜을 집기 전에 문구, 판 범위, 설정, HOME과 그리퍼 상태를 먼저 검사한다.
run --preflight -- "$@"
begin=$SECONDS
run --pick_pen
run --lift_pen
run --write_pen -- "$@"
run --return_pen
echo; echo "한 사이클 완료 ($((SECONDS-begin))초)"
