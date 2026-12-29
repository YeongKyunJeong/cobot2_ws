#!/usr/bin/env bash
# 실물 M0609로 펜 집기 → 판서 → 반납 한 사이클을 단계별 확인 후 실행한다. 실제 로봇이 움직인다.
# 사용법: bash scripts/pen_real_cycle.bash [문구] [시작 단계]
# 마카를 바꿨을 때 높이만 다시 재기(쓰지 않음): bash scripts/pen_real_cycle.bash measure [시작 단계]
# 시작 단계: pick lift ready touch back write place home
source "$HOME/cobot2_ws/scripts/pen_env.bash" || exit 1
TEXT=${1:-123}
START=${2:-pick}
CFG=src/assistant_robot/config/pen_real.yaml
PEN=install/assistant_robot/lib/assistant_robot/pen_real
ORDER=(pick lift ready touch back write place home)
[[ $TEXT == measure ]] && ORDER=(pick lift ready touch back place home)
[[ " ${ORDER[*]} " == *" $START "* ]] || { echo "시작 단계: ${ORDER[*]}"; exit 2; }

# 단계 하나를 실행하고, 실패하면 이어서 할 명령을 알려준 뒤 종료한다.
run() {
    "$PEN" "${@:2}" && return
    echo
    echo "[$1] 실패. 다음 단계로 가지 않습니다. 현장 상태를 확인하세요."
    echo "해결 후 이어서: bash scripts/pen_real_cycle.bash '$TEXT' $1"
    exit 1
}
# 작업자가 y를 입력해야만 진행한다.
ask() {
    local answer
    read -r -p ">> $1 [y 입력 후 Enter] " answer
    [[ $answer == y ]] || { echo "중단했습니다. 이어서: bash scripts/pen_real_cycle.bash '$TEXT' $step"; exit 1; }
}

started=0
for step in "${ORDER[@]}"; do
    [[ $step == "$START" ]] && started=1
    ((started)) || continue
    # 보드 다섯 점(surface)을 이미 쟀다면 측정 단계는 건너뛴다. 다시 재려면 measure를 쓴다. 직접 지정한 단계는 실행한다.
    if [[ $TEXT != measure && $step == ready && $START != ready ]] && ! grep -q '^surface: null' "$CFG"; then
        skip=1
    fi
    [[ ${skip:-0} == 1 && $step =~ ^(ready|touch|back)$ ]] && continue
    echo; echo "=== $step ==="
    case $step in
        pick) run pick --check_pick
              ask "HOME에서 펜을 집으러 갑니다. 주변을 비웠나요?"
              run pick --pick_pen ;;
        lift) ask "펜을 제대로 잡았나요? 50 mm 올립니다."
              run lift --lift_pen ;;
        ready) ask "80도로 기울여 보드 중앙 위 50 mm로 이동합니다."
              run ready --board_ready ;;
        touch) ask "순응 제어로 보드 중앙과 네 귀퉁이 높이를 자동 측정합니다. 2~3분 걸립니다. 보드 위에 손이 없나요?"
              run touch --touch_contact ;;
        back) ask "보드 위에서 거치대 위로 돌아갑니다."
              run back --board_back ;;
        write) ask "경로 주변의 팔, 케이블, 거치대 간섭을 확인했나요? 실제로 씁니다."
              sed -i 's/^verified: false/verified: true/' "$CFG"
              run write --write_pen -- "$TEXT" ;;
        place) ask "거치대에 펜을 내려놓습니다."
              run place --place_pen ;;
        home) ask "펜이 거치대에 잘 섰나요? HOME으로 갑니다."
              run home --home_empty ;;
    esac
done
[[ $TEXT == measure ]] && { echo; echo "높이 측정 완료. 쓰기: bash scripts/pen_real_cycle.bash '수식'"; exit; }
echo; echo "한 사이클 완료"
