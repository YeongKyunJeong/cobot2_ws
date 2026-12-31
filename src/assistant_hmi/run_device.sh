#!/usr/bin/env bash
# 학생 웹의 로봇·카메라 버튼이 부르는 실행 파일. 통신 도메인은 백엔드의 것을 그대로 쓴다.
# ./run_device.sh robot   두산 드라이버를 켠다. 켜기만 하고 로봇을 움직이지는 않는다.
# ./run_device.sh camera  D435i를 켠다. 깊이를 컬러 영상에 맞춰 함께 보낸다. 이름은 로봇 스크립트와 같은 /camera/camera다.
set -eo pipefail
cd "$(dirname "$0")"
source /opt/ros/jazzy/setup.bash
case "${1:-}" in
  robot)
    for setup in "${DOOSAN:-}" "$HOME"/ws_cobot_pjt/ws_dsr/install/setup.bash "$HOME"/ws_cobot_pjt/ws_cobot_pjt/ws_dsr/install/setup.bash ../../install/setup.bash; do
      if [ -f "$setup" ] && [ -d "$(dirname "$setup")/m0609_rg2_bringup" ]; then found=$setup; break; fi
    done
    [ -n "${found:-}" ] || { echo "두산 드라이버를 찾을 수 없습니다"; exit 1; }
    source "$found"
    robot=192.168.1.100
    # 랜선으로 바로 이어졌을 때만 켠다. 공유기를 거치면(via) 같은 주소의 다른 기기일 수 있다.
    if ip route get "$robot" | grep -q ' via ' || ! ping -c 1 -W 1 "$robot" > /dev/null; then
      echo "로봇과 랜선으로 연결되지 않았습니다. 랜선과 로봇 전원을 확인하세요"; exit 1
    fi
    exec ros2 launch "$PWD/config/robot.launch.py" mode:=real host:="$robot" port:=12345 ;;
  camera)
    lsusb | grep -q 8086:0b3a || { echo "D435i가 보이지 않습니다. USB 3 포트에 다시 꽂으세요"; exit 1; }
    exec ros2 run realsense2_camera realsense2_camera_node --ros-args -r __ns:=/camera -r __node:=camera \
      -p enable_color:=true -p enable_depth:=true -p align_depth.enable:=true -p enable_sync:=true \
      -p rgb_camera.color_profile:=1280x720x30 -p depth_module.depth_profile:=848x480x30 \
      -p enable_accel:=false -p enable_gyro:=false ;;
  *) echo "robot이나 camera를 적으세요"; exit 1 ;;
esac
