#!/usr/bin/env bash
# 관리자 PC 앱을 실행한다. 백엔드(run_server.sh)가 먼저 켜져 있어야 한다.
set -euo pipefail
cd "$(dirname "$0")"
exec ../../.venv/bin/python -m assistant_hmi.operator_app
