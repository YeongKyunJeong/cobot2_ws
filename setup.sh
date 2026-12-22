#!/usr/bin/env bash
# Run from any directory. Keep environment changes inside this process.
set -eo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
case "${1:-}" in
  ""|--install-deps|--check) ;;
  *) echo "Usage: bash setup.sh [--install-deps|--check]" >&2; exit 2 ;;
esac
if [[ ! -r /opt/ros/jazzy/setup.bash ]]; then
  echo "Ubuntu 24.04에 ROS 2 Jazzy Desktop을 먼저 설치하세요." >&2
  exit 1
fi
unset PYTHONPATH AMENT_PREFIX_PATH CMAKE_PREFIX_PATH COLCON_PREFIX_PATH
source /opt/ros/jazzy/setup.bash

if [[ ${1:-} != --check ]]; then
  git submodule update --init --recursive
fi
for path in src/doosan-robot2 src/onrobot-ros2 external/m0609_rg2_integration; do
  if [[ ! -e "$path/.git" || $(git -C "$path" rev-parse HEAD) != $(git rev-parse ":$path") ]]; then
    echo "서브모듈 확인 필요: $path" >&2
    exit 1
  fi
done
test -f src/m0609_rg2_bringup/package.xml || { echo "Bringup 링크를 확인하세요." >&2; exit 1; }

deps=(--from-paths src --ignore-src --rosdistro jazzy
      --skip-keys="librealsense2 message_generation message_runtime")
if [[ ${1:-} == --install-deps ]]; then
  sudo apt-get update
  sudo apt-get install python3-rosdep python3-colcon-common-extensions build-essential \
    libpoco-dev libyaml-cpp-dev python3-numpy python3-scipy python3-pymodbus \
    ros-jazzy-rmw-cyclonedds-cpp ros-jazzy-velocity-controllers \
    ros-jazzy-eigen3-cmake-module ros-jazzy-ros2-control ros-jazzy-ros2-controllers \
    ros-jazzy-realsense2-camera ros-jazzy-realsense2-description
  if [[ ! -e /etc/ros/rosdep/sources.list.d/20-default.list ]]; then
    sudo rosdep init
  fi
  rosdep update --rosdistro jazzy
  rosdep install "${deps[@]}"
fi
rosdep check "${deps[@]}" || { echo "의존성 설치: bash setup.sh --install-deps" >&2; exit 1; }
if [[ ${1:-} != --check ]]; then
  export CMAKE_BUILD_PARALLEL_LEVEL="${CMAKE_BUILD_PARALLEL_LEVEL:-4}"
  colcon build --symlink-install --parallel-workers 3
fi
test -f install/setup.bash || { echo "먼저 bash setup.sh 를 실행하세요." >&2; exit 1; }
source install/setup.bash
for pkg in dsr_bringup2 onrobot_rg_control m0609_rg2_bringup; do
  prefix=$(ros2 pkg prefix "$pkg")
  [[ "$prefix" == "$PWD/install/$pkg" ]] || { echo "다른 환경의 패키지: $prefix" >&2; exit 1; }
  echo "$prefix"
done
ros2 launch m0609_rg2_bringup bringup.launch.py --show-args >/dev/null
echo "검증 완료. 현재 터미널에서 source install/setup.bash 를 실행하세요."
