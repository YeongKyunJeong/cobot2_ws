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
    # 규칙이 모르는 말은 받아쓴 글자만 GPT-4o에 보내 뜻을 묻는다. 키를 받지 못했으면 규칙으로 해석하는 명령만 쓴다.
    llm=()
    if [[ -z "${OPENAI_API_KEY:-}" ]]; then
      echo '⚠ OPENAI_API_KEY가 없어 정해진 문장만 알아듣습니다. 저장소의 .env에 키를 적고 다시 켜세요.' >&2
      llm=(-p 'llm_model:=""')
    fi
    exec python3 -c 'from assistant_ai.voice_node import main; main()' \
      --ros-args -r __ns:=/assistant -r __node:=input_adapter \
      --params-file /ws/src/assistant_ai/config/ai.yaml "${llm[@]}" ;;
  *) echo '지원하는 명령은 check, models, test, run입니다.' >&2; exit 2 ;;
esac
