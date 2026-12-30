#!/usr/bin/env bash
# 실기 촬영 프로그램. 로봇과 카메라를 켜고, 할 일을 화면에 안내하며 사진과 로봇 자세를 저장한다.
# ./run.sh            안내에 따라 촬영. 로봇은 화면에서 확인한 뒤에만 움직인다.
# ./run.sh calibration  12번 장면(카메라 위치 맞추기)부터 시작. 다른 장면 이름도 된다.
# ./run.sh plan       자동으로 도는 자세의 계산과 검사만. 로봇과 카메라를 켜지 않는다.
# ./run.sh calibrate  찍어 둔 사진으로 카메라 위치만 다시 계산한다.
# ./run.sh sim pen    Gazebo 창에서 동작 보기. eraser, board_eraser, pen, book이고 뒤에 back을 붙이면 정리다.
# ./run.sh book_trial Gazebo로 책 준비와 정리를 12번 시험. book_trial show 3 처럼 적으면 3번 시험을 창으로 본다.
# ./run.sh full       준비 → 보드마카 지우개 → 정리 전체를 Gazebo 창으로 이어서 본다. 뒤에 check를 붙이면 창 없이 결과만 낸다.
# ./run.sh watch pen  쥐는 방법과 길을 계산하는 과정을 RViz2 창으로 본다. 물건을 안 적으면 켜 둔 채 다른 터미널의 계산을 기다린다.
# 물건을 실제로 옮기는 시험은 ./real_test.sh로 한다.
set -eo pipefail
cd "$(dirname "$0")"
source env.bash
export PYTHONPATH="$PWD:$PWD/../assistant_hmi:$PYTHONPATH"
if [ "${1:-}" = sim ]; then
    shift
    exec ../../.venv/bin/python -m assistant_grasp.replay "$@"
fi
if [ "${1:-}" = book_trial ]; then
    shift
    exec ../../.venv/bin/python -m assistant_grasp.book_trial "$@"
fi
if [ "${1:-}" = full ]; then
    shift
    exec ../../.venv/bin/python -m assistant_grasp.full_show "$@"
fi
if [ "${1:-}" = watch ]; then
    shift
    exec ../../.venv/bin/python -m assistant_grasp.watch "$@"
fi
exec ../../.venv/bin/python -m assistant_grasp.guide "$@"
