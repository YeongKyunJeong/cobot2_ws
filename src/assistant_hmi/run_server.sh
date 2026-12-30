#!/usr/bin/env bash
# 저장소 루트의 .env에서 설정을 읽고 백엔드를 실행한다. 종료는 Ctrl+C.
# --manager는 가짜 대신 팀의 작업 관리자(run_manager.sh)와 연결하고,
# --ros는 로그인한 학생이 바뀔 때 ROS 2 노드에 알린다. 함께 쓸 수 있다.
# 시험용 도메인(52)을 쓰며, --team을 더하면 실제 로봇도 쓰는 팀 도메인(50)을 쓴다.
# --book-test를 더하면 팀의 모의 로봇 상태를 보여 준다. 작업 관리자는 mock:=true book_test:=true로 켠다.
# --network를 더하면 Cyclone DDS가 같은 서브넷의 다른 PC도 탐색한다.
set -euo pipefail
cd "$(dirname "$0")"
set -a
source ../../.env
set +a
for option in "$@"; do
  case "$option" in
    --ros) setup=/opt/ros/jazzy/setup.bash ;;
    --manager) manager=yes ;;
    --team|--network|--book-test) ;;
    *) echo "모르는 옵션입니다: $option" >&2; exit 1 ;;
  esac
done
if [ -n "${manager:-}" ]; then
  setup=../../install/setup.bash
fi
if [ -n "${setup:-}" ]; then
  if [ ! -f "$setup" ]; then
    echo "먼저 저장소 루트에서 colcon build --symlink-install --packages-up-to assistant_manager를 실행하세요." >&2
    exit 1
  fi
  set +u   # ROS 설정 파일이 정하지 않은 변수를 쓴다.
  source "$setup"
fi
exec ../../.venv/bin/python -m assistant_hmi.server "$@"
