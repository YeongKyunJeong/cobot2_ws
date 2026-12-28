# assistant_ai

[팀 통신 설정](../../docs/cyclonedds.md)은 Cyclone DDS입니다. 아래 예시는 한 PC에서 작업 관리자와 시험할 때 사용합니다. 여러 PC로 팀 통합을 할 때는 양쪽 터미널에 도메인 `50`과 `SUBNET`을 적용합니다.

AI 담당 패키지입니다. **`ai_node`의 응답은 모의 구현이며** API, 마이크, 카메라를 사용하지 않습니다. 음성은 `voice_node`가 담당합니다. 로봇을 움직이지 않습니다.

```bash
cd ~/cobot2_ws
source /opt/ros/jazzy/setup.bash
colcon build --symlink-install --packages-select assistant_interfaces assistant_ai
source install/setup.bash
export RMW_IMPLEMENTATION=rmw_cyclonedds_cpp
export ROS_DOMAIN_ID=77 ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST
ros2 launch assistant_ai ai.launch.py
```

다른 터미널에서 확인합니다.

```bash
source ~/cobot2_ws/install/setup.bash
export RMW_IMPLEMENTATION=rmw_cyclonedds_cpp
export ROS_DOMAIN_ID=77 ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST
ros2 action send_goal /assistant/ai/interpret assistant_interfaces/action/InterpretRequest "{text: '3번 문제 풀이를 써 줘'}"
ros2 action send_goal /assistant/ai/solve assistant_interfaces/action/SolveProblem "{problem: {text: '2x+3=11'}}"
```

| 파일 | 역할 | 현재 상태 |
| --- | --- | --- |
| `ai_node.py` | `ai/interpret`, `ai/solve` 액션 서버 | 동작 |
| `intent.py` | 의도·과목·문항 번호 추출 | 키워드 규칙 |
| `solver.py` | 해설·검산·판서 줄 | 고정 예제 `2x+3=11`만 |
| `voice_node.py` | 마이크·스피커와 작업 관리자 연결, `ai/speak` 액션 서버 | 동작 (가짜 작업 관리자로 시험) |
| `voice.py` | 호출어 대화 순서 | 동작 |
| `speech.py` | 말소리 구간 찾기, Whisper 전사 | 동작 |
| `speaker.py` | Supertonic 합성, 재생 | 동작 |
| `vision.py` | 물체 탐지·문항 판독 (`ai/observe`) | 미구현 |

설정은 [config/ai.yaml](config/ai.yaml)에서 바꿉니다. 액션 필드는 [인터페이스 초안](../../docs/ros2_interfaces.md)을 따릅니다.

## 음성 노드

`input_adapter`가 "선생님"을 듣고 명령을 작업 관리자에 보냅니다. 마이크, 스피커, NVIDIA GPU가 필요하며 [설치](#whisper-설치와-음성-대화-시험)를 먼저 합니다. 로봇이 말하는 동안에는 듣지 않아야 하므로 `ai/speak`도 이 노드가 맡습니다.

```bash
ros2 launch assistant_ai ai.launch.py voice:=true
```

작업 관리자가 없을 때는 다른 터미널에서 가짜 작업 관리자를 켭니다. 실제 작업 관리자와 함께 켜지 않습니다.

```bash
python3 src/assistant_ai/test/fake_task_manager.py
```

"선생님, 3번 풀어주세요"라고 하면 "3번, … 맞나요?"라고 묻고, "네" 또는 "아니요"로 답할 수 있습니다.

| 통신 (`/assistant` 아래) | 방향 | 내용 |
| --- | --- | --- |
| `task/submit` · SubmitTask | 보냄 | 알아들은 명령. `source=VOICE` |
| `task/answer` · AnswerPrompt | 보냄 | 질문에 대한 선택지 ID |
| `task/state` · TaskState | 받음 | 작업 중인지, 질문이 있는지 |
| `input/state` · InputState | 보냄 | IDLE / LISTENING / TRANSCRIBING / SUBMITTING / ERROR |
| `ai/speak` · Speak | 받음 | 읽을 문장. 취소하면 재생을 멈춤 |

- **질문을 받은 동안** (`phase=WAITING_USER`): 호출어 없이 답합니다. 문항 번호, 선택지 문구, 긍정·부정 단어 순서로 맞춰 보고 하나로 정해질 때만 보냅니다. 모르는 말은 질문마다 한 번만 "다시 말해주세요."라고 합니다.
- **작업 중** (`idle_phases`에 없는 상태): 새 명령은 보내지 않고 "잠시만요."라고 합니다.
- **작업 관리자가 없을 때:** 소리 없이 `input/state`에 `ERROR`, `NO_TASK_MANAGER`를 보냅니다.
- `ai/speak`의 결과 코드는 `OK`, `CANCELED`, `EMPTY_TEXT`, `AUDIO_ERROR`입니다. 질문은 작업 관리자가 `ai/speak`로 읽어야 합니다.
- 로그에는 보낸 명령과 대답만 남기고, 무시한 대화는 남기지 않습니다.

알려진 문제: 실제 마이크 시험에서 0.3초짜리 소음을 "선생님"으로 잘못 들은 적이 있습니다.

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

### Whisper 설치와 음성 대화 시험

NVIDIA GPU가 필요합니다. 라이브러리 약 2 GB는 `.venv-voice/`에 설치하고, 모델은 처음 한 번만 내려받습니다.

```bash
cd ~/cobot2_ws
python3 -m pip install --target .venv-voice -r src/assistant_ai/requirements-voice.txt
touch .venv-voice/COLCON_IGNORE
PYTHONPATH=.venv-voice python3 -c "from faster_whisper import download_model; download_model('large-v3-turbo')"
python3 src/assistant_ai/wakeword/live_test.py
```

ROS 없이 대화만 시험합니다. 마이크로 듣고 스피커로 대답합니다. 알아들은 명령은 화면에 표시만 하며 로봇에 보내지 않습니다. 음성은 저장하거나 외부로 보내지 않습니다. 로봇이 작업 중인 상황은 `live_test.py --busy`로 시험합니다.

| 상황 | 반응 |
| --- | --- |
| "선생님" | "네. 부르셨어요?" 후 명령을 기다림 |
| "선생님, 다 풀었어요" | 바로 명령으로 처리 |
| "선생님이 그러셨어"처럼 명령이 아닌 말 | 무시 |
| 부른 뒤 모르는 말 | "다시 말해주세요." 또 모르면 "대기하겠습니다." 후 대기 |
| 부른 뒤 5초 동안 말이 없음 | "대기하겠습니다." 후 대기 |
| 작업 중에 부름 | "잠시만요." 명령은 받지 않음 |

로봇이 말하는 동안에는 듣지 않습니다. 기다리는 시간과 명령 단어는 [ai.yaml](config/ai.yaml)에서 바꿉니다.

### 모델 비교

`record.py`로 녹음한 `positive`와 `similar`를 Vosk와 Whisper에 똑같이 넣어 인식 개수와 시간을 표로 출력합니다. Whisper는 녹음 전체를 넣은 결과와 실시간 조건의 결과를 따로 냅니다. 녹음 70개면 약 5분 걸립니다.

```bash
cd ~/cobot2_ws
python3 -m pip install --target .venv-voice --no-deps vosk srt   # compare.py 앞까지는 처음 한 번
mkdir -p ~/.cache/vosk && curl -Lo /tmp/vosk-ko.zip https://alphacephei.com/vosk/models/vosk-model-small-ko-0.22.zip
unzip /tmp/vosk-ko.zip -d ~/.cache/vosk
PYTHONPATH=.venv-voice python3 -c "from faster_whisper import download_model; download_model('small')"
python3 src/assistant_ai/wakeword/compare.py
```

비교 결과와 선정 이유는 [README_MODELS.md](README_MODELS.md)에 있습니다.

## 고정 안내 음성

문구와 목소리(Supertonic F1, 속도 1.1)는 [sounds.yaml](sounds/sounds.yaml)에서 정합니다. 바꾼 뒤 아래를 실행하면 `sounds/*.wav`를 다시 만듭니다.

```bash
cd ~/cobot2_ws
python3 src/assistant_ai/sounds/make_sounds.py
```

하나만 다시 만들려면 `make_sounds.py busy`처럼 이름을 붙입니다. 억양이나 말끝이 어색하면 `seeds`의 번호를 바꿔 다시 만들고 들어 봅니다. 번호가 같으면 같은 음성이 나옵니다. 말끝이 뚝 끊기지 않도록 옅은 울림을 더하며, 크기는 `echo_level`로 조절합니다.

AI로 합성한 목소리이며 특정인의 목소리를 복제하지 않았습니다.

## 도커에서 실행

**ROS 2 노드가 어디에서 실행되는지 먼저 확인합니다.** 컨테이너에서 ROS 2로 직접 통신하면 이미지에 `ros-jazzy-rmw-cyclonedds-cpp`를 설치하고 호스트와 같은 버전의 `assistant_interfaces`를 컨테이너 안에서 빌드합니다. 컨테이너가 추론 API만 제공하고 호스트 노드가 ROS 2를 담당하면 DDS는 호스트에만 필요합니다. CUDA·PyTorch·YOLO는 컨테이너에서 독립적으로 관리합니다.

[컨테이너 환경 전달 및 점검 예시](../../docs/cyclonedds.md#ai-컨테이너에서-dds가-필요한-경우)를 참고합니다. 아래 음성 노드 시험 기록과 비전 컨테이너의 팀 통합 결과는 구분합니다.

프로젝트 공용 도커 이미지는 아직 없습니다. 2026-12-28에 `ros:jazzy-ros-base-noble`로 임시 이미지를 만들어 Whisper(GPU), 마이크, 스피커, Supertonic, `ai_node`와 `voice_node` 실행, 호스트와의 ROS 통신이 되는 것을 확인했습니다. 공용 이미지를 만들 때 아래를 넣습니다.

```dockerfile
RUN apt-get update && apt-get install -y --no-install-recommends \
      python3-pip python3-yaml libportaudio2 libasound2-plugins ros-jazzy-rmw-cyclonedds-cpp
COPY src/assistant_ai/requirements-voice.txt /tmp/
RUN pip install --no-cache-dir --break-system-packages --ignore-installed -r /tmp/requirements-voice.txt
```

| `docker run` 옵션 | 필요한 이유 |
| --- | --- |
| `--gpus all` | Whisper가 GPU를 씁니다. 빼면 실행되지 않습니다 |
| `-e PULSE_SERVER=unix:/tmp/pulse -v /run/user/$(id -u)/pulse/native:/tmp/pulse` | 마이크와 스피커. `--device /dev/snd`만 주면 호스트가 마이크를 쓰고 있어 열리지 않았습니다 |
| `--user $(id -u):$(id -g) -e HOME=/tmp/home` | 소리 장치 접근 권한을 맞추고, root 소유 파일이 생기지 않게 합니다 |
| `-e ROS_LOG_DIR=/tmp/ros_log` | 모델 폴더를 연결하면 홈 폴더가 root 소유가 되어 ROS 로그를 쓰지 못합니다 |
| `-v ~/.cache/huggingface:/tmp/home/.cache/huggingface` | Whisper 모델(1.6 GB). 실행 중에는 내려받지 않으므로 미리 있어야 합니다 |
| `-v ~/.cache/supertonic3:/tmp/home/.cache/supertonic3` | 음성 합성 모델 |
| `--network host -e RMW_IMPLEMENTATION -e ROS_DOMAIN_ID -e ROS_AUTOMATIC_DISCOVERY_RANGE` | Linux 호스트에서 미리 설정한 RMW·도메인·탐색 범위를 전달합니다. |
| `-e ROS_STATIC_PEERS` 또는 `-e CYCLONEDDS_URI=...` | 직접 탐색이나 사용자 XML을 쓸 때만 지정합니다. XML 파일을 읽기 전용으로 연결하고 컨테이너 내부 경로를 사용합니다. |
| `--env-file .env` | API 키. `.env`를 이미지에 복사하지 않습니다 |

개발할 때 지킬 것:

- Python 라이브러리를 추가하면 `requirements-voice.txt`에 버전과 함께 적고, apt 패키지는 위 목록에 적습니다. 이 PC에만 설치돼 있으면 도커에서 실패합니다.
- 코드에 `/home/...` 같은 절대 경로를 쓰지 않습니다. 실행에 필요한 파일은 `setup.py`에 넣고 패키지 share 폴더에서 읽습니다.
- 모델과 녹음은 이미지에 넣지 않고 볼륨으로 연결합니다. `.dockerignore`에 `.env`, `.venv-voice`, `wakeword_data`, `build`, `install`, `log`를 넣습니다.
- `build/`와 `install/`은 호스트와 컨테이너가 따로 씁니다.
- 마이크 음량(`wpctl`)은 호스트에서 맞춥니다.

## 설정값을 정한 이유

값을 바꾸면 이 표에 이유와 근거를 함께 고칩니다.

| 설정 | 값 | 이유 | 근거 |
| --- | --- | --- | --- |
| `speech_threshold` | 0.7 | "선생님"에 가장 잘 깨어남(23/24). 0.85는 작은 목소리를 놓치고, 0.3은 소음을 더 많이 받아씀 | 측정, 녹음 74개 ([비교표](README_MODELS.md)) |
| `whisper_model` | large-v3-turbo | 호출어 23/24, 명령 의도 20/20 | 측정, 같은 녹음 |
| `sample_rate` | 16000 | Whisper 입력 규격 | 규격 |
| `listen_seconds` | 5 | 부른 뒤 말이 없으면 대기로 돌아가는 시간 | 팀에서 결정 |
| `*_keywords` | ai.yaml 참고 | 확정한 말("다 풀었어요", "힌트 주세요" 등)에서 고름 | 명령 20개 측정. 준비 명령은 측정 안 함 |
| `yes_words`, `no_words` | ai.yaml 참고 | 잘못 들은 말로 풀이가 시작되지 않게 단어가 정확히 같을 때만 인정 | **임시값**, 실제 목소리로 측정 안 함 |
| `idle_phases` | ai.yaml 참고 | 작업이 끝난 상태에서만 새 명령을 받음. `BLOCKED`는 현장 확인이 필요해 뺌 | 통신 설계 v0.5 |
| `state_period_seconds` | 1 | 늦게 켜진 HMI도 상태를 받음 | **임시값** |
| `end_silence_seconds` | 0.5 | 짧으면 말이 중간에 끊기고 길면 대답이 늦어짐 | **임시값**, 다른 값과 비교 안 함 |
| `speech_pad_seconds` | 0.2 | 말의 첫소리와 끝소리가 잘리지 않게 함. `end_silence_seconds`보다 작아야 함 | **임시값** |
| `block_seconds` | 0.2 | 짧으면 계산이 늘고 길면 반응이 늦어짐 | **임시값** |
| `max_seconds` | 10 | 말이 끝나지 않아도 처리하도록 두는 상한 | **임시값** |
| 마이크 음량 | 0.46 | 최대 음량에서는 소리가 깨짐. 0.46에서는 녹음 74개의 최대 크기가 8~59%로 깨짐이 없음 | 측정 |
| `quiet_peak`, `clip_peak` | 0.03, 0.99 | 녹음이 너무 작거나 깨졌을 때 알림 | **임시값** |
| 안내 음성 `voice`, `speed` | F1, 1.1 | 1.25는 너무 빠르게 들림 | 직접 듣고 결정 |
| `quality_steps` | 12 | 미리 만드는 파일이라 시간이 걸려도 품질을 우선함 | 권장 범위의 최댓값 |
| `seeds` | 문구별 | 말끝이 덜 끊기고 억양 변화가 큰 합성 | 문구별로 12개 이상 만들어 비교 |
| `echo_seconds`, `echo_level` | 0.25, 0.12 | "~요"로 끝나는 말끝이 0.01~0.04초 만에 끊겨 울림을 더함 | 말끝 길이 측정. 크기는 **임시값** |
