#!/usr/bin/env bash
# 실기 시험을 이 파일 하나로 한다. 전체 스캔 → 준비 → 보드마카 지우개 → 정리. **실제 로봇과 그리퍼가 움직인다.**
# ./real_test.sh 50             모두. 50, 80, 100은 속도(%)이고 물건 하나마다 Enter를 누른다.
# ./real_test.sh 50 step        단계마다, 닿기 20mm 앞에서 한 번 더 묻는다. 처음 해 볼 때 쓴다.
# ./real_test.sh 50 eraser step 적은 것만 한다. book(책), pen(펜), eraser(지우개), board(보드마카 지우개), wipe(판 지우기). 여러 개 적어도 된다.
# ./real_test.sh 50 watch       쥐는 방법과 길을 계산하는 과정을 RViz2 창으로 함께 보여 준다.
# ./real_test.sh 50 resume      준비까지 하고 끊겼을 때 보드마카 지우개부터 이어서 한다.
# ./real_test.sh dry            연결 없이 계획만 계산한다.
set -eo pipefail
cd "$(dirname "$0")"
source env.bash
export PYTHONPATH="$PWD:$PWD/../assistant_hmi:$PYTHONPATH"
exec ../../.venv/bin/python -m assistant_grasp.session "$@"
