#!/usr/bin/env bash
# 가상 카메라로 책 찾기 방법을 비교한다. 뒤에 상황마다 찍을 장면 수를 적을 수 있다(기본 12).
set -eo pipefail
cd "$(dirname "$0")"
source /opt/ros/jazzy/setup.bash
exec ../../.venv/bin/python -m assistant_grasp.compare "$@"
