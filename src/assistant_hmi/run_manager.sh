#!/usr/bin/env bash
# 팀의 작업 관리자를 실행한다. 종료는 Ctrl+C. 로봇과 카메라는 쓰지 않는다.
# 기본은 모든 단계가 모의(mock:=true)다. AI 노드와 함께 쓰려면 hybrid:=true를 붙인다.
# --team과 --network의 뜻은 run_server.sh와 같다. 백엔드와 같은 옵션으로 켜야 서로 보인다.
set -eo pipefail
cd "$(dirname "$0")"
if [ ! -f ../../install/setup.bash ]; then
  echo "먼저 저장소 루트에서 colcon build --symlink-install --packages-up-to assistant_manager를 실행하세요." >&2
  exit 1
fi
source ../../install/setup.bash
# 터미널의 ROS 설정 대신 백엔드와 같은 설정을 쓴다.
options=()
arguments=()
for option in "$@"; do
  case "$option" in
    --team|--network) options+=("$option") ;;
    *) arguments+=("$option") ;;
  esac
done
settings=$(python3 -m assistant_hmi.ros_node "${options[@]}")
eval "$settings"
exec ros2 launch assistant_manager manager.launch.py "${arguments[@]:-mock:=true}"
