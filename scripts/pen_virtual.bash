#!/usr/bin/env bash
# 실물 없이 노트북의 가상 M0609로 판서를 시험한다. Docker와 그래픽 화면이 필요하다.
# 터미널 1: bash scripts/pen_virtual.bash start
# 터미널 2: bash scripts/pen_virtual.bash 'x^2 = 9' 'x = 3'
source "$HOME/cobot2_ws/scripts/pen_env.bash" || exit 1
export ROS_DOMAIN_ID=197 ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST ROS_HOME="$HOME/.ros_cobot_virtual"
[[ $# -gt 0 ]] || { sed -n '2,4p' "$0"; exit 2; }
if [[ $1 == start ]]; then
    if pgrep -f 'pen_bringup.launch.py.*mode:=real' >/dev/null; then
        echo "실물 브링업이 켜져 있습니다. CPU 과부하를 막기 위해 먼저 종료하세요."; exit 1
    fi
    exec ros2 launch assistant_robot pen_bringup.launch.py mode:=virtual host:=127.0.0.1 port:=12345 camera:=false rviz:=true
fi
exec python3 -m assistant_robot.pen_virtual -- "$@"
