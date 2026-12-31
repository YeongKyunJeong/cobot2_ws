#!/usr/bin/env bash
# 실제 로봇용 액션 서버를 이 터미널에서 실행한다. **요청이 오면 실제 로봇이 움직인다.**
# 모드 1은 Enter를 기다리지 않고 바로 움직인다. 움직이기 전마다 확인하려면 뒤에 -p real.ask:=true를 붙인다. 모드 2는 언제나 Enter를 기다린다.
# Ctrl+C로 바로 멈출 수 있게 ros2 launch나 백그라운드로 실행하지 않는다.
#
# 사용법: bash scripts/robot_server.bash vision     모드 1(이현석 코드)
#         bash scripts/robot_server.bash grasp      모드 2(정욱 씨 코드)
#         뒤에 -p real.camera:=/camera 처럼 robot_server.yaml의 값을 바꿔 줄 수 있다
# 드라이버와 카메라는 먼저 다른 터미널에서 켜 둔다. 끝낼 때는 Ctrl+C.
cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 1
mode="${1:-}"
if [[ "$mode" != vision && "$mode" != grasp ]]; then
    echo "사용법: bash scripts/robot_server.bash vision 또는 grasp" >&2
    exit 2
fi
shift
source /opt/ros/jazzy/setup.bash || exit 1
source install/setup.bash || exit 1
export ROS_DOMAIN_ID=50 ROS_AUTOMATIC_DISCOVERY_RANGE=SUBNET ROS_HOME="$HOME/.ros_cobot_real"
export RMW_IMPLEMENTATION=rmw_cyclonedds_cpp
if [[ -d .venv-rg2 ]]; then
    export PYTHONPATH="$PWD/.venv-rg2:${PYTHONPATH:-}"
fi
exec ros2 run assistant_robot robot_server --ros-args -r __ns:=/assistant \
    --params-file src/assistant_robot/config/robot_server.yaml \
    -p robot_mode:=real -p control_mode:="$mode" -p real.workspace:="$PWD" "$@"
