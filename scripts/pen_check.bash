#!/usr/bin/env bash
# Read-only checks only. Never open the gripper or start motion here.
source "$HOME/cobot2_ws/scripts/pen_env.bash" || exit 1
result=0
for name in check grip_status check_pick check_camera plan_write check_write; do
    echo "== /pen_server/$name =="
    answer=$(timeout 25 ros2 service call "/pen_server/$name" std_srvs/srv/Trigger '{}') || {
        echo "호출 실패. pen_server와 ROS_DOMAIN_ID를 확인하세요."
        result=1
        continue
    }
    printf '%s\n' "$answer" | tail -1 | cut -c1-450
    [[ "$answer" == *'success=True'* ]] || result=1
done
exit "$result"
