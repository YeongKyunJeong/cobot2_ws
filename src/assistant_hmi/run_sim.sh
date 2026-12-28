#!/usr/bin/env bash
# Gazebo 모의 환경과 백엔드를 함께 켠다. 종료는 Ctrl+C. 관리자 앱은 다른 터미널에서 run_operator.sh로 켠다.
# --no-window는 창 없이, --ros는 로그인한 학생이 바뀔 때 이 PC 안의 ROS 2 노드에 알린다.
# 로봇의 움직임은 이 PC 안의 Gazebo에만 그리므로 실제 로봇에는 아무것도 보내지 않는다.
set -eo pipefail
cd "$(dirname "$0")"
source /opt/ros/jazzy/setup.bash
set -a
source ../../.env
set +a
export GZ_IP=127.0.0.1 GZ_PARTITION="assistant_hmi_$USER"
python=../../.venv/bin/python
world=$("$python" -m assistant_hmi.sim_scene)
view=(--gui-config "$PWD/config/gazebo_gui.config")
options=()
for option in "$@"; do
  case "$option" in
    --no-window) view=(-s) ;;
    --ros) options+=(--ros) ;;
    *) echo "모르는 옵션입니다: $option" >&2; exit 1 ;;
  esac
done
setsid gz sim -r "$world" "${view[@]}" &
gazebo=$!
trap 'kill -- -"$gazebo" 2>/dev/null || true' EXIT
"$python" -m assistant_hmi.server --sim "${options[@]}"
