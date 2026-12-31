#!/usr/bin/env bash
# HMI와 음성으로 실제 로봇을 쓸 때 필요한 프로그램을 켠다. **요청이 오면 실제 로봇이 움직인다.**
#
# 사용법: bash scripts/hmi.bash          필요한 것을 탭 하나씩 모두 연다. 이미 켜진 것은 건너뛴다
#         bash scripts/hmi.bash 이름     이 터미널에서 하나만 켠다: robot camera server scan voice web
#         scan은 "다 풀었어요" 때 책을 찾아 찍는 프로그램이다. 채점은 이 컴퓨터에 .venv-vlm이 있을 때만 voice와 함께 켜진다
#         bash scripts/hmi.bash text     voice 대신. 마이크 없이 웹 글자로만 요청한다
# 요청이 오면 Enter 없이 바로 움직인다. 움직이기 전마다 확인하려면 server 대신 bash scripts/robot_server.bash vision -p real.ask:=true 유료 LLM은 쓰지 않는다.
cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 1

running() {   # 이름의 프로그램이 이미 켜져 있는지 본다.
    case "$1" in
        robot) pgrep -f 'ros2_control_node.*/dsr01' ;;
        camera) pgrep -f 'realsense2_camera_node' ;;
        server) pgrep -f 'assistant_robot/robot_server ' ;;
        scan) pgrep -f '[^ ]*python[^ ]* (-u )?[^ ]*page_scan_wait\.py' ;;
        voice|text) pgrep -f 'assistant_manager/task_manager ' ;;
        web) pgrep -f 'assistant_hmi.server' ;;
    esac >/dev/null
}

wait_robot() {   # 로봇 드라이버가 대답할 때까지 최대 90초 기다린다.
    echo "로봇 연결을 기다립니다..."
    for _ in $(seq 18); do
        timeout 5 ros2 service call /dsr01/dsr_controller2/system/get_robot_state dsr_msgs2/srv/GetRobotState 2>/dev/null \
            | grep -q 'success=True' && return
        sleep 1
    done
    echo "로봇이 대답하지 않습니다. robot 탭을 보세요."; return 1
}

if pgrep -f '^[^ ]*python -m assistant_hmi.server .*--mock' >/dev/null; then
    echo "웹이 가짜 모드(--mock)로 켜져 있습니다. 그 터미널에서 Ctrl+C로 끄고 다시 하세요." >&2; exit 1
fi

if [[ $# -eq 0 ]]; then
    tabs=()
    for name in robot camera server scan voice web; do
        if running "$name"; then echo "$name: 이미 켜져 있어 건너뜁니다"; continue; fi
        echo "$name: 켭니다"
        tabs+=(--tab --title "$name" -- bash scripts/hmi.bash "$name" keep)
        gnome-terminal "${tabs[@]}"; tabs=()
        sleep 1
    done
    echo; echo "웹: http://localhost:8000   ⚠ 요청하면 Enter 없이 바로 움직입니다. 멈추려면 server 탭에서 Ctrl+C, 위험하면 비상정지"
    exit
fi

name="$1"
[[ "$name" =~ ^(robot|camera|server|scan|voice|text|web)$ ]] || { echo "이름은 robot camera server scan voice text web 가운데 하나" >&2; exit 2; }
if running "$name"; then echo "$name: 이미 켜져 있습니다. 두 번 켜지 않습니다."; exit 1; fi
source scripts/pen_env.bash || exit 1
trap : INT   # Ctrl+C로 프로그램만 끝내고 아래 안내는 보이게 한다.
case "$name" in
    robot) ros2 launch assistant_robot pen_bringup.launch.py mode:=real host:=192.168.1.100 port:=12345 camera:=false rviz:=false ;;
    camera) ros2 launch realsense2_camera rs_launch.py align_depth.enable:=true \
        rgb_camera.color_profile:=1280x720x30 depth_module.depth_profile:=848x480x30 ;;
    server) wait_robot && ros2 service call /dsr01/dsr_controller2/system/set_robot_mode dsr_msgs2/srv/SetRobotMode "{robot_mode: 1}" \
        && bash scripts/robot_server.bash vision ;;
    scan) .venv/bin/python scripts/page_scan_wait.py ;;
    voice)   # 작업 관리자, AI 노드, 음성 노드를 함께 켠다. 하나를 끝내면 셋 다 끝난다.
        unset OPENAI_API_KEY
        ros2 launch assistant_manager voice_robot.launch.py robot_mode:=real control_mode:=vision robot_server:=false voice:=true ai:=false &
        grade=false
        if [[ -x .venv-vlm/bin/python ]]; then grade=true
        else echo "⚠ 이 컴퓨터에는 채점 환경(.venv-vlm)이 없어 채점은 안 켭니다. 책을 찍는 것까지만 됩니다"; fi
        ros2 launch assistant_ai ai.launch.py grade:=$grade &
        nice -n 10 python3 scripts/voice_cpu.py --ros-args -r __ns:=/assistant -r __node:=input_adapter \
            --params-file src/assistant_ai/config/ai.yaml
        kill -INT $(jobs -p) 2>/dev/null; wait ;;
    text) env -u OPENAI_API_KEY ros2 launch assistant_manager voice_robot.launch.py robot_mode:=real control_mode:=vision \
        robot_server:=false voice:=false ;;
    web) docker compose --env-file .env -f src/assistant_hmi/docker-compose.yml up -d && ./src/assistant_hmi/run_server.sh ;;
esac
if [[ "${2:-}" == keep ]]; then echo; echo "[$name] 끝났습니다. 다시 켜려면: bash scripts/hmi.bash $name"; trap - INT; exec bash; fi
