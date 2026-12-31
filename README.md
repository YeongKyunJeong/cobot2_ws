# Cobot2 · 학습 비서 로봇

학생이 "선생님, 펜 주세요"처럼 말하면 두산 M0609 로봇팔이 물건을 가져다주고, 푼 문제를 촬영해 채점하고, 풀이를 보드에 써 주는 팀 프로젝트입니다. 이 문서만 보고 새 PC에 환경을 만들고 실행할 수 있게 순서대로 적었습니다. 2027년 1월 4일까지 통합하고 1월 5일에 시연합니다.

> ⚠️ **실제 로봇 모드에서는 요청하면 확인 없이 바로 로봇이 움직입니다.** 비상정지 버튼을 바로 누를 수 있는 사람이 곁에 있을 때만 실행하세요.

**바로가기** · [준비물](#1-준비물) · [설치](#2-설치-처음-한-번) · [실행](#3-실행) · [사용법](#4-사용법) · [멈췄을 때](#5-로봇이-멈췄을-때) · [pull한 뒤](#6-git-pull한-뒤) · [문제 해결](#7-문제-해결) · [구조와 문서](#8-프로젝트-구조)

## 1. 준비물

무엇까지 볼지에 따라 필요한 것이 다릅니다.

| 실행 방법 | 볼 수 있는 것 | 필요한 설치 단계 | 장비 |
| --- | --- | --- | --- |
| **A. 화면만** | 준비, 채점, 힌트, 풀이, 정리의 전체 화면 흐름(모두 흉내) | 2-1 ~ 2-4 | 없음 |
| **B. 모의 로봇** | 실제 작업 관리자와 명령 해석, 가짜 로봇의 물건 옮기기 | 2-1 ~ 2-4 | 없음 |
| **C. 실제 로봇** | 음성, 물건 옮기기, 촬영과 채점, 판서 | 2-1 ~ 2-7 | 아래 전부 |

**PC** · Ubuntu 24.04, ROS 2 Jazzy Desktop, Docker. C에는 NVIDIA GPU와 약 20 GB의 디스크 여유가 더 필요합니다. RTX 4060 Laptop(8 GB)에서 사용하고 있습니다.

**장비(C)** · 두산 M0609, OnRobot RG2, 손목의 RealSense D435i(USB 3), 마이크와 스피커, 비상정지 버튼

| 장비 | 주소 | 바꾸는 곳 |
| --- | --- | --- |
| M0609 제어기 | `192.168.1.100`, 포트 `12345` | [scripts/hmi.bash](scripts/hmi.bash) |
| RG2 | `192.168.1.1`, 포트 `502` | [robot_server.yaml](src/assistant_robot/config/robot_server.yaml), [pen_real.py](src/assistant_robot/assistant_robot/pen_real.py), [manual.yaml](src/assistant_hmi/config/manual.yaml) |
| 이 PC의 유선랜 | `192.168.1.x` / `255.255.255.0`. 위 두 주소와 겹치지 않게 | Ubuntu 네트워크 설정 |

**물건의 자리와 로봇 자세는 팀 책상에서 잰 값입니다**([config](src/assistant_robot/config/)). 다른 책상이나 다른 로봇에서는 그대로 실행하지 말고 자세와 위치를 먼저 다시 재야 합니다.

## 2. 설치 (처음 한 번)

명령은 모두 저장소 루트(`cobot2_ws`)에서 실행합니다. 다른 ROS 작업공간을 불러오지 않은 새 터미널을 쓰세요.

### 2-1. 기본 프로그램

아래 세 가지는 공식 안내대로 설치합니다.

- [ROS 2 Jazzy Desktop](https://docs.ros.org/en/jazzy/Installation/Ubuntu-Install-Debs.html)
- [Docker Engine과 Compose 플러그인](https://docs.docker.com/engine/install/ubuntu/)
- C만: NVIDIA 드라이버와 [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html)

```bash
sudo apt install git python3-venv python3-pip python3-opencv python3-pyqt5 gnome-terminal
sudo usermod -aG docker $USER      # sudo 없이 docker를 쓴다. 로그아웃했다가 다시 로그인해야 적용된다
```

다시 로그인한 뒤 확인합니다.

```bash
docker run --rm hello-world
docker run --rm --gpus all ubuntu nvidia-smi      # C만. GPU 이름이 나오면 된다
```

### 2-2. 저장소 받기와 빌드

```bash
mkdir -p ~/Project/Cobot2 && cd ~/Project/Cobot2
git clone --recurse-submodules https://github.com/YeongKyunJeong/cobot2_ws.git
cd cobot2_ws
bash setup.sh --install-deps       # 시스템 패키지 설치, 서브모듈 확인, 빌드, 점검까지 한다. sudo 비밀번호를 묻는다
source install/setup.bash
```

`검증 완료`가 나오면 성공입니다.

### 2-3. 비밀번호와 API 키 (`.env`)

```bash
test -e .env || install -m 600 .env.example .env
nano .env
```

| 이름 | 필요한 때 | 값 |
| --- | --- | --- |
| `NEO4J_PASSWORD` | **항상** | 학습 기록 DB의 비밀번호. 8자 이상으로 직접 정합니다 |
| `OPENAI_API_KEY` | 문장으로 된 문제와 처음 보는 유형을 채점하고 풀 때, 정해 둔 말과 다르게 말한 음성 명령을 알아들을 때 | 본인의 OpenAI 키. 비워 두면 그런 문제는 `다시 확인`이 되고 풀이도 나오지 않습니다 |

- 등호 앞뒤에 공백을 넣지 않습니다. `NEO4J_PASSWORD`는 DB를 처음 켤 때 정해지며, 나중에 `.env`만 바꾸면 접속되지 않습니다.
- `.env`는 Git에 올라가지 않습니다. 실제 키를 `.env.example`에 적거나 `git add -f`로 올리지 마세요.

### 2-4. 웹과 로봇 프로그램의 Python 환경 (`.venv`)

```bash
/usr/bin/python3 -m venv --system-site-packages .venv
.venv/bin/pip install -r src/assistant_hmi/requirements.txt onnxruntime==1.32.0
```

`onnxruntime`은 로봇이 카메라로 물건을 찾을 때 씁니다. **A와 B는 여기까지 하면 됩니다.** [실행](#3-실행)으로 넘어가세요.

### 2-5. `~/cobot2_ws` 연결 (C)

로봇 스크립트가 `~/cobot2_ws`라는 경로를 씁니다. 같은 이름의 폴더가 이미 있으면 내용을 확인하고 먼저 옮기세요.

```bash
ls -ld ~/cobot2_ws                 # "그런 파일이나 디렉터리가 없습니다"가 나와야 한다
ln -s "$PWD" ~/cobot2_ws
```

### 2-6. 채점 환경 (`.venv-vlm`, C)

라이브러리 약 7 GB, 글씨를 읽는 모델 약 1.8 GB를 내려받습니다.

```bash
python3 -m venv --without-pip .venv-vlm && touch .venv-vlm/COLCON_IGNORE
python3 -m pip --python .venv-vlm/bin/python install -r src/assistant_ai/requirements-ocr.txt
.venv-vlm/bin/python -c "from huggingface_hub import snapshot_download; print(snapshot_download('PaddlePaddle/PaddleOCR-VL-1.6'))"
```

채점을 쓰지 않으면 건너뛰고, 실행할 때 `grade:=false`를 붙입니다.

### 2-7. 음성 (Docker, C)

이미지 약 6 GB, 모델 약 2 GB입니다. 마이크와 스피커는 PC의 기본 장치를 씁니다.

```bash
./scripts/cobot2-voice.sh build    # 이미지 만들기
./scripts/cobot2-voice.sh models   # 모델 내려받기
./scripts/cobot2-voice.sh test     # 로봇과 연결하지 않는 시험. "선생님" → "펜 주세요"라고 말해 본다. 끝낼 때 Ctrl+C
```

## 3. 실행

### A. 화면만 보기

```bash
docker compose --env-file .env -f src/assistant_hmi/docker-compose.yml up -d
./src/assistant_hmi/run_server.sh --mock
```

브라우저에서 <http://localhost:8000>을 엽니다. 관리자 앱은 다른 터미널에서 `./src/assistant_hmi/run_operator.sh`로 켭니다.

### B. 모의 로봇으로 실행

터미널 두 개에서 하나씩 실행합니다. 실제 로봇과 통신하지 않습니다.

```bash
# 터미널 1. 학생 웹과 기록 DB
source install/setup.bash
ros2 launch assistant_manager student_web.launch.py mode:=sim
```

```bash
# 터미널 2. 작업 관리자, 명령 해석, 모의 로봇, 관리자 앱
source install/setup.bash
ros2 launch assistant_manager robot_system.launch.py mode:=sim
```

웹에서 "펜과 지우개 주세요", "정리해 주세요"를 글자로 보내 봅니다. 음성과 채점은 이 모드에서 켜지지 않습니다.

### C. 실제 로봇으로 실행

**켜기 전에 확인하세요.**

- [ ] 비상정지 버튼을 바로 누를 수 있고, 로봇이 지나는 곳에 사람과 새로 놓인 물건이 없다
- [ ] 로봇 제어기가 켜져 있고 비상정지가 풀려 있으며, 서보가 켜져 있고 TCP가 `GripperDA_v1`이다
- [ ] 로봇이 HOME 자세이고 그리퍼가 비어 있다
- [ ] `ping -c 2 192.168.1.100`과 `ping -c 2 192.168.1.1`이 응답한다
- [ ] 카메라가 USB 3 포트에 꽂혀 있고, 책·펜·지우개·마카·보드 지우개가 정해진 자리에 있다

```bash
# 터미널 1. 학생 웹과 기록 DB
source install/setup.bash
ros2 launch assistant_manager student_web.launch.py
```

```bash
# 터미널 2. 로봇, 카메라, 작업 관리자, AI, 음성, 채점, 관리자 앱
source install/setup.bash
ros2 launch assistant_manager robot_system.launch.py
```

- "로봇 서버"라는 새 창이 하나 열립니다. **닫지 마세요.** 관리자 앱도 함께 열립니다.
- 통신 설정(도메인 50, Cyclone DDS)은 launch가 직접 맞추므로 따로 정하지 않습니다.
- 관리자 앱에 로봇, 카메라, AI가 연결됨으로 보이고, 웹의 음성 표시가 '가능'이면 준비된 것입니다.

| 터미널 2에 붙이는 인자 | 쓰는 때 |
| --- | --- |
| `grade:=false` | 채점 환경(2-6)이 없을 때 |
| `voice:=false grade:=false` | 마이크 없이 웹 글자로만 요청할 때. 채점, 힌트, 풀이도 되지 않습니다 |
| `web_pc:=사용자@주소` | 웹을 켠 다른 PC의 마이크와 스피커를 쓸 때. [SSH 키를 먼저 등록](src/assistant_ai/README.md#웹-pc의-마이크와-스피커-쓰기)합니다 |
| `operator:=false` | 웹을 다른 PC에서 켤 때. 그 PC의 터미널 1에 `operator:=true`를 붙입니다 |

움직이기 전마다 Enter로 확인하려면 [robot_server.yaml](src/assistant_robot/config/robot_server.yaml)의 `real.ask`를 `true`로 바꿉니다. **페이지 촬영은 이 설정과 상관없이 바로 움직입니다.**

### 끄기

터미널 2에서 `Ctrl+C`를 **한 번** 누르고 끝날 때까지 기다린 뒤, 터미널 1을 끕니다. 로봇이 멈춘 것을 확인한 뒤 드라이버가 꺼집니다. **위험할 때는 Ctrl+C가 아니라 비상정지 버튼을 누르세요.**

DB는 따로 켜져 있습니다. `docker compose --env-file .env -f src/assistant_hmi/docker-compose.yml stop`으로 끄며 기록은 남습니다. `down -v`는 학습 기록을 모두 지웁니다.

## 4. 사용법

1. <http://localhost:8000>에서 학생 계정을 만들고 로그인합니다.
2. "선생님"이라고 부른 뒤 말하거나, 웹에 글자로 입력합니다.

| 학생의 말 | 하는 일 |
| --- | --- |
| "수학책 주세요", "펜과 지우개 주세요" | 말한 물건을 책상으로 가져옵니다 |
| "펜 다시 주세요" | 이미 가져온 물건도 다시 가지러 갑니다 |
| "공부 준비해 주세요" | 수학책, 펜, 지우개를 차례로 가져옵니다 |
| "왼쪽 다 풀었어요" | 왼쪽 페이지를 촬영해 채점합니다. 물러나 달라는 안내가 끝나면 로봇이 움직입니다 |
| "3번 힌트 주세요" | 채점한 문제의 힌트를 말해 줍니다 |
| "3번 풀어 주세요" | 번호와 식을 확인받고 보드에 풀이를 쓰며 설명합니다 |
| "펜 정리해 주세요" | 말한 물건만 제자리에 놓습니다 |
| "다 정리해 주세요" | 책상에 나와 있는 펜과 지우개를 제자리에 놓고 공부를 끝냅니다 |
| "정리해 주세요" | "어떤 것을 정리해 드릴까요?"라고 묻습니다. "펜이요", "둘 다요"처럼 답합니다 |

- 힌트와 풀이는 **먼저 채점한 문제**만 됩니다. 터미널 2를 다시 켜면 채점부터 다시 합니다.
- 수학책은 로봇이 정리하지 못합니다. 직접 치워 주세요.

## 5. 로봇이 멈췄을 때

작업이 '보류'가 되면 확인하기 전까지 다음 요청을 받지 않습니다.

1. 위험하면 먼저 비상정지를 누르고, 부딪힌 물건과 사람이 없는지 확인합니다.
2. 비상정지를 풀고, 관리자 앱의 `안전모드 해제`로 보호 정지를 풉니다.
3. 그리퍼 밑을 비웁니다. **복구하면 들고 있던 물건이 그 자리에서 떨어지고 바로 팔이 움직입니다.** 새로 놓인 물건은 피하지 못합니다.
4. 관리자 앱의 `안전 확인 후 복구 실행`을 누릅니다. 그리퍼를 열고 HOME으로 돌아갑니다.
5. 하던 작업은 실패로 끝나므로 다시 요청합니다. 채점 결과는 남아 있습니다.

보드, 카메라, 책상이 밀렸으면 원래 자리로 돌려놓은 뒤에 다시 실행하세요. 자세한 내용은 [로봇 README](src/assistant_robot/README.md)에 있습니다.

## 6. Git pull한 뒤

```bash
git status --short                 # 수정 중인 파일이 있으면 먼저 커밋하거나 따로 보관한다
git pull --ff-only
```

| 바뀐 것 | 할 일 |
| --- | --- |
| 문서 | 없음 |
| Python 코드, launch, YAML의 내용 | 켜 둔 launch를 껐다가 다시 켜기 |
| **`src/assistant_interfaces`** (메시지, 서비스, 액션) | **함께 쓰는 모든 PC에서 같은 커밋으로** 다시 빌드하고 음성 이미지도 다시 만들기 |
| `src/assistant_ai`의 음성 코드, `ai.yaml`, 안내 음성 | 음성 이미지 다시 만들기 |
| C++ 코드, 새 패키지, `setup.py`, `package.xml` | 다시 빌드 |
| 서브모듈이나 시스템 패키지, 또는 잘 모르겠을 때 | `bash setup.sh --install-deps` |
| `requirements*.txt` | 해당 설치 단계(2-4, 2-6)의 `pip install`을 다시 실행. `requirements-voice.txt`는 음성 이미지 다시 만들기 |

```bash
# 다시 빌드
source /opt/ros/jazzy/setup.bash
colcon build --symlink-install
source install/setup.bash

# 음성 이미지 다시 만들기
./scripts/cobot2-voice.sh build
```

일부만 새로 빌드하면 오류 없이 값이 깨지거나 메시지가 도착하지 않을 수 있습니다.

## 7. 문제 해결

| 증상 | 확인할 것 |
| --- | --- |
| `Package 'assistant_manager' not found` | 그 터미널에서 `source install/setup.bash`를 실행했는지 |
| launch가 "이미 켜져 있다"며 시작하지 않음 | 다른 터미널이나 `scripts/hmi.bash`로 켠 프로그램을 끄고 다시 실행 |
| `.env, .venv/bin/python이(가) 없습니다` | 2-3, 2-4 |
| `~/cobot2_ws를 씁니다` | 2-5 |
| `채점에 필요한 ... 이(가) 없습니다` | 2-6, 또는 `grade:=false` |
| `오디오 소켓을 찾지 못했습니다` | PC 화면에 로그인한 사용자로 실행했는지 |
| `docker` 권한 오류 | 2-1의 `usermod` 뒤에 다시 로그인했는지 |
| 웹이 DB에 접속하지 못함 | `docker ps`에 `assistant-neo4j`가 있는지, `.env`의 비밀번호가 DB를 처음 만들 때와 같은지 |
| 명령을 내려도 로봇이 가만히 있음 | "로봇 서버" 창의 글을 봅니다. `real.ask`가 `true`면 그 창에서 Enter를 눌러야 합니다 |
| 다음 요청이 `ROBOT_NOT_READY`로 끝남 | 로봇이 HOME이 아닙니다. 관리자 앱의 수동 모드에서 `홈`으로 보냅니다 |
| 말을 새 규칙대로 알아듣지 못함 | 음성 이미지를 다시 만들었는지(6절) |
| 직접 연 터미널에서 `ros2` 명령에 아무것도 안 보임 | 아래 설정을 적용했는지 |

```bash
# 실제 로봇 모드의 상태를 직접 볼 때 (모의 로봇은 도메인 52, LOCALHOST)
source install/setup.bash
unset CYCLONEDDS_URI ROS_LOCALHOST_ONLY
export RMW_IMPLEMENTATION=rmw_cyclonedds_cpp ROS_DOMAIN_ID=50 ROS_AUTOMATIC_DISCOVERY_RANGE=SUBNET
ros2 topic echo /assistant/robot/state     # can_execute가 true면 로봇이 준비된 것이다
```

설치 상태만 점검하려면 `bash setup.sh --check`를 실행합니다. 설치나 빌드를 하지 않고 로봇과 통신하지 않습니다.

## 8. 프로젝트 구조

```text
cobot2_ws/
├── setup.sh                     # 시스템 패키지 설치, 빌드, 점검
├── .env.example                 # .env의 빈 양식
├── src/
│   ├── assistant_interfaces/    # 팀 공용 메시지, 서비스, 액션
│   ├── assistant_manager/       # 작업 관리자. 요청을 받아 순서를 정한다. 전체 실행 launch도 여기 있다
│   ├── assistant_ai/            # 음성, 명령 해석, 채점, 힌트, 풀이, 물건 인식 모델
│   ├── assistant_robot/         # 로봇 서버와 로봇 자세·위치 설정
│   ├── assistant_grasp/         # 물건 위치 재기와 길 찾기
│   ├── assistant_hmi/           # 학생 웹, 관리자 앱, 학습 기록 DB
│   ├── doosan-robot2/           # 두산 드라이버 (서브모듈)
│   ├── onrobot-ros2/            # RG2 드라이버 (서브모듈)
│   └── m0609_rg2_bringup        # external/의 통합 Bringup을 가리키는 링크
├── scripts/                     # 로봇 동작 프로그램과 실행 스크립트
├── docker/voice/                # 음성 이미지
├── docs/                        # 통신 규칙과 기획 문서
├── references/                  # 강의 예제. 팀 빌드에서 제외한다
└── external/                    # 통합 Bringup 원본 (서브모듈)
```

`build/`, `install/`, `log/`, `datasets/`, `.venv*`, `.env`는 각 PC에서 만들어지며 Git에 올리지 않습니다. 새 패키지는 `src/` 바로 아래에 만듭니다.

### 담당별 문서

| 내용 | 문서 |
| --- | --- |
| 전체 실행 인자, 작업 순서, 결과 코드 | [작업 관리자](src/assistant_manager/README.md) |
| 로봇 서버, 취소와 복구, 판서 | [로봇](src/assistant_robot/README.md) |
| 음성, 채점, 힌트, 풀이, 모델 학습 | [AI](src/assistant_ai/README.md) |
| 학생 웹, 관리자 앱, DB, 데모 기록 | [HMI](src/assistant_hmi/README.md) |
| 물건 위치 재기와 길 찾기 | [파지](src/assistant_grasp/README.md) |
| 강의 예제 | [참고 자료](references/README.md) |

### 기획과 통신 문서

| --- | --- |
| 학습 준비·채점과 힌트·요청 시 풀이 판서와 음성 해설·교구 정리 시나리오와 역할 분담 | [프로젝트 개요서 v1.7](docs/planning/학습비서_로봇_프로젝트_개요서.md) · [PDF · 12월 24일 이전 기획](docs/planning/학습비서_로봇_프로젝트_개요서.pdf) |
| 학생 웹·관리자 PC, 음성 문항 지정과 학습 이력 | [HMI 5차 기획안](docs/planning/학습비서_화면_설계.md) · [학생 웹 시안](docs/planning/screens/student-web.svg) · [관리자 PC 시안](docs/planning/screens/operator-pc.svg) |
| 담당별 일일 계획, 판서 지우기 개발 및 통합 시험 기준 | [개발·통합 일정](docs/planning/학습비서_개발_통합_일정.md) · [진행 상황 기록용 Excel](docs/planning/outputs/20261224-plan/학습비서_개발_통합_일정.xlsx) |
| 팀 통신 환경과 담당별 변경 사항 | [Cyclone DDS 설정 · AI Docker · 통합 시험](docs/cyclonedds.md) |
| 로봇 제어·AI·HMI 간 통신 | [ROS 2 통신 구조와 토픽명 v0.10](docs/ros2_communication.md) · [메시지·서비스·액션 필드 초안 v0.10](docs/ros2_interfaces.md) |
| 과목별 준비·지정 물품 가져오기·정리 연동 시험 | [PM 개발 요청 04 v1.1](docs/planning/PM/04_교재_준비_정리_및_로봇_비전_연동_개발_요청서.md) · [04-1 검토 결과](docs/planning/PM/04-1_기획_문서_수정_요청서.md) · [04-2 관리자 복구](docs/planning/PM/04-2_BLOCKED_복구_및_HMI_연동_제안.md) |
| FETCH 품목 전달 방식 변경 | [PM 수정 개발 요청 04-3 · class_ids 배열 전환](docs/planning/PM/04-3_FETCH_품목_배열_전환_수정_개발_요청서.md) |
| 학생 웹·관리자 PC·DB 연동과 복구 화면 | [HMI·DB 개발 요청 04-4](docs/planning/PM/04-4_HMI_DB_연동_개발_요청서.md) |
| HMI 없이 음성으로 물품 가져오기·필기구 반납 | [PM 개발 요청 05 · 음성 명령과 로봇팔 액션 연동](docs/planning/PM/05_음성_명령_로봇팔_액션_연동_개발_요청서.md) |
| 두 제어 모드의 실기 연결과 잘못된 성공 판정 수정 | [PM 추가 개발 요청 05-1 · 실기 액션 연결과 완료 판정](docs/planning/PM/05-1_로봇_실기_액션_연결_및_완료_판정_수정_개발_요청서.md) |
| 코드와 문서 위치, 개발 원칙 | [프로젝트 구조](#8-프로젝트-구조) · [개발 에이전트 지침](docs/planning/agent.md) |

## 9. 그 밖의 작업

- **두산 가상 로봇** — 기존 `dsr01_emulator` 컨테이너를 지우고 새로 켭니다. 쓰고 있지 않은지 먼저 확인하세요.

  ```bash
  source install/setup.bash
  docker pull doosanrobot/dsr_emulator:3.0.1
  ros2 launch m0609_rg2_bringup bringup.launch.py mode:=virtual camera:=false
  ```

- **AI 없이 판서 문자열 보내기** — [publish_board_lines.py](scripts/publish_board_lines.py)가 [board_lines.yaml](scripts/board_lines.yaml)의 수식을 `/assistant/test/board_lines`에 한 번 보냅니다. `--dry-run`이면 화면에만 출력합니다. **판서 노드가 연결돼 있으면 로봇이 움직일 수 있으니** 시험용 도메인에서만 보내세요.
- **예전 방식으로 빌드한 PC를 처음 바꿀 때** — `--symlink-install` 없이 빌드했거나 `install/`에 강의 예제가 남아 있으면, 켜 둔 노드를 끄고 이전 결과를 옮긴 뒤 다시 빌드합니다.

  ```bash
  backup=$(mktemp -d ../cobot2_ws-before-symlink.XXXXXX) &&
    mv build install log "$backup/" &&
    bash setup.sh && source install/setup.bash
  ```
