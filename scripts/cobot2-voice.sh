#!/usr/bin/env bash
# 음성 전용 Docker 이미지와 모델 캐시를 관리한다. run만 호스트 ROS 2에 명령을 보낼 수 있다.
set -euo pipefail
root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
image=cobot2-voice:jazzy
cache="${XDG_CACHE_HOME:-$HOME/.cache}/cobot2-voice"
case "${1:-}" in
  build)
    exec docker build -t "$image" -f "$root/docker/voice/Dockerfile" "$root" ;;
  check)
    exec docker run --rm --network none "$image" check ;;
  models|test|run) ;;
  *) echo "사용법: $0 build | check | models | test | run" >&2; exit 2 ;;
esac

mkdir -p "$cache"
args=(--rm --user "$(id -u):$(id -g)" -e HOME=/tmp/voice-home -e ROS_LOG_DIR=/tmp/ros_log
      -v "$cache:/tmp/voice-home/.cache")
if [[ "$1" == models ]]; then
  exec docker run "${args[@]}" "$image" models
fi

pulse="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/pulse/native"
[[ -S "$pulse" ]] || { echo "오디오 소켓을 찾지 못했습니다. $pulse" >&2; exit 1; }
args+=(-it --gpus all -e PULSE_SERVER=unix:/tmp/pulse -v "$pulse:/tmp/pulse" -e HF_HUB_OFFLINE=1)
if [[ "$1" == test ]]; then
  exec docker run "${args[@]}" --network none "$image" test
fi

echo '실기 통신에 연결합니다. 음성 요청이 실제 로봇으로 전달될 수 있습니다.'
exec docker run "${args[@]}" --name cobot2-voice --network host \
  -e ROS_DOMAIN_ID=50 -e RMW_IMPLEMENTATION=rmw_cyclonedds_cpp \
  -e ROS_AUTOMATIC_DISCOVERY_RANGE=SUBNET "$image" run
