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

기존 한국어 모델(Vosk)이 "선생님"을 알아듣는지 시험할 음성을 녹음합니다. ROS 없이 실행하며, 회차는 `1`부터 씁니다.

```bash
cd ~/cobot2_ws
python3 src/assistant_ai/wakeword/record.py positive 1   # "선생님"
python3 src/assistant_ai/wakeword/record.py similar 1    # 선생, 선수님, 손님 등
python3 src/assistant_ai/wakeword/record.py noise 1      # "선생님"을 뺀 대화와 소음, Ctrl+C로 종료
```

Enter로 2초를 녹음하고 `d`로 방금 녹음한 파일을 지우며 `q`로 끝냅니다. 파일은 Git에서 제외한 `wakeword_data/`에 저장됩니다. 마이크와 경고 기준은 [wakeword.yaml](wakeword/wakeword.yaml)에서 바꿉니다.

### Vosk 설치 (시험 중)

```bash
cd ~/cobot2_ws
python3 -m pip install --target .venv-voice --no-deps vosk srt
touch .venv-voice/COLCON_IGNORE
mkdir -p ~/.cache/vosk && cd ~/.cache/vosk
curl -LO https://alphacephei.com/vosk/models/vosk-model-small-ko-0.22.zip
unzip vosk-model-small-ko-0.22.zip
```

사용할 때는 `PYTHONPATH=.venv-voice`를 지정합니다. 이 모델에는 `[unk]`가 없어 인식 단어를 "선생님" 하나로 제한하면 다른 말도 "선생님"으로 잘못 인식할 수 있습니다.
내장 마이크는 증폭이 최대이면 소리가 깨집니다. `wpctl set-volume @DEFAULT_AUDIO_SOURCE@ 0.46`으로 낮춘 상태에서 시험합니다.

설치 후 마이크에 말하며 바로 확인합니다. 음성은 저장하거나 전송하지 않습니다.

```bash
cd ~/cobot2_ws
python3 src/assistant_ai/wakeword/live_test.py
```

`자유`는 모든 말을 받아쓰는 방식, `제한`은 [wakeword.yaml](wakeword/wakeword.yaml)에 적은 단어 중에서만 고르는 방식입니다.
