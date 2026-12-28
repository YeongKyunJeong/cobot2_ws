# assistant_ai

AI 담당 패키지의 뼈대입니다. **응답은 모의 구현이며** API, 마이크, 카메라를 사용하지 않습니다. 로봇을 움직이지 않습니다.

```bash
cd ~/cobot2_ws
source /opt/ros/jazzy/setup.bash
colcon build --symlink-install --packages-select assistant_interfaces assistant_ai
source install/setup.bash
ros2 launch assistant_ai ai.launch.py
```

다른 터미널에서 확인합니다.

```bash
source ~/cobot2_ws/install/setup.bash
ros2 action send_goal /assistant/ai/interpret assistant_interfaces/action/InterpretRequest "{text: '3번 문제 풀이를 써 줘'}"
ros2 action send_goal /assistant/ai/solve assistant_interfaces/action/SolveProblem "{problem: {text: '2x+3=11'}}"
```

| 파일 | 역할 | 현재 상태 |
| --- | --- | --- |
| `ai_node.py` | `ai/interpret`, `ai/solve` 액션 서버 | 동작 |
| `intent.py` | 의도·과목·문항 번호 추출 | 키워드 규칙 |
| `solver.py` | 해설·검산·판서 줄 | 고정 예제 `2x+3=11`만 |
| `voice.py` | 호출어·음성 전사 | 미구현 |
| `vision.py` | 물체 탐지·문항 판독 (`ai/observe`) | 미구현 |

설정은 [config/ai.yaml](config/ai.yaml)에서 바꿉니다. 액션 필드는 [인터페이스 초안](../../docs/ros2_interfaces.md)을 따릅니다.

## 호출어 "선생님" 녹음

한국어를 지원하는 모델(Whisper)이 "선생님"을 알아듣는지 시험할 음성을 녹음합니다. ROS 없이 실행하며, 회차는 `1`부터 씁니다.

```bash
cd ~/cobot2_ws
python3 src/assistant_ai/wakeword/record.py positive 1   # "선생님"
python3 src/assistant_ai/wakeword/record.py similar 1    # 선생, 선수님, 손님 등
python3 src/assistant_ai/wakeword/record.py noise 1      # "선생님"을 뺀 대화와 소음, Ctrl+C로 종료
```

Enter로 2초를 녹음하고 `d`로 방금 녹음한 파일을 지우며 `q`로 끝냅니다. 파일은 Git에서 제외한 `wakeword_data/`에 저장됩니다. 마이크와 경고 기준은 [wakeword.yaml](wakeword/wakeword.yaml)에서 바꿉니다.

내장 마이크는 증폭이 최대이면 소리가 깨집니다. `wpctl set-volume @DEFAULT_AUDIO_SOURCE@ 0.46`으로 낮춘 상태에서 시험합니다.

### Whisper 설치와 실시간 시험

NVIDIA GPU가 필요합니다. 라이브러리 약 2 GB는 `.venv-voice/`에 설치하고, 모델은 처음 한 번만 내려받습니다.

```bash
cd ~/cobot2_ws
python3 -m pip install --target .venv-voice --no-deps faster-whisper 'ctranslate2<5' 'tokenizers<1' huggingface_hub hf-xet av nvidia-cublas-cu12 nvidia-cudnn-cu12
touch .venv-voice/COLCON_IGNORE
PYTHONPATH=.venv-voice python3 -c "from faster_whisper import download_model; download_model('large-v3-turbo')"
python3 src/assistant_ai/wakeword/live_test.py
```

`★`는 "선생님"만 말해 깨어난 경우, `☆`는 문장 속에 "선생님"이 들어 있어 깨어나지 않은 경우입니다. 음성은 저장하거나 외부로 보내지 않습니다.

| 2026-12-28 비교 (노트북 마이크, 한 명) | "선생님" 9개 인식 | 다른 말 9개 중 오인식 |
| --- | --- | --- |
| Vosk 소형, 단어 제한 | 5 | 3 |
| Whisper small + 힌트 | 7 | 1 |
| Whisper large-v3-turbo + 힌트 | 9 | 1 ("샌님") |

표본이 적고 같은 녹음으로 설정을 골랐으므로 최종 인식률이 아닙니다.
