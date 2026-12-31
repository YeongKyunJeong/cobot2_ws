#!/usr/bin/env bash
# launch 파일이 프로그램 하나를 켜고, 끝낼 때 안전한 순서로 끄게 한다. 직접 실행하지 않는다.
#
# 사용법: bash scripts/run_part.bash plain 명령...    그냥 켠다
#         bash scripts/run_part.bash app 명령...      창 프로그램을 켠다. Ctrl+C 신호로 닫히지 않아 종료 신호를 보낸다
#         bash scripts/run_part.bash window 명령...   새 창에서 켠다. 키보드 입력(Enter)을 받는 프로그램에 쓴다
#         bash scripts/run_part.bash last 명령...     로봇을 움직이는 프로그램이 모두 끝난 뒤에 끈다. 로봇 드라이버에 쓴다
# launch의 Ctrl+C는 모든 프로그램에 한꺼번에 간다. 드라이버가 먼저 꺼지면 움직이던 로봇에 정지를 보낼 수 없다.
set -m   # 켠 프로그램을 따로 묶어 Ctrl+C가 바로 가지 않게 한다. 아래 stop이 대신 보낸다.
kind="$1"; shift
WAIT=40  # 로봇 프로그램이 멈추고 끝나기를 기다리는 시간(초)
MOVERS='assistant_robot/robot_server |scripts/action_bridge\.py|scripts/page_scan(_wait)?\.py'
stopping=

stop() {   # 끝내라는 신호를 받으면 한 번만 한다.
    [[ -n "$stopping" ]] && return
    stopping=1
    if [[ "$kind" == last ]]; then
        for ((i = 0; i < WAIT * 2; i++)); do pgrep -f "$MOVERS" >/dev/null || break; sleep 0.5; done
        ((i < WAIT * 2)) || echo "로봇 프로그램이 ${WAIT}초 안에 끝나지 않았습니다. 로봇이 멈췄는지 눈으로 확인하세요."
    fi
    signal=INT; [[ "$kind" == app ]] && signal=TERM
    [[ -n "$group" ]] && kill "-$signal" -- "-$group" 2>/dev/null
}
trap stop INT TERM HUP

if [[ "$kind" == window ]]; then
    note=$(mktemp)   # 새 창의 프로세스 번호를 받는다.
    # 스스로 끝나면 이유를 읽을 수 있게 창을 남긴다.
    gnome-terminal --title "로봇 서버" -- bash -c '
        echo $$ > "$1"; shift; unset CYCLONEDDS_URI; trap "quit=1" INT
        "$@"
        [[ -n "$quit" ]] || read -rp "끝났습니다. 위 내용을 확인하고 Enter를 누르면 창을 닫습니다."' window "$note" "$@" || exit 1
    for ((i = 0; i < 40; i++)); do [[ -s "$note" ]] && break; sleep 0.25; done
    group=$(<"$note"); rm -f "$note"
    [[ -n "$group" ]] || { echo "새 창을 열지 못했습니다."; exit 1; }
    [[ -z "$stopping" ]] || kill -INT -- "-$group" 2>/dev/null   # 창이 열리는 동안 끝내라는 신호가 왔다.
else
    "$@" </dev/null &
    group=$!
fi
while kill -0 -- "-$group" 2>/dev/null; do sleep 0.3; done
[[ "$kind" == window ]] || { wait "$group"; code=$?; }
[[ -n "$stopping" ]] && exit 0
exit "${code:-0}"
