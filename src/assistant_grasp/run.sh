#!/usr/bin/env bash
# 실기 촬영 프로그램. 로봇과 카메라를 켜고, 할 일을 화면에 안내하며 사진과 로봇 자세를 저장한다.
# ./run.sh            안내에 따라 촬영. 로봇은 화면에서 확인한 뒤에만 움직인다.
# ./run.sh calibration  12번 장면(카메라 위치 맞추기)부터 시작. 다른 장면 이름도 된다.
# ./run.sh plan       자동으로 도는 자세의 계산과 검사만. 로봇과 카메라를 켜지 않는다.
# ./run.sh calibrate  찍어 둔 사진으로 카메라 위치만 다시 계산한다.
# ./run.sh sim pen    Gazebo 창에서 동작 보기. eraser, board_eraser, pen, book이고 뒤에 back을 붙이면 정리다.
# 물건을 실제로 옮기는 시험은 ./real_test.sh로 한다.
set -eo pipefail
cd "$(dirname "$0")"
source env.bash
export PYTHONPATH="$PWD:$PWD/../assistant_hmi:$PYTHONPATH"
if [ "${1:-}" = sim ]; then
    shift
    exec ../../.venv/bin/python -m assistant_grasp.replay "$@"
fi
exec ../../.venv/bin/python -m assistant_grasp.guide "$@"
