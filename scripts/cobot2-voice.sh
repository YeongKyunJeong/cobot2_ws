#!/usr/bin/env bash
# 음성 전용 Docker 이미지와 모델 캐시를 관리한다. run만 호스트 ROS 2에 명령을 보낼 수 있다.
# test와 run 뒤에 '사용자@웹PC주소'를 붙이면 이 PC 대신 그 PC의 마이크와 스피커를 SSH로 이어 쓴다.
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
  *) echo "사용법: $0 build | check | models | test [사용자@웹PC] | run [사용자@웹PC]" >&2; exit 2 ;;
esac

# 규칙이 모르는 말을 GPT-4o에 물을 키. 환경 변수나 저장소의 .env에서 그 한 줄만 읽고, 화면과 명령줄에는 남기지 않는다.
read_key() {
  [[ -n "${OPENAI_API_KEY:-}" || ! -r "$root/.env" ]] ||
    OPENAI_API_KEY=$(sed -nE "s/^[[:space:]]*(export[[:space:]]+)?OPENAI_API_KEY=[\"']?([A-Za-z0-9_-]+).*/\2/p" "$root/.env" | tail -n 1)
  export OPENAI_API_KEY="${OPENAI_API_KEY:-}"
}

mkdir -p "$cache"
args=(--rm --user "$(id -u):$(id -g)" -e HOME=/tmp/voice-home -e ROS_LOG_DIR=/tmp/ros_log
      -v "$cache:/tmp/voice-home/.cache"
      # 이미지에 담긴 코드 대신 지금 저장소의 코드와 설정을 읽기 전용으로 쓴다. git pull 뒤에 이미지를 다시 만들지 않아도 된다.
      -v "$root/src/assistant_ai:/ws/src/assistant_ai:ro" -v "$root/docker/voice/entrypoint.sh:/ws/entrypoint.sh:ro")
if [[ "$1" == models ]]; then
  exec docker run "${args[@]}" "$image" models
fi

share_audio() {   # 웹 PC의 오디오 소켓을 이 PC의 임시 소켓으로 잇고 pulse에 그 경로를 넣는다. 끝나면 정리한다.
  [[ "$1" != -* ]] || { echo "웹 PC는 '사용자@주소'로 적으세요. $1" >&2; exit 2; }
  link=$(mktemp -d /tmp/cobot2-audio.XXXXXX)
  trap 'ssh -S "$link/ssh" -O exit "$web" 2>/dev/null || true; rm -rf "$link"' EXIT
  echo "$1의 마이크와 스피커에 연결합니다."
  ssh -M -S "$link/ssh" -fN -o ConnectTimeout=10 -o ServerAliveInterval=2 -o ServerAliveCountMax=3 "$1"
  local remote
  remote=$(ssh -S "$link/ssh" "$1" 'p="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/pulse/native"; test -S "$p" && echo "$p"') || {
    echo "$1에서 오디오 소켓을 찾지 못했습니다. 그 PC의 화면에 같은 사용자로 로그인돼 있어야 합니다." >&2; exit 1; }
  ssh -S "$link/ssh" -O forward -L "$link/pulse:$remote" "$1"
  # PulseAudio는 SSH로 온 접속에 인증 파일을 요구하고, 다른 PC와는 공유 메모리를 쓸 수 없다. PipeWire는 둘 다 상관없다.
  mkdir "$link/client"
  (umask 077; ssh -S "$link/ssh" "$1" 'cat ~/.config/pulse/cookie 2>/dev/null || true' > "$link/client/cookie")
  echo 'enable-shm = no' > "$link/client/client.conf"
  args+=(-e PULSE_CLIENTCONFIG=/tmp/pulse-client/client.conf -v "$link/client:/tmp/pulse-client:ro")
  [[ ! -s "$link/client/cookie" ]] || args+=(-e PULSE_COOKIE=/tmp/pulse-client/cookie)
  pulse="$link/pulse"
}

start() {   # 컨테이너를 켠다. 웹 PC와 이어져 있으면 연결이 끊길 때 컨테이너도 끝낸다. 소리 없이 켜져 있는 것을 막는다.
  [[ -n "$web" ]] || exec docker run "$@"
  local main=$$ code=0
  while sleep 2; do
    kill -0 "$main" 2>/dev/null || exit 0
    ssh -S "$link/ssh" -O check "$web" 2>/dev/null && continue
    echo "$web 연결이 끊겨 음성을 끝냅니다. 연결을 확인하고 다시 실행하세요." >&2
    while kill -0 "$main" 2>/dev/null; do   # 컨테이너가 아직 켜지는 중일 수 있어 끝날 때까지 다시 한다
      docker stop -t 3 cobot2-voice >/dev/null 2>&1 || sleep 1
    done
    exit 0
  done &
  local watch=$!
  docker run "$@" || code=$?
  kill "$watch" 2>/dev/null || true
  exit "$code"
}

web="${2:-}"
pulse="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/pulse/native"
[[ -z "$web" ]] || share_audio "$web"
[[ -S "$pulse" ]] || { echo "오디오 소켓을 찾지 못했습니다. $pulse" >&2; exit 1; }
[[ ! -t 0 ]] || args+=(-it)   # launch로 켜면 터미널이 없다
args+=(--gpus all -e PULSE_SERVER=unix:/tmp/pulse -v "$pulse:/tmp/pulse" -e HF_HUB_OFFLINE=1)
if [[ "$1" == test ]]; then
  start "${args[@]}" ${web:+--name cobot2-voice} --network none "$image" test
fi

echo '실기 통신에 연결합니다. 음성 요청이 실제 로봇으로 전달될 수 있습니다.'
read_key
start "${args[@]}" --name cobot2-voice --network host -e OPENAI_API_KEY \
  -e ROS_DOMAIN_ID=50 -e RMW_IMPLEMENTATION=rmw_cyclonedds_cpp \
  -e ROS_AUTOMATIC_DISCOVERY_RANGE=SUBNET "$image" run
