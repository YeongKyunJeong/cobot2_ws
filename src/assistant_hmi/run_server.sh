#!/usr/bin/env bash
# 저장소 루트의 .env에서 비밀번호를 읽고 백엔드를 이 PC에서만 실행한다. 종료는 Ctrl+C.
# --ros를 붙이면 로그인한 학생이 바뀔 때 이 PC 안의 ROS 2 노드에 알린다.
set -euo pipefail
cd "$(dirname "$0")"
set -a
source ../../.env
set +a
if [ "${1:-}" = "--ros" ]; then
  set +u   # ROS 설정 파일이 정하지 않은 변수를 쓴다.
  source /opt/ros/jazzy/setup.bash
fi
exec ../../.venv/bin/python -m assistant_hmi.server "$@"
