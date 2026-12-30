#!/usr/bin/env bash
# 저장소 루트의 .env에서 설정을 읽고 백엔드를 실행한다. 종료는 Ctrl+C.
# 옵션이 없으면 실제 로봇의 팀 통신(도메인 50, 같은 네트워크의 다른 PC 포함)에 연결한다.
# --mock       로봇, 카메라, AI 없이 이 PC에서 모든 흐름을 흉내 낸다. ROS도 필요 없다.
# --test       이 PC에서 모의로 켠 팀의 작업 관리자(run_manager.sh)와 연결한다. 도메인 52.
# --book-test  --test에 모의 로봇의 상태까지 보인다. 작업 관리자는 mock:=true book_test:=true로 켠다.
# --network    --test를 여러 PC로 나눠 할 때 붙인다.
# --ros        로그인한 학생이 바뀔 때 ROS 2 노드에 알린다. 다른 옵션과 함께 쓸 수 있다.
set -euo pipefail
cd "$(dirname "$0")"
set -a
source ../../.env
set +a
setup=../../install/setup.bash
for option in "$@"; do
  case "$option" in
    --mock) setup= ;;
    --ros|--test|--book-test|--network|--manager|--team) ;;
    *) echo "모르는 옵션입니다: $option" >&2; exit 1 ;;
  esac
done
if [ -z "$setup" ] && [[ " $* " == *" --ros "* ]]; then
  setup=/opt/ros/jazzy/setup.bash
fi
if [ -n "$setup" ]; then
  if [ ! -f "$setup" ]; then
    echo "먼저 저장소 루트에서 colcon build --symlink-install --packages-up-to assistant_manager를 실행하세요." >&2
    echo "로봇 없이 화면만 보려면 --mock을 붙이세요." >&2
    exit 1
  fi
  set +u   # ROS 설정 파일이 정하지 않은 변수를 쓴다.
  source "$setup"
  set -u
fi
exec ../../.venv/bin/python -m assistant_hmi.server "$@"
