#!/usr/bin/env bash
# HOME에서 펜 집기 → 판서 → 반납 → HOME을 한 번에 실행한다. 확인 질문 없이 실제 로봇이 움직인다.
# 사용법: bash scripts/pen_write.bash 123        여러 줄: bash scripts/pen_write.bash '2x=10' 'x=5'
# 처음 쓰는 문구는 5 mm 띄운 연습을 먼저 하고, 실제로 쓰기 전에 한 번만 묻는다.
source "$HOME/cobot2_ws/scripts/pen_env.bash" || exit 1
[[ $# -gt 0 ]] || set -- 123
PEN=install/assistant_robot/lib/assistant_robot/pen_real

run() {
    echo; echo "=== $1 ==="
    "$PEN" "$@" && return
    echo; echo "[$1] 실패. 멈췄습니다. 그리퍼를 열지 말고 현장 상태를 확인하세요."
    exit 1
}
# 같은 문구와 설정으로 이격 연습을 마쳤는지 확인한다.
practiced() {
    python3 - "$@" <<'PY'
import sys
from pathlib import Path
import yaml
proof = Path('build/pen_board_air.yaml')
cfg = yaml.safe_load(Path('src/assistant_robot/config/pen_real.yaml').read_text())
cfg.pop('air_test_passed')
trial = yaml.safe_load(proof.read_text()) if proof.exists() else {}
sys.exit(not (trial.get('lines') == sys.argv[1:] and trial.get('config') == cfg))
PY
}

# 펜을 집기 전에 문구, 판 범위, 설정, HOME과 그리퍼 상태를 먼저 검사한다.
run --preflight -- "$@"
begin=$SECONDS
run --pick_pen
run --lift_pen
if ! practiced "$@"; then
    run --air_pen -- "$@"
    read -r -p ">> 연습 간격이 정상이었나요? 실제로 씁니다. [y 입력 후 Enter] " answer
    [[ $answer == y ]] || { echo "쓰지 않고 펜을 반납합니다."; run --return_pen; exit 1; }
fi
run --write_pen -- "$@"
run --return_pen
echo; echo "한 사이클 완료 ($((SECONDS-begin))초)"
