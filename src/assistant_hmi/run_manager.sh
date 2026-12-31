#!/usr/bin/env bash
# 팀의 작업 관리자를 실행한다. 종료는 Ctrl+C. 옵션은 백엔드(run_server.sh)와 똑같이 붙인다.
# 옵션이 없으면 실제 로봇용(도메인 50)으로 작업 관리자, AI, 음성, 채점을 함께 켠다. **요청이 오면 실제 로봇이 움직인다.**
#   로봇 서버와 드라이버는 로봇 PC에서 따로 켠다. scripts/hmi.bash의 voice와 하는 일이 같으므로 둘 중 하나만 켠다.
# --test       이 PC에서 모든 단계를 모의로 한다. 도메인 52. AI 노드와 함께 쓰려면 hybrid:=true를 붙인다.
# --book-test  --test에 모의 로봇의 물건 옮기기까지 한다.
# --network    --test를 여러 PC로 나눠 할 때 붙인다.
# 그 밖의 이름:=값은 launch에 그대로 전한다. 예: grade:=false
set -eo pipefail
cd "$(dirname "$0")"
if [ ! -f ../../install/setup.bash ]; then
  echo "먼저 저장소 루트에서 colcon build --symlink-install --packages-up-to assistant_ai assistant_manager를 실행하세요." >&2
  exit 1
fi
source ../../install/setup.bash
options=()
arguments=()
test=
for option in "$@"; do
  case "$option" in
    --test) test=(mock:=true) ;;
    --book-test) test=(mock:=true book_test:=true) ;;
    --network|--team) ;;
    *:=*) arguments+=("$option"); continue ;;
    *) echo "모르는 옵션입니다: $option" >&2; exit 1 ;;
  esac
  options+=("$option")
done
# 터미널의 ROS 설정 대신 백엔드와 같은 설정을 쓴다.
settings=$(python3 -m assistant_hmi.ros_node "${options[@]}")
eval "$settings"
if [ -n "$test" ]; then
  exec ros2 launch assistant_manager manager.launch.py "${arguments[@]:-${test[@]}}"
fi
if pgrep -f 'assistant_manager/task_manager ' > /dev/null; then
  echo "작업 관리자가 이미 켜져 있습니다. 둘을 켜면 로봇이 요청을 두 번 받을 수 있습니다." >&2
  exit 1
fi
cd ../..   # 채점할 사진과 채점용 파이썬을 저장소 루트에서 찾는다.
grade=true
if [ ! -x .venv-vlm/bin/python ]; then
  grade=false
  echo "이 PC에는 채점용 환경(.venv-vlm)이 없어 채점은 빼고 켭니다." >&2
fi
exec ros2 launch assistant_manager voice_robot.launch.py robot_mode:=real control_mode:=vision \
  robot_server:=false voice:=true grade:="$grade" "${arguments[@]}"
