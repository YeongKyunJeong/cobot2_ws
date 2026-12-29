#!/usr/bin/env bash
# D435i를 켠다. 깊이를 색상 영상에 맞춰 함께 보낸다. 끌 때는 Ctrl+C.
set -eo pipefail
cd "$(dirname "$0")/.."
source env.bash
lsusb | grep -q 8086:0b3a || { echo "D435i가 보이지 않습니다. USB 3 포트에 다시 꽂으세요"; exit 1; }
exec ros2 run realsense2_camera realsense2_camera_node --ros-args -r __ns:=/ -r __node:=camera \
    -p enable_color:=true -p enable_depth:=true -p align_depth.enable:=true -p enable_sync:=true \
    -p rgb_camera.color_profile:=1280x720x30 -p depth_module.depth_profile:=848x480x30 \
    -p enable_accel:=false -p enable_gyro:=false "$@"
