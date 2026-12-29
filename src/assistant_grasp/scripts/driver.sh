#!/usr/bin/env bash
# 실제 로봇과 RG2의 드라이버를 켠다. 로봇 옆에 사람이 있을 때만 실행한다. 끌 때는 Ctrl+C.
set -eo pipefail
cd "$(dirname "$0")/.."
source env.bash
ROBOT=192.168.1.100
# 랜선으로 바로 이어졌을 때만 켠다. 공유기를 거치면(via) 같은 주소의 다른 기기일 수 있다.
if ip route get "$ROBOT" | grep -q ' via ' || ! ping -c 1 -W 1 "$ROBOT" > /dev/null; then
    echo "로봇($ROBOT)과 랜선으로 연결되지 않았습니다. 랜선과 유선 네트워크를 확인하세요"
    exit 1
fi
exec ros2 launch m0609_rg2_bringup bringup.launch.py mode:=real host:="$ROBOT" port:=12345 "$@"
