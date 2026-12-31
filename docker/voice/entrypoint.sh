#!/usr/bin/env bash
# 컨테이너 안에서 모델 준비, 장치 없는 검사, 단독 음성 시험, ROS 연결 중 하나만 수행한다.
set -eo pipefail
source /ws/install/setup.bash
export AMENT_PREFIX_PATH="/ws/voice:$AMENT_PREFIX_PATH"
export PYTHONPATH="/ws/src/assistant_ai:/opt/voice:$PYTHONPATH"
case "${1:-}" in
  check)
    python3 - <<'PY'
from pathlib import Path
from ament_index_python.packages import get_package_share_directory
from assistant_ai.voice_node import VoiceNode
from assistant_interfaces.srv import SubmitTask
from faster_whisper import WhisperModel
from supertonic import TTS
import sounddevice
root = Path(get_package_share_directory('assistant_ai'))
for file in ('config/ai.yaml', 'sounds/sounds.yaml', 'sounds/called.wav'):
    assert (root / file).is_file(), file
print('음성 라이브러리, ROS 인터페이스, 설정 및 안내 음성 확인 완료')
PY
    ;;
  models)
    python3 - <<'PY'
from pathlib import Path
import yaml
from faster_whisper import download_model
from supertonic import TTS
config = yaml.safe_load(Path('src/assistant_ai/config/ai.yaml').read_text())
download_model(config['/**']['ros__parameters']['whisper_model'])
TTS(auto_download=True)
PY
    ;;
  test)
    exec python3 src/assistant_ai/wakeword/live_test.py ;;
  run)
    # 호스트의 .env와 API 키를 받지 않는다. 규칙으로 해석하는 명령만 사용한다.
    exec python3 -c 'from assistant_ai.voice_node import main; main()' \
      --ros-args -r __ns:=/assistant -r __node:=input_adapter \
      --params-file /ws/src/assistant_ai/config/ai.yaml -p 'llm_model:=""' ;;
  *) echo '지원하는 명령은 check, models, test, run입니다.' >&2; exit 2 ;;
esac
