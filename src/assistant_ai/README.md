# assistant_ai

[팀 통신 설정](../../docs/cyclonedds.md)은 Cyclone DDS입니다. 아래 예시는 한 PC에서 작업 관리자와 시험할 때 사용합니다. 여러 PC로 팀 통합을 할 때는 양쪽 터미널에 도메인 `50`과 `SUBNET`을 적용합니다.

AI 담당 패키지입니다. `ai_node`는 **계산식을 실제로 풀고, 방정식은 고정 예제만** 답합니다. API, 마이크, 카메라를 사용하지 않습니다. 음성은 `voice_node`가 담당하고, 규칙이 모르는 말에만 OpenAI API를 씁니다. 로봇을 움직이지 않습니다.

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
ros2 action send_goal /assistant/ai/interpret assistant_interfaces/action/InterpretRequest "{text: '3번 풀어 주세요'}"
ros2 action send_goal /assistant/ai/solve assistant_interfaces/action/SolveProblem "{problem: {text: '2x+3=11'}}"
```

| 파일 | 역할 | 현재 상태 |
| --- | --- | --- |
| `ai_node.py` | `ai/interpret`, `ai/solve` 액션 서버 | 동작 |
| `intent.py` | 의도·과목·문항 번호·요청한 물건 추출 | 키워드 규칙 |
| `llm.py` | 규칙이 모르는 말의 뜻을 GPT-4o에 묻고 확인 질문으로 바꿈 | 동작 (`voice_node`에서만 사용) |
| `solver.py` | 해설·검산·판서 줄 | 계산식은 실제 계산, 방정식은 고정 예제 `2x+3=11`만 |
| `voice_node.py` | 마이크·스피커와 작업 관리자 연결, `ai/speak` 액션 서버 | 동작 (가짜 작업 관리자로 시험) |
| `voice.py` | 호출어 대화 순서 | 동작 |
| `speech.py` | 말소리 구간 찾기, Whisper 전사 | 동작 |
| `explain.py` | 계산식의 답, 힌트, 풀이, 판서할 줄 | `ai/solve`에 연결, 힌트는 연결 전 |
| `reading.py` | 수식을 한글로 바꿔 읽기 | 동작 |
| `speaker.py` | Supertonic 합성, 재생 | 동작 |
| `cloud.py` | 물건 윤곽과 depth로 3D 점, 면의 방향, 실제 크기 계산 | 동작 (자와 책 윗면으로 확인, 표지는 미확인) |
| `vision_node.py` | 카메라 영상을 받아 `ai/observe`에 답하는 액션 서버 | 물건 찾기 동작 (저장 사진으로 시험, 실제 카메라는 미확인). 문항 판독은 미구현 |
| `detect.py` | 학습한 모델로 물건의 윤곽 찾기 | 동작 |
| `vision.py` | 찾은 물건의 가운데 좌표, 책이 닫혔는지 판단 | 동작 |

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

- **질문을 받은 동안** (`phase=WAITING_USER`): 호출어 없이 답합니다. 문항 번호, 선택지 문구, 긍정·부정 단어 순서로 맞춰 보고 하나로 정해질 때만 보냅니다. 모르는 말은 질문마다 한 번만 "다시 말해주세요~"라고 합니다.
- **작업 중** (`idle_phases`에 없는 상태): 새 명령은 보내지 않고 "잠시만요."라고 합니다.
- **작업 관리자가 없을 때:** 소리 없이 `input/state`에 `ERROR`, `NO_TASK_MANAGER`를 보냅니다.
- `ai/speak`의 결과 코드는 `OK`, `CANCELED`, `EMPTY_TEXT`, `AUDIO_ERROR`입니다. 질문은 작업 관리자가 `ai/speak`로 읽어야 합니다.
- **물건 가져오기:** "펜과 지우개 주세요"처럼 말하면 의도는 `FETCH`이고 말한 물건만 순서대로 담습니다. 로봇이 움직이는 명령이라 물건 이름, 달라는 말, 조사 외에 다른 말이 섞이면 규칙은 인정하지 않습니다. 물건은 `InterpretRequest` 결과의 `class_ids`에 `["pen", "eraser"]`로 싣습니다.
- **공부 준비:** "공부 준비해 주세요"(또는 "공부 준비해 줘")라고 하면 수학책, 펜, 지우개를 차례로 가져옵니다. 의도는 `PREPARE`가 아니라 `FETCH`이고 `class_ids`는 `["math_book", "pen", "eraser"]`이라, 세 물건을 하나씩 말한 것과 같습니다. 작업 관리자의 `PREPARE`는 수학책만 가져오므로 쓰지 않습니다. "수학 공부 준비해 주세요"처럼 조금 다르게 말하면 LLM이 뜻을 읽고 "… 가져다드릴까요?"라고 되묻습니다.
- **물건 정리하기:** "펜 정리해 주세요"처럼 물건을 말하면 의도는 `RETURN`이고 말한 물건만 `class_ids`에 담습니다. 물건 없이 "정리해 주세요"라고 하면 `CLEANUP`이며 가져온 물건을 모두 정리하고 학습 세션을 끝냅니다. `RETURN`은 세션을 끝내지 않습니다. 둘 다 접수되면 "정리할게요~"라고 합니다. `FETCH`와 `RETURN`이 아니면 `class_ids`는 비웁니다.
- **채점할 페이지:** 쪽은 명령 문장(`왼쪽 페이지 다 풀었어요`)에만 들어 있고 `InterpretRequest` 결과에는 담을 칸이 없습니다. 작업 관리자가 쓰려면 문장에서 읽거나 칸을 추가해야 합니다.
- **규칙이 모르는 말:** "선생님" 뒤에 한 말의 받아쓴 글자만 GPT-4o로 보냅니다. 예를 들어 "틀린 거 지우고 싶어요"에는 "지우개 가져다드릴까요?"라고 묻고, 긍정해야 `지우개 주세요`를 제출합니다. LLM의 답을 그대로 보내지 않습니다.
- LLM을 쓰려면 실행 전에 `set -a; source .env; set +a`로 `OPENAI_API_KEY`를 넣습니다. 키가 없거나 인터넷이 끊기면 규칙만으로 동작합니다.
- 로그에는 보낸 명령과 대답만 남기고, 무시한 대화는 남기지 않습니다.
- 못 알아들은 원인을 찾을 때만 `log_heard:=true`를 더합니다. 들은 말마다 기다리던 것, 길이, 크기(dB), 확신, 받아쓴 글과 반응을 `자세히 |`로 시작하는 줄에 남깁니다. 옆 사람의 말도 글자로 남으므로 평소에는 끕니다. 소리는 저장하지 않습니다.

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

ROS 없이 대화만 시험합니다. 마이크로 듣고 스피커로 대답합니다. 알아들은 명령은 화면에 표시만 하며 로봇에 보내지 않습니다. 음성은 저장하거나 외부로 보내지 않습니다. 로봇이 작업 중인 상황은 `live_test.py --busy`로 시험합니다. GPT-4o가 되묻는 것까지 시험하려면 `set -a; . ./.env; set +a` 뒤에 `live_test.py --llm`을 실행합니다. 이때만 호출어 뒤에 한 말 중 규칙이 모르는 글자를 OpenAI로 보냅니다.

| 상황 | 반응 |
| --- | --- |
| "선생님" | "네. 부르셨어요?" 후 명령을 기다림 |
| "선생님, 정리해 주세요" | 가져온 물건을 모두 정리. 작업 관리자가 명령을 받으면 "정리할게요~" |
| "선생님, 펜 정리해 주세요"처럼 물건을 정리해 달라는 말 | 말한 물건만 정리. 안내는 위와 같음 |
| "선생님, 다 풀었어요" | "왼쪽 페이지인가요, 오른쪽 페이지인가요?" "왼쪽이요"라고 답하면 "왼쪽 페이지 다 풀었어요"로 처리. 문제 푸는 사람 기준이며, 못 알아들으면 한 번 더 묻고 대기 |
| "선생님이 그러셨어"처럼 명령이 아닌 말 | 무시 |
| 부른 뒤 모르는 말 | "다시 말해주세요~" 또 모르면 "대기할게요~" 후 대기 |
| 부른 뒤 5초 동안 말이 없음 | "대기할게요~" 후 대기 |
| "선생님, 수학책 주세요"처럼 물건을 달라는 말 | 작업 관리자가 명령을 받으면 "가져다드릴게요~" |
| "선생님, 힌트 주세요"처럼 번호가 없음 | "몇 번 문제예요?" "3번"이라고 답하면 "3번 힌트 주세요"로 처리. "한 번"처럼 글자로 적힌 번호는 "1번 맞나요?"로 확인 |
| "선생님, 시간 알려주세요" | "지금은 이천이십육년 십이월 이십구일 오후 아홉 시 오 분이에요."처럼 바로 대답. 로봇 명령이 아니어서 작업 중에도 답함 |
| 작업 중에 부름 | "잠시만요." 명령은 받지 않음 |

로봇이 말하는 동안에는 듣지 않습니다. 기다리는 시간과 명령 단어는 [ai.yaml](config/ai.yaml)에서 바꿉니다.

### 문장 녹음과 정확도 측정

[sentences.yaml](wakeword/sentences.yaml)의 문장 52개(명령 32개, 네/아니요 10개, 번호 10개)를 녹음하고 정답과 비교합니다. 학습에는 쓰지 않습니다.

```bash
cd ~/cobot2_ws
python3 src/assistant_ai/wakeword/sentences.py record 1   # 녹음. 끝의 숫자는 회차
python3 src/assistant_ai/wakeword/sentences.py score 1    # 채점. GPU 사용
```

Enter를 누르고 화면의 문장을 읽습니다. `r`은 앞 문장을 다시 녹음하고 `q`로 끝냅니다. 다시 실행하면 남은 문장부터 이어집니다. 말투나 사람을 바꿀 때는 회차를 올립니다. 녹음은 Git에서 제외한 `wakeword_data/sentences/`에만 저장됩니다.

채점은 규칙만 쓰고 LLM은 부르지 않습니다. "못 알아들음"은 로봇이 되묻는 실수이고, "잘못 알아들음"은 엉뚱한 명령을 실행하는 실수라 더 위험합니다.

2026-12-29에 한 사람이 39문장을 두 번 녹음한 결과입니다. 로봇이 움직이는 소음 속에서는 아직 재지 않았습니다.

| 설정 | 1회차 | 2회차 | 엉뚱한 명령 |
| --- | --- | --- | --- |
| "선생님"만 미리 알려 줌 | 35 | 26 | 0 |
| 호출 힌트에 "수학책"을 더하고 말끝의 지어낸 말을 지움 | 37 | 30 | 0 |
| **명령을 기다릴 때 물건 이름도 알려 줌 (사용 중)** | **37** | **32** | **0** |
| 못 알아들으면 명령 문장을 모두 알려 주고 다시 받아쓰기 (버림) | 명령 29개 중 27 | 명령 29개 중 26 | 1회차 2, 2회차 1 |

두 녹음을 보며 고쳤으므로 새 녹음에서는 더 낮을 수 있습니다. 번호 대답 10개는 나중에 1회차만 녹음해 8개가 맞았습니다. "4번"과 "10번"은 못 알아들어 다시 물으며, 다른 번호로 잘못 들은 것은 없습니다.

- Whisper는 말이 끝난 뒤의 작은 소리를 "감사합니다", "선생님"으로 지어냅니다. 이런 소리는 대부분 -34~-42 dB로 실제 말(-22~-29 dB)보다 작습니다. 그래서 작고 확신도 낮은 소리는 무시합니다.
- 실제 마이크 시험에서는 "네. 부르셨어요?" 뒤에 바로 말하면 앞부분이 잘렸습니다. 음성 파일 끝의 무음 0.8초 동안 마이크가 꺼져 있었기 때문이며, 이제 무음은 재생하지 않습니다.
- 고친 뒤 노트북에서 1m쯤 떨어져 실제 마이크로 시험했습니다. 부른 뒤 명령까지 10번 중 9번 이어졌고, 그중 1번은 "다시 말해주세요~" 뒤에 성공했습니다. 실패한 1번은 "해주세요"로 들렸습니다. 말소리는 -28~-36 dB였고, 옆에서 나눈 대화 3마디에는 반응하지 않았습니다. 로봇 소음은 없었습니다.
- 조사로 시작하는 "랑 펜 주세요"는 앞 물건이 잘린 말이므로 바로 실행하지 않습니다.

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

물건이 안 보일 때(`missing_*`), 집기에 실패했을 때(`failed`)의 음성은 만들어 두었지만, 로봇이 결과를 알려줘야 해서 아직 연결하지 않았습니다.

하나만 다시 만들려면 `make_sounds.py busy`처럼 이름을 붙입니다. 말끝이 딱딱하면 문구 끝의 마침표를 `~`로 바꾸고, 억양이 어색하면 `seeds`의 번호를 바꿔 다시 만들고 들어 봅니다. 번호가 같으면 같은 음성이 나옵니다. 말끝이 뚝 끊기지 않도록 옅은 울림을 더하며, 크기는 `echo_level`로 조절합니다.

AI로 합성한 목소리이며 특정인의 목소리를 복제하지 않았습니다.

## 카메라 화면 확인과 사진 촬영

책상 위에 고정한 C270(`desk`)은 물건을 찾고, D435i(`page`)는 페이지를 읽습니다. 노란 선은 화면 중심이며 저장한 사진에는 들어가지 않습니다.

```bash
python3 src/assistant_ai/vision/capture.py desk cover1   # C270. cover1은 촬영 회차 이름
```

D435i는 카메라 노드를 먼저 켭니다. 브링업을 `camera:=true`로 켰다면 그대로 씁니다.

```bash
ros2 run realsense2_camera realsense2_camera_node --ros-args -r __ns:=/ -r __node:=camera -p rgb_camera.color_profile:=1280x720x30 -p align_depth.enable:=true -p enable_gyro:=false -p enable_accel:=false
python3 src/assistant_ai/vision/capture.py page page1    # 다른 터미널에서
```

창을 클릭한 뒤 스페이스바로 저장, `d`로 방금 것 삭제, `q`로 종료합니다. 사진은 Git에서 제외한 `datasets/study_items/`에 저장됩니다. 카메라 경로는 [capture.yaml](vision/capture.yaml)에서 바꿉니다.

## 물건 인식 모델 학습

손목 D435i 사진에서 수학책, 펜, 지우개, 칠판지우개의 윤곽을 찾는 모델을 학습하고 비교합니다. 사진(`png`)과 같은 이름의 정답(`txt`, YOLO 세그멘테이션 형식)이 `datasets/study_items/`에 있어야 합니다. NVIDIA GPU가 필요합니다.

```bash
cd ~/cobot2_ws
python3 -m venv --without-pip .venv-vision && touch .venv-vision/COLCON_IGNORE   # 설치는 처음 한 번만
python3 -m pip --python .venv-vision/bin/python install -r src/assistant_ai/requirements-vision.txt
python3 -m pip --python .venv-vision/bin/python install --no-deps albumentations==2.0.8 albucore==0.0.24
.venv-vision/bin/python src/assistant_ai/vision/train.py                          # 모델 4개 모두
.venv-vision/bin/python src/assistant_ai/vision/train.py yolo26s-seg --output runs/test   # 하나만, 다른 폴더에
```

모델별 가중치는 `runs/vision/<모델>/weights/best.pt`, 점수는 `runs/vision/results.json`에 저장되며 Git에서 제외합니다. 설정은 [train.yaml](vision/train.yaml)에서 바꿉니다. 한 회차 안에서 장면을 바꿔 찍었다면 `scene_starts`에 바뀐 사진 번호를 적어, 장면마다 시험용 사진이 남게 합니다.

### 팀이 함께 쓰는 모델

[models/study_items.pt](models/study_items.pt)(23 MB)는 사진 675장으로 학습한 YOLO26s입니다. 저장소를 받으면 따로 옮기지 않고 쓸 수 있습니다. 찾는 물건은 `math_book`, `pen`, `eraser`, `board_eraser`입니다. 학습 사진은 들어 있지 않습니다.

- 새로 학습해도 이 파일은 바뀌지 않습니다. 점수를 비교해 더 나을 때만 복사해 바꿉니다. 바꿀 때마다 저장소가 23 MB씩 커집니다.
- `.pt` 파일은 불러올 때 코드가 실행될 수 있으므로 이 저장소의 파일만 씁니다.
- Ultralytics YOLO로 만든 가중치이며 파일에 AGPL-3.0으로 표시되어 있습니다. 저장소의 Apache-2.0과 다릅니다.

### 실시간 화면으로 확인

학습한 모델이 D435i 화면에서 찾은 물건의 윤곽을 보여 줍니다. 카메라 노드를 먼저 켭니다. 로봇은 움직이지 않습니다.

```bash
source /opt/ros/jazzy/setup.bash
.venv-vision/bin/python src/assistant_ai/vision/live.py
```

깜빡임을 줄이려고 최근 5장 중 3장 이상에서 찾은 물건만 표시합니다.

못 찾거나 잘못 찾은 장면에서 스페이스바를 누르면 원본 사진이 `datasets/live_check/`에 저장됩니다. 윤곽을 그려 학습 사진에 더하면 약점을 줄일 수 있습니다. `q`로 종료합니다. 모델과 확신도 기준은 [live.yaml](vision/live.yaml)에서 바꿉니다.

### 3D 점과 책 크기 확인

찾은 책의 윤곽 안쪽만 depth로 3D 점(포인트 클라우드)으로 바꾸고 실제 크기를 잽니다. 카메라 노드를 `align_depth.enable:=true`로 먼저 켭니다. 로봇은 움직이지 않습니다.

```bash
source /opt/ros/jazzy/setup.bash
.venv-vision/bin/python src/assistant_ai/vision/cloud_view.py
```

| 표시 | 뜻 |
| --- | --- |
| `cover` / `top` | 표지처럼 넓은 면 / 위에서 본 얇은 윗면 |
| `ok` (초록) | 표지는 30 x 22 cm, 윗면은 길이 22 cm와 2 cm 안에서 맞음 |
| `small` (노랑) | 다른 책에 가려졌거나 화면 밖으로 나감 |
| `big` (빨강) | 윤곽이나 거리를 잘못 잼 |
| `little depth` (빨강) | 거리값이 부족함. 너무 가까우면 늘어남 |
| `not flat`, `side view` (빨강) | 한 평면으로 보이지 않음, 면을 스치듯 옆에서 봄 |

스페이스바를 누르면 `datasets/cloud_check/`에 컬러, depth, 렌즈 값과 3D 점(`.ply`)을 저장합니다. 면의 위치는 depth로, 테두리는 윤곽으로 구합니다. 얇은 가장자리의 depth는 뒤쪽 배경과 섞이기 때문입니다. 좌표는 카메라 기준(m)이며, 로봇 기준으로 바꾸려면 핸드아이 캘리브레이션이 필요합니다. 설정은 [cloud.yaml](vision/cloud.yaml)에서 바꿉니다.

2026-12-29에 약 28 cm 거리의 쇠자로 확인한 결과 5 cm는 5.02 cm, 8 cm는 8.03 cm로 나왔습니다. 책꽂이에 꽂힌 수학책의 윗면(22 cm)은 약 23 cm 거리에서 20장 평균 22.3 cm, 표준편차 0.6 cm였습니다. 윗면의 폭은 벌어진 책장과 책등이 함께 들어가 실제 두께 1 cm보다 크게 나옵니다.

### 페이지를 똑바로 찍기

카메라가 페이지를 정면으로 보는지 각도로 보여 주고 스페이스바를 누르면 0.1초마다 계속 찍고, 다시 누르면 멈춥니다. 화면 가운데 네모 안의 면을 depth로 재며, 똑바로 보면 0도입니다. 휘어진 페이지는 네모 안의 평균 방향입니다. 사진은 Git에서 제외한 `datasets/pages/tilt/`에 각도와 함께 저장됩니다.

```bash
.venv-vision/bin/python src/assistant_ai/vision/tilt_view.py normal   # normal은 촬영 회차 이름
```

페이지 촬영 해상도는 1280x720입니다. 2026-12-29에 같은 높이에서 찍은 문제 5곳을 비교했을 때 모두 1920x1080보다 또렷했습니다.

사진마다 로봇 자세와 거리를 `datasets/pages/tilt/<회차>_log.csv`에 한 줄씩 남깁니다. 로봇 값은 읽기만 하며, 로봇이 꺼져 있거나 0.3초 안에 답하지 않으면 그 칸은 비웁니다. 로봇 값까지 남기려면 `install/setup.bash`를 source하고 로봇과 같은 `ROS_DOMAIN_ID`에서 실행합니다.

| 열 | 뜻 |
|---|---|
| `j1_deg` ~ `j6_deg` | 관절값(도), `aux_control/get_current_posj` |
| `x_mm`, `y_mm`, `z_mm` | 로봇 베이스 기준 TCP 위치(mm), `aux_control/get_current_posx`의 `ref=0`. **카메라 위치가 아님** |
| `rx_deg`, `ry_deg`, `rz_deg` | TCP 방향(도), 두산 posx의 ZYZ 오일러각 |
| `solution_space`, `tcp_name` | 자세 번호, 그때 설정된 TCP 이름 |
| `center_depth_mm` | 화면 정중앙까지의 거리(mm). 카메라 기준 |
| `page_distance_mm`, `tilt_*_deg` | 화면 가운데 네모 안 종이면까지의 거리(mm)와 기운 각도(도) |
| `depth_image` | 픽셀마다 거리(mm)를 담은 16비트 PNG. 컬러 사진과 픽셀이 맞음, 0은 값 없음 |
| `fx`, `fy`, `cx`, `cy` | 렌즈 값(픽셀) |

로봇 값은 사진이 도착한 직후에 읽으므로, 로봇이 멈춘 상태에서 찍은 줄만 사용합니다.

촬영 방법은 다음과 같습니다. 2026-12-29에 찍은 p.78 사진 12장으로 정했습니다.

| 항목 | 방법 | 이유 |
|---|---|---|
| 거리 | 22~23 cm | 가까울수록 번짐에 비해 글씨가 커짐. 페이지 절반(약 22 x 15 cm)이 여유 있게 들어감 |
| 장수 | 페이지 맨 위에서 맨 아래로 훑으며 0.1초마다 | 한 장보다 여러 장에서 고른 결과가 정확함(아래 표) |
| 위치 | 페이지를 화면 왼쪽 1/4 밖에 두기 | 왼쪽 320픽셀의 선명도가 0.17~0.27로, 나머지(0.27~0.37)보다 낮음. 원인은 확인하지 않음 |
| 조명 | 옆에서 비춰 카메라 그림자 없애기 | 같은 종이의 밝기가 118~192로 차이 남 |

글씨 크기 자체는 충분합니다. 또렷한 식 8개를 줄여 PaddleOCR-VL-1.6으로 읽었을 때 1 cm당 17픽셀까지 모두 맞았고(쉼표 보정 포함), 13픽셀에서 4개가 틀렸습니다. 22~23 cm에서는 약 40픽셀입니다.

로봇에 달린 카메라로 78, 79쪽을 다시 찍어 식을 읽은 결과입니다. 가까울수록 좋았고, 남은 오류는 대부분 작은 지수 2를 3으로 읽은 것이었습니다.

| | 약 20~22 cm | 약 27~29 cm |
|---|---|---|
| 78쪽 | 12/12 | 10/12 |
| 79쪽 | 7/10 | 6/8 |

### 글씨를 읽는 모델(OCR)

`PaddleOCR-VL-1.6`(0.9B, Apache-2.0, 무료)을 쓰기로 했습니다. 노트북 GPU에서 돌아가므로 사진을 외부로 보내지 않습니다.
아직 노드에는 연결하지 않았습니다. 2026-12-29에 직접 찍은 사진으로 비교한 결과는 다음과 같습니다.

| 모델 | 인쇄된 식 57장 | 손글씨 답 16개(축소) | 한 장 시간 |
|---|---|---|---|
| **PaddleOCR-VL-1.6** | **51** | **15** | 약 0.3초(GPU) |
| GLM-OCR | 47 | 14 | 약 0.3초(GPU) |
| PP-FormulaNet_plus-M | 47 | 14 | 약 1.2초(CPU) |

- 인쇄된 식은 p.78의 12문제를 거리, 크기, 보정만 바꾼 것이라 서로 다른 식 57개가 아닙니다.
- 손글씨는 휴대폰으로 찍은 p.131의 답을 로봇 카메라 크기로 줄인 것입니다. 로봇 카메라로 찍은 손글씨는 아직 확인하지 않았습니다.
- 인쇄된 식의 오답 6장 중 4장은 `2.1`을 `2,1`로 읽은 것입니다. 숫자 사이 쉼표를 소수점으로 바꾸면 해결됩니다.
- 손글씨 오답은 `5`를 `1/5`로 읽은 것입니다. GLM-OCR도 똑같이 틀려서, 두 모델이 일치해도 항상 맞지는 않습니다.
- GPU 메모리는 1.7 GB를 씁니다.

한 장만 읽지 않고, 페이지를 위에서 아래로 훑으며 찍은 여러 장에서 문제마다 확신도가 가장 높은 결과로 갱신하기로 했습니다. 문제와 정답은 미리 저장하지 않습니다. 2026-12-29에 78, 79쪽을 약 20~22 cm에서 훑은 사진으로 22문제를 비교했습니다.

| 고르는 방법 | 맞은 문제 |
|---|---|
| 처음 보인 한 장 | 15/22 |
| 가장 또렷한 한 장 | 18/22 |
| 여러 장을 겹친 사진 | 18/22 |
| 가장 많이 나온 결과 | 20/22 |
| **확신도가 가장 높은 결과** | **21/22** |

20과 21의 차이는 작아서 다른 페이지로 다시 확인해야 합니다. 틀린 한 문제(79쪽 6번)는 식 아래에 인쇄된 표시가 함께 잘린 것이 원인이라 여러 장을 읽어도 고쳐지지 않았습니다. 확신도 0.98 이상은 159장 모두 맞았고, 이 틀린 문제의 최고 확신도는 0.868로 맞은 문제(0.952 이상)보다 낮았습니다. 읽는 데 한 장에 약 0.3초가 걸리므로 찍은 뒤에 읽습니다. 확신도가 0.98을 넘은 문제를 그만 읽으면 307장 대신 98장만 읽고도 결과가 같았습니다. 책이 펼쳐진 위치는 고정되어 있지 않으므로, 훑기 전에 책 전체가 보이는 곳에서 비전으로 책을 찾아 시작점과 끝점을 계산합니다(아래 "훑을 페이지 찾기"). 문제의 위치는 사람이 표시했으며 자동으로 찾는 기능은 아직 없습니다.

### 훑을 페이지 찾기

[page.py](assistant_ai/page.py)의 `find_scan`은 책 전체가 보이는 사진 한 장과 depth에서 답한 쪽 페이지의 훑기 시작점, 끝점, 종이 방향을 구합니다. 책의 위치는 매번 달라도 되지만, 문제 푸는 사람은 늘 같은 쪽에 앉는다고 봅니다. 그래서 책의 위아래는 글씨를 읽지 않고 `page_up`으로 정합니다. **가상의 책으로만 검사했으며**, 실제 펼친 책으로는 아직 시험하지 않았고 노드에도 연결하지 않았습니다.

책을 찾을 때와 훑을 때 모두 손목을 180도 돌린 방향(사진에서 책이 거꾸로 보임)을 씁니다. 2026-12-29에 78쪽 근처를 찍은 사진에서 종이의 어두운 곳과 밝은 곳의 밝기 비가 0도는 0.67, 180도는 0.74로 180도의 그림자가 옅었습니다(1이면 고름). 화면 왼쪽 1/4은 두 방향 모두에서 흐려(0.22~0.29, 나머지 0.26~0.37) 그림자가 아니라 카메라 쪽 문제로 보입니다. 약 21 cm 거리에서 45~135도로 돌리면 페이지 폭 22 cm가 화면에 다 들어오지 않습니다. 사진은 글씨가 바로 서도록 180도 돌린 뒤 읽습니다.

구하지 못하면 이유를 알립니다: `cut`(책이 화면 밖으로 잘림), `not open`(펼친 책 크기가 아님), `turned`(너무 돌아가 있음). 카메라 높이 50 cm에서는 약 13도, 60 cm에서는 약 29도까지 돌아간 책이 화면에 다 들어옵니다(렌즈 값으로 계산).

### 힌트와 풀이 만들기

[explain.py](assistant_ai/explain.py)는 OCR이 읽은 계산식에서 답, 힌트(1~2문장), 풀이(최대 5문장)를 만듭니다. LLM을 쓰지 않고 분수로 정확히 계산하며, 힌트에는 숫자를 넣지 않아 답이 드러나지 않습니다. 정수, 소수, 분수의 사칙연산과 거듭제곱만 다루고, 식 안에 괄호로 묶은 계산이나 문자(x), 글로 된 문제는 답을 지어내지 않고 못 한다고 알립니다. 2026-12-29에 78, 79쪽 22문제 중 확신도 0.95 이상인 21문제의 답이 모두 맞았습니다. 아직 노드에는 연결하지 않았습니다.

힌트와 풀이 문장은 음성으로만 알려 주고, 로봇은 수식만 판서합니다.

**판서를 시작할 때 안내를 읽고, 풀이는 답을 쓰기 시작할 때 읽습니다.** 78·79쪽 22문제에서 풀이 음성은 7~25초, 판서는 46~141초입니다(판서는 로봇 속도 설정으로 계산하고 근의 공식 실측 86초에 맞춘 값). 풀이를 처음부터 읽으면 약 85초를 말없이 쓰지만, 답을 쓸 때 읽으면 음성과 판서가 10초 이내 차이로 끝나고 학생이 식을 보면서 듣습니다.

`ai/solve`의 `explanation`은 **첫 줄이 시작 안내**(`config/ai.yaml`의 `solve_intro`), **다음 줄부터 풀이**입니다. 관리자는 `WRITE`와 함께 첫 줄을 `ai/speak`로 보내고, 로봇이 답을 쓰기 시작했다고 알리면 나머지를 보내야 합니다. 관리자와 로봇의 이 연결은 아직 없습니다.

`voice_node`는 `task/state`에 풀이가 올라오면 두 음성을 **미리 만들어 둡니다**. 합성에 4~8초가 걸려, 답을 쓰기 시작한 뒤에 만들면 그만큼 늦게 말하기 때문입니다. 관리자가 보낸 문장이 미리 만든 문장과 다르면 그 자리에서 새로 만듭니다.

- **음성:** [reading.py](assistant_ai/reading.py)가 `-9/20`을 "마이너스 이십분의 구"처럼 바꾸고, `ai/speak`로 받은 모든 문장에 적용합니다. 합성한 힌트와 풀이 4개를 Whisper로 되받아쓴 내용이 모두 같았습니다. 힌트는 약 9초, 풀이는 20~25초입니다.
- **판서:** 책과 같은 모양이 되도록 분수는 세로로, 곱하거나 더하는 음수는 괄호로 씁니다. 식 맨 앞에 혼자 있는 음수만 괄호를 뺍니다. 나눗셈은 역수의 곱셈으로 바꿔 최대 3줄입니다. `board_lines`는 `\left(-\frac{9}{20}\right)×...` 같은 LaTeX이므로 관리자 화면에서는 수식으로 바꿔 그려야 합니다. 괄호 때문에 쓰는 시간의 중간값은 약 81초에서 102초로 늘지만, 읽기 쉬운 쪽을 골랐습니다. 로봇 담당의 수학 글꼴(`math_font.py`)로 78·79쪽 22문제가 모두 보드 안에 들어가는 것을 확인했습니다(2026-12-29).

### 물건 좌표 보내기 (`ai/observe`)

작업 관리자가 물건 종류를 주고 물으면, 손목 카메라의 새 영상 5장에서 찾아 좌표로 답합니다. 카메라 노드를 `align_depth.enable:=true`로 먼저 켭니다. 이 노드는 로봇을 움직이지 않고, 사진을 저장하거나 외부로 보내지 않습니다.

```bash
ros2 launch assistant_ai ai.launch.py vision:=true   # 저장소 루트에서 실행. .venv-vision을 사용
```

비전 라이브러리를 시스템 Python에 설치한 도커에서는 `vision_python:=python3`을 더합니다.

| 답(`Scene`) | 내용 |
| --- | --- |
| `objects` | 요청한 종류 중 보이는 물건. 없으면 빈 목록이고 `code`는 `OK` |
| `grasp_pose.position` | 물건에서 보이는 면의 가운데. **카메라 기준** m이며 로봇 기준 변환은 받는 쪽이 함 |
| `grasp_pose.orientation` | 펜과 지우개의 긴 쪽이 향하는 방향. 카메라가 똑바로 내려다볼 때 **카메라 z축 회전**이며, 0도는 화면 가로, 양수는 화면에서 시계 방향, 범위는 -90~90도. **모르면 네 값 모두 0**. 수학책은 기본값(0, 0, 0, 1)이며 뜻이 없음 |
| `grasp_valid` | 거리값이 부족하면 `false`. 이때 좌표를 쓰면 안 됨 |
| `book_state` | 표지가 30 x 22 cm면 `CLOSED`, 더 크면 `OPEN`. 윗면만 보이거나 화면 밖으로 잘리면 `UNKNOWN` |
| `verification` | `VERIFY`로 물었을 때 찾던 물건이 화면에 보이면 `MATCH`, 없으면 `MISMATCH`, 같은 종류가 여럿이면 `UNKNOWN`. **정확한 자리에 놓였는지는 확인하지 않음** |
| `occupancy` | 항상 `UNKNOWN`. 빈자리는 판단하지 않음 |
| `code` | `OK`, `CANCELED`, `CAMERA_UNAVAILABLE`(3초 동안 새 영상 없음), `NOT_IMPLEMENTED`(`READ_PAGE` 등) |

- 물건은 종류마다 하나라고 보고 `math_book_1`처럼 이름을 붙입니다. 같은 종류가 둘 이상 보이면 화면 왼쪽부터 번호를 매깁니다.
- `zone_id`는 요청한 구역 이름을 그대로 돌려줍니다. `desk`와 `bookshelf`에서는 [ai.yaml](config/ai.yaml)의 `places`에 적은 물건별 자리 이름을 씁니다. 실제 위치를 재서 정한 이름이 아닙니다.
- **"수학책 주세요" 순서 (2026-12-29 확정):** 홈 → 책꽂이가 보이는 자세 → 카메라로 책 찾기 → 집기 → 사용자 앞 고정좌표에 놓기 → 홈. 책상을 보러 가지 않으므로 빈자리와 놓인 결과를 확인하지 않습니다.
- **"펜 주세요" 순서:** 홈 → 노란 컵이 위에서 보이는 자세 → 카메라로 펜 찾기 → 집어서 위로 뽑기 → 사용자 앞 고정좌표에 놓기 → 홈. 펜은 컵에 세워 둡니다(2026-12-29 결정). AI는 펜의 위치와 기운 방향을 보내며, 얼마나 기울었는지는 보내지 않습니다.
- **"지우개 주세요" 순서 (2026-12-29 확정):** 홈 → 지우개 자리가 위에서 보이는 자세 → 카메라로 지우개 찾기 → 집기 → 사용자 앞 고정좌표에 놓기 → 홈. 지우개 자리는 책상의 분홍색 테이프 위입니다.
- **시연 준비:** 내려놓을 곳에는 책이나 종이처럼 납작한 것만 둡니다. 빈자리를 확인하지 않고 그 위에 놓으므로, 컵이나 펜이 있으면 물건이 떨어지거나 로봇이 부딪힐 수 있습니다.
- 흰 풀은 수학책으로 잘못 찾을 수 있어 작업 공간에서 치웁니다.
- 방향은 화면 끝에서 잘렸거나 위에서 봐 짧게 보이면 모른다고 답합니다. 펜이 얼마나 기울었는지는 보내지 않습니다. 똑바로 선 펜도 화면 가장자리에서는 기운 것처럼 보이므로, 컵을 화면 가운데에 두고 찍습니다. 인터페이스 문서는 아직 회전값을 쓰지 않기로 되어 있어, 로봇이 쓰려면 먼저 합의해야 합니다.
- 어느 지점을 기준으로 잡을지는 로봇 담당과 정하기 전이라 우선 가운데를 보냅니다.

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
| `call_hint` | "선생님 수학책" | "수학책"을 "수학집"으로 듣는 일이 줄어듦. "선생님" 인식은 23/24, 비슷한 말 오인은 7/50으로 그대로 | 측정, 녹음 2회차 |
| `listen_hint` | "수학책 펜 지우개" | "지우개"를 "지옥"으로 듣는 일이 줄어듦. 네/아니요에는 쓰지 않음("네"를 "아멘"으로 들은 적이 있음) | 측정, 녹음 2회차. 다른 말 74개에서 가져오기 명령이 생기지 않음 |
| `quiet_db`, `quiet_logprob` | -34, -0.6 | 말하지 않았는데 "수학책", "감사합니다"가 적힘. 이런 소리 37개 중 34개가 걸러지고 실제로 한 말 102개는 하나도 걸러지지 않음. 멀리서 또렷하게 한 말이 지워지지 않게 확신도 함께 봄. "선생님"은 작아도 무시하지 않음: 무시하면 목소리를 10 dB 줄인 녹음에서 인식이 24개 중 3개로 떨어짐 | 측정, 녹음 102개. 1m 거리에서는 "펜 주세요"가 -35 dB에서도 인식됨 |
| 힌트를 베낀 글 | 힌트 없이 다시 받아쓰기 | "수학책이랑 펜"이라고 말했는데 힌트인 "수학책 펜 지우개"로 적힘 | 실제 마이크 시험 1번 |
| 안내 음성 끝의 무음 | 0.1초만 남김 | 재생이 끝나야 마이크가 켜져 말의 앞부분이 잘림 | 실제 마이크 시험, 파일 4개 길이 측정 |
| `phantoms` | ai.yaml 참고 | 조용할 때 Whisper가 지어낸 말이 명령 뒤에 붙어 명령을 놓침 | 측정, 녹음 2회차 |
| `sample_rate` | 16000 | Whisper 입력 규격 | 규격 |
| `listen_seconds` | 5 | 부른 뒤 말이 없으면 대기로 돌아가는 시간 | 팀에서 결정 |
| 명령 문장(`grade`, `hint`, `solve`, `cleanup`) | "다 풀었어요", "N번 힌트 주세요", "N번 풀어 주세요", "정리해 주세요" | 학생이 외울 말을 하나씩으로 줄이고, 문장이 같을 때만 바로 실행해 엉뚱한 명령을 막음. 공부 준비 명령은 뺌 | 2026-12-29 결정. 실제 목소리로 측정 안 함 |
| `tidy_keywords` | "정리해 주세요", "정리해 줘"와 띄어쓰기만 다른 말 | 가져오기처럼 물건별로 정리하기로 함. 의도를 `CLEANUP`과 나눈 이유는 `CLEANUP`이 끝나면 작업 관리자와 HMI가 학습 세션을 닫기 때문 | 2026-12-29 사용자 결정. 실제 목소리로 측정 안 함 |
| `time_sentences`, `utc_offset_hours` | ai.yaml 참고, 9 | 정해진 문장일 때만 답함. 도커는 시간대가 세계 표준시인 경우가 많아 한국 시각(+9시간)을 직접 정함. 시각은 노트북 시계를 따름 | 사용자 요청. 합성 음성으로만 확인 |
| `page` 질문 | "왼쪽 페이지인가요, 오른쪽 페이지인가요?" | 한 번에 한 페이지만 채점하기로 함 | 사용자 결정 |
| 문항 번호 "두 번" → 2번 | LLM이 바꿔 되물음 | "2번"을 "두 번"으로 받아쓰는 일이 있고, "한 번"은 3번을 잘못 들은 것일 수 있어 바로 실행하지 않음 | 합성 음성과 이전 녹음에서 확인 |
| `prepare_keywords` | "공부 준비해 주세요", "공부 준비해 줘" | 로봇이 물건 세 개를 옮기는 명령이라 문장이 같을 때만 바로 인정하고, 다르게 말하면 되물음 | 사용자 결정 (2026-12-30). 합성 음성과 모의 작업 관리자로만 확인 |
| 물건 키워드, `filler_keywords` | ai.yaml 참고 | 정해진 말로만 된 문장을 인정해 "칠판지우개", "펜 말고"에 로봇이 움직이지 않게 함 | 문장 18개 단위 시험. "만"은 "펜 하나만 주세요"를 놓쳐서 추가. 실제 목소리로 측정 안 함. 칠판지우개는 말로 가져오지 않기로 결정 |
| `seconds` (sentences.yaml) | 명령 5, 대답 3 | 가장 긴 문장을 천천히 읽을 수 있는 길이 | **임시값** |
| `llm_model` | gpt-4o | 프로젝트 API 키로 쓸 수 있는 유일한 대화 모델 | 지어낸 문장 34개 중 31개 일치. 틀린 3개는 모두 "모름"이고 잘못된 명령은 없었음 |
| `llm_timeout_seconds` | 4 | 측정한 최대 응답 시간 1.7초의 두 배 남짓. 넘으면 "다시 말해주세요"로 넘어감 | 측정, 중앙값 0.9초 |
| `yes_words`, `no_words` | ai.yaml 참고 | 잘못 들은 말로 풀이가 시작되지 않게 단어가 정확히 같을 때만 인정. "괜찮아요"는 긍정으로도 쓰여 뺌 | **임시값**, 실제 목소리로 측정 안 함 |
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
| `imgsz` (train.yaml) | 960 | 펜이 가늘어 기본값 640보다 크게 봄 | 경험값, 다른 크기와 비교 안 함 |
| `val_ratio`, `scene_starts` | 0.2, 장면별 | 연달아 찍은 비슷한 사진이 학습과 시험에 섞이면 점수가 부풀려짐. 장면마다 나눠야 모든 배경을 시험함 | 흰 바탕의 펜 사진이 없던 첫 시험에서는 약점이 점수에 거의 드러나지 않았음 |
| `confidence`, `match_iou` | 0.5 | 놓침과 잘못 찾음을 세는 기준 | **임시값**, 로봇에 쓸 값은 따로 정해야 함 |
| `hsv_*`, 흐림·노이즈·그림자 | train.yaml, train.py 참고 | 실습실 조명을 바꿀 수 없어 밝기 변화를 만들어 넣음. 색으로 물건을 구분하므로 색조(`hsv_h`)는 조금만 바꿈 | 경험값 |
| `degrees` | 45 | 물건이 여러 방향으로 놓임 | 경험값 |
| `fliplr` | 0 | 책 표지 글자가 뒤집힌 모습은 실제로 없음 | 판단 |
| `epochs`, `batch` | 100, 4 | `batch`는 가장 큰 YOLO26m도 GPU 메모리 8 GB에 들어가는 값 | YOLO26m 학습 중 약 7 GB 사용 |
| `weights` (live.yaml) | YOLO26s, 사진 675장으로 학습 | 컵에 꽂힌 펜과 책상 사진을 더해 재학습. 놓친 물건 5 → 2개, 잘못 찾은 수 4 → 3개. 조명 반사를 칠판지우개로 본 실수가 1개 생김 | 측정, 시험 사진 136장 ([비교표](README_MODELS.md)) |
| `history_frames`, `min_seen` (live.yaml) | 5, 3 | 두 장까지 놓쳐도 유지하고 두 장만 나타난 오인식은 지움. 초당 30장이면 0.1초 늦게 표시됨 | 단위 시험. **임시값**, 실제 화면에서 조정 필요 |
| `min_long_ratio` (live.yaml) | 1.8 | 이 이상이면 방향 오차가 최대 5.7도, 미만이면 최대 27.6도 | 측정, 시험 사진의 펜 66개와 지우개 59개를 정답 윤곽과 비교. 1.5~2배인 것은 4개뿐이라 **임시값** |
| `point_pixels` (ai.yaml) | 50 | 한 픽셀의 거리값은 비거나 튈 수 있어 가운데 근처 여러 개의 중간값을 씀 | 가상 영상(잡음 3 mm)에서 펜 가운데 오차 5 mm 이내. **임시값**, 실제 카메라에서 확인 필요 |
| `camera_timeout_seconds` | 3 | 영상 5장을 보는 데 약 0.3~0.7초 걸림. 카메라가 끊기면 오래 기다리지 않음 | 측정, 저장 사진을 초당 15장으로 재생. **임시값** |
| `max_page_tilt` (cloud.yaml) | 3도 | 손으로 맞출 수 있는 범위. 글씨가 읽히는 한계는 재지 않음 | **임시값** |
| `shot_interval_seconds` (cloud.yaml) | 0.1초 | 페이지를 훑는 동안 같은 문제를 여러 장 찍기 위함 | 사용자가 정한 값. 저장 시험에서 평균 0.107초 |
| `robot_timeout_seconds` (cloud.yaml) | 0.3초 | 로봇이 답하지 않아도 촬영이 오래 멈추지 않게 함. 실제 로봇은 3~4 ms에 답함 | 측정 |
| `open_book` (cloud.yaml) | 0.44 x 0.30 m | 22 x 30 cm 두 쪽을 펼친 크기 | 책 크기로 계산 |
| `page_up` (cloud.yaml) | 화면 아래 | 손목을 180도 돌려 찍기로 했으므로 책이 거꾸로 보임. 손목 방향이 바뀌면 함께 바꿔야 함 | **임시값**, 책 전체를 찍는 자세가 정해지면 확인 |
| `max_book_turn` (cloud.yaml) | 60도 | 90도에 가까우면 위아래를 구별할 수 없음 | **임시값** |
| `scan_inset` (cloud.yaml) | 0.06 m | 21 cm 거리에서 세로로 약 16.7 cm가 보여 페이지 끝 밖으로 약 2 cm 여유가 생김 | 렌즈 값으로 계산 |
| `sizes` (cloud.yaml) | 0.30 x 0.22 m | 수학책의 실제 크기. 두께는 1 cm | 사용자가 알려 준 값 |
| `plane_tolerance` | 0.01 m | 책 두께만큼은 같은 책으로 봄 | 책 두께 |
| `size_tolerance` | 0.02 m | 벌어진 책장과 윤곽 오차를 허용하면서 절반쯤 가려진 책은 구분 | **임시값**, 실제 책으로 조정 필요 |
| `edge_pixels` | 6 | 가장자리에서 섞이는 배경의 거리를 뺌. 40 cm 거리에서 약 2.6 mm | 경험값 |
| `min_points`, `min_depth_ratio`, `min_plane_ratio` | 500, 0.5, 0.6 | 거리값이 부족하거나 평평하지 않으면 추측하지 않음 | 배경이 30% 섞인 가상 책으로 시험. **임시값** |
| `min_view_slope` | 0.26 (약 15도) | 면을 스치듯 보면 테두리 위치가 크게 틀어짐 | 가상 책이 60도 기울어도 오차 5 mm 이내, 80도는 거부 |
| `strip_width` | 0.04 m | 책 두께 1 cm에 벌어진 책장을 더한 폭보다 넓고 표지 폭 22 cm보다 훨씬 좁음 | 실제 책 윗면의 폭 2.4 cm |
| `plane_trials`, `plane_samples` | 200, 2000 | 점의 60%만 책이어도 세 점이 모두 책일 확률이 매번 약 22%라 200번이면 충분 | 계산. 측정 한 번에 약 47 ms |
