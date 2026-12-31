# Cobot2 · M0609 + RG2

Ubuntu 24.04와 ROS 2 Jazzy에서 두산 M0609, OnRobot RG2, RealSense D435i를 사용하는 팀 워크스페이스입니다.
워크스페이스 루트가 Git 저장소입니다. **팀 패키지는 `src/` 바로 아래에 추가하고, 빌드에는 `--symlink-install`을 사용합니다.**

## 학습 비서 프로젝트 문서

| 확인할 내용 | 바로가기 |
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
| 코드와 문서 위치, 개발 원칙 | [프로젝트 구조](#프로젝트-구조) · [개발 에이전트 지침](docs/planning/agent.md) |

**2027년 1월 4일까지 개발과 통합을 마치고 1월 5일에 시연합니다.** 일정은 개요서의 초기 2주 계획보다 위의 개발·통합 일정을 우선합니다.
AI 담당 [assistant_ai](src/assistant_ai/README.md)는 `/assistant/ai/interpret`와 `/assistant/ai/solve`를 모의 응답으로 제공합니다. 음성 노드는 “선생님” 호출과 명령을 작업 관리자에 전달하고 `/assistant/ai/speak`로 문장을 읽습니다. 해석, 풀이, 카메라, 음성, 물건 찾기, 채점의 상태는 `/assistant/ai/state/<기능>`으로 [따로 알립니다](src/assistant_ai/README.md#ai-상태-알리기).
PM 담당 [assistant_manager](src/assistant_manager/README.md)는 작업 접수·답변·취소 서비스와 `/assistant/task/state`를 제공합니다. 장비 없이 실행하는 방법은 패키지 README에 있습니다.
**팀 통합은 Cyclone DDS(`rmw_cyclonedds_cpp`), 도메인 50, `SUBNET`으로 통일합니다.** [HMI 백엔드](src/assistant_hmi/README.md)는 기본으로 실기에 연결합니다. 한 PC 시험에서는 `--test`로 도메인 52와 `LOCALHOST`를 선택합니다. 같은 시험에 참여하는 노드는 [통신 설정](docs/cyclonedds.md)을 맞추세요. 기존 브링업만으로는 `/assistant/*`가 제공되지 않습니다.

[현재 학생 알림](docs/ros2_interfaces.md#현재-학생-알림)은 HMI 백엔드가 발행을 먼저 준비하는 후속 기능입니다. 작업 관리자의 학생 전환 연동은 1월 5일 시연에서 제외합니다. 표준 `std_msgs/msg/String`을 사용하므로 공통 패키지의 21개 타입은 그대로 유지합니다.

### 한 번에 켜기

작업공간을 빌드한 뒤 터미널 두 개에서 하나씩 실행합니다. 통신 설정(도메인 등)은 launch가 직접 맞추므로 따로 정하지 않습니다. 준비물과 인자는 [작업 관리자 README](src/assistant_manager/README.md#한-번에-켜기)를 봅니다.

```bash
source install/setup.bash
ros2 launch assistant_manager student_web.launch.py     # 학생 웹과 기록 DB
ros2 launch assistant_manager robot_system.launch.py    # 로봇, 카메라, AI, 음성, 채점, 관리자 앱. 실제 로봇이 움직인다
```

로봇 없이 볼 때는 두 명령에 모두 `mode:=sim`을 붙입니다.

### 음성 노드만 Docker에서 실행

저장소 루트에서 [음성 실행 스크립트](scripts/cobot2-voice.sh)를 사용합니다. Linux와 Docker BuildKit이 필요하며, 마이크 시험과 실기 연결에는 NVIDIA GPU·Container Toolkit 및 PulseAudio 호환 소켓이 필요합니다.

```bash
./scripts/cobot2-voice.sh build   # 이미지 생성 및 의존성 검사
./scripts/cobot2-voice.sh models  # 각 PC에서 최초 한 번 모델 다운로드
./scripts/cobot2-voice.sh test    # 로봇과 연결하지 않고 마이크와 스피커 시험. 뒤에 사용자@웹PC주소를 붙이면 그 PC의 것을 쓴다
```

**`run`은 실제 로봇으로 명령을 보낼 수 있습니다.** 먼저 [음성 Docker 실행 순서](src/assistant_ai/README.md#도커에서-실행)에 따라 호스트의 작업 관리자와 명령 해석 노드를 각각 한 번씩 실행합니다. 이미지와 모델은 Git에 포함하지 않습니다.

### 강의 예제를 사용하던 팀원 안내

기존 `src/cobot2/` 강의 코드는 [참고 자료와 예제별 빌드 방법](references/README.md)으로 옮겼습니다.
팀 빌드는 강의 예제를 제외합니다. 예제를 사용한 터미널과 개발 터미널은 분리하세요.

이전 버전에서 예제를 빌드했던 PC는 소스를 옮겨도 `install/`에 이전 패키지가 남을 수 있습니다.
새 터미널에서 아래의 [기존 빌드 백업 절차](#기존-일반-빌드에서-처음-전환할-때)로 한 번 재빌드하면 정리할 수 있습니다.

## 판서 미리보기와 ROS 2 연동

실물 판서는 [펜 제어 서비스](src/assistant_robot/PEN_REAL.md) `/assistant/pen`으로 제어합니다. 아래 표는 단독 시험과 향후 통합을 위한 설계입니다. `board_preview` 수신 노드와 `ExecuteMotion` 액션은 아직 제안 단계입니다. `PREVIEW_ONLY`는 SVG 경로만 생성한 결과입니다.

| 구분 | 통신 경로 | 역할 |
| --- | --- | --- |
| 단독 시험 | `/assistant/test/board_lines` → `board_preview` | 기존 문자열 발행기와 제안 수신 노드를 연결합니다. |
| 통합 요청 | `/assistant/robot/execute` · `ExecuteMotion(WRITE)` | 작업 관리자가 제어부에 판서할 줄을 전달합니다. |
| 관리자 PC 표시 | `/assistant/robot/board_preview` · `BoardPreview` | SVG와 생성 오류를 표시합니다. 작업 결과는 `/assistant/task/state`에서 별도로 확인합니다. |

[통신 설계](docs/ros2_communication.md)와 [메시지·결과 코드](docs/ros2_interfaces.md)에 미리보기와 실제 판서를 구분하는 조건을 정리했습니다.

### AI 없이 판서 입력 테스트

[판서 테스트 실행파일](scripts/publish_board_lines.py)은 [설정 파일](scripts/board_lines.yaml)의 수식을 줄바꿈으로 연결해 `/assistant/test/board_lines`에 `std_msgs/msg/String` 한 건으로 발행합니다. 기본값은 `3x-2=2x+7`, `3x-2x=7+2`, `x=9` 순서입니다. ROS 2 Jazzy 환경에서 별도 빌드나 API 키 없이 실행할 수 있습니다.

```bash
cd ~/Project/Cobot2/cobot2_ws
source /opt/ros/jazzy/setup.bash
export RMW_IMPLEMENTATION=rmw_cyclonedds_cpp
export ROS_DOMAIN_ID=77 ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST
./scripts/publish_board_lines.py --dry-run
./scripts/publish_board_lines.py
```

첫 실행은 콘솔에 수식만 출력합니다. SVG를 만드는 기능은 수신부에 있습니다. 두 번째는 구독자가 연결되면 한 번 발행하고 종료합니다. 대기를 취소하려면 Ctrl+C를 누르세요. **실제 판서 노드가 연결돼 있으면 수신 시 동작할 수 있습니다.** 통신만 확인할 때는 장비와 분리한 ROS 도메인에서 두 터미널을 열고, 발행 전에 다른 터미널에서 `ros2 topic echo --once /assistant/test/board_lines std_msgs/msg/String`을 실행하세요. 이때 echo도 구독자로 인식됩니다.

제안한 미리보기 노드에서는 `msg.data.splitlines()`로 세 줄을 읽습니다. 수신 토픽이 다르면 `./scripts/publish_board_lines.py --topic /my_writer/input`처럼 실제 이름을 지정하세요. 이 임시 토픽은 [통신 설계](docs/ros2_communication.md)의 액션과 별개이며, 발행 성공만으로 실제 판서 완료를 알 수 없습니다.

## 학습 비서 API 키 설정

OpenAI API로 음성을 전사하거나 요청을 해석하고 풀이를 생성할 때는 **실행할 PC의 저장소 루트에 `cobot2_ws/.env` 파일 하나**를 만듭니다. 위치는 `setup.sh`와 같은 폴더입니다. 로봇 제어와 카메라 브링업만 실행하는 경우에는 키가 필요 없습니다.

### 처음 한 번

아래 명령은 [빈 키 템플릿](.env.example)을 복사합니다. 이미 있는 `.env`는 덮어쓰지 않습니다.

```bash
cd ~/Project/Cobot2/cobot2_ws
test -e .env || install -m 600 .env.example .env
nano .env
```

편집기에서 `OPENAI_API_KEY=` 뒤에 본인의 키를 입력하고 저장하세요. 등호 앞뒤에 공백을 넣지 마세요. 실제 키는 로컬 `.env`에만 적고, Git에 공유할 `.env.example`은 빈 값으로 유지합니다.

### AI·음성 노드를 실행할 때

현재 `setup.sh`는 `.env`를 자동으로 읽지 않습니다. 빌드를 마친 뒤 **API를 사용하는 노드를 실행할 각 Bash 터미널**에서 다음 명령을 실행하세요. 직접 작성한 `.env`만 불러오세요.

```bash
cd ~/Project/Cobot2/cobot2_ws
source install/setup.bash
source ./.env && export OPENAI_API_KEY
python3 -c 'import os; print("API 키 설정됨" if os.getenv("OPENAI_API_KEY") else "API 키가 비어 있습니다")'
```

확인 명령은 키 값을 출력하거나 API를 호출하지 않습니다. 같은 터미널에서 시작한 ROS 2 노드는 환경변수 `OPENAI_API_KEY`를 상속합니다. 키를 변경하면 다시 불러오고 해당 노드를 재시작하세요.

### 강의 예제와 Git 관리

기존 강의 예제는 각 패키지의 `resource/.env`도 읽습니다. 위에서 환경변수를 설정했다면 아래 경로에 키를 추가로 복사할 필요가 없습니다.

| 구분 | 저장소 루트 기준 경로 |
| --- | --- |
| 학습 비서 공통 설정 | `.env` |
| 개별 음성 실습 | `references/ros2_ws/src/voice_processing/resource/.env` |
| 음성 통합 실습 | `references/voice_ws/src/pick_and_place_voice/resource/.env` |

Git은 하위 폴더를 포함해 `.env`와 `.env.*`를 제외하고 `.env.example`은 공유할 수 있게 둡니다. 커밋 전 아래 첫 명령에서는 제외 규칙이 표시되고, 두 번째 명령에서는 아무 파일도 나오지 않아야 합니다.

```bash
git check-ignore -v .env references/ros2_ws/src/voice_processing/resource/.env
git ls-files -- '.env' ':(glob)**/.env'
```

실제 키 파일을 `git add -f`로 강제 추가하지 마세요. 강의 예제의 설치 폴더에도 키 파일이 포함될 수 있으므로 `build/`, `install/`, `log/`를 통째로 공유하지 마세요.

## Git pull 후 작업 순서

이미 설치한 팀원은 워크스페이스 루트에서 시작합니다. 처음이라면 [최초 설치](#최초-설치)를 먼저 진행하세요.

```bash
git status --short
git pull --ff-only
```

수정 중인 파일이 있으면 먼저 커밋하거나 따로 보관하세요. pull이 실패했다면 브랜치 상태부터 확인합니다.
성공했다면 출력된 변경 파일 목록에 따라 아래 작업을 선택하세요.

| 변경 내용 | pull 후 할 일 |
| --- | --- |
| README 등 문서만 변경 | 추가 작업 없음 |
| 이미 연결된 Python 코드나 launch, YAML 파일의 내용만 변경 | 해당 노드나 launch를 종료하고 다시 실행 |
| C++ 코드, 헤더, 메시지·서비스 정의, 새 파일이나 패키지, 실행 진입점, CMake 또는 설치 규칙 변경 | 아래 **일반 빌드** 실행 |
| 외부 드라이버 버전 또는 서브모듈 변경 | 아래 **서브모듈 동기화 및 빌드** 실행 |
| 새 시스템 의존성 추가 | `bash setup.sh --install-deps` 실행 후 `source install/setup.bash` |
| 변경 범위가 불분명함 | `bash setup.sh` 실행 후 `source install/setup.bash` |

### 일반 빌드

```bash
source /opt/ros/jazzy/setup.bash
colcon build --symlink-install
source install/setup.bash
```

`--symlink-install`은 가능한 파일을 원본에 연결합니다. 이미 연결된 파일의 내용만 바뀌면 재빌드를 생략할 수 있습니다.
일부 패키지는 파일을 복사합니다. 예를 들어 이 버전의 `dsr_common2`는 `DR_init.py`를 복사하므로 수정 후 다시 빌드합니다.
빌드 후에는 실행 중이던 노드를 재시작하세요. 새 터미널에서는 워크스페이스 루트에서 `source install/setup.bash`를 실행합니다.

### 서브모듈 동기화 및 빌드

```bash
bash setup.sh
source install/setup.bash
```

스크립트가 고정된 서브모듈 커밋을 가져오고 의존성을 확인한 뒤 `colcon build --symlink-install --parallel-workers 3`과 검증을 실행합니다.
따로 colcon을 실행할 필요가 없습니다. 스크립트가 종료되면 현재 터미널에 환경을 적용하기 위해 마지막 source 명령이 필요합니다.

## 최초 설치

Git과 ROS 2 Jazzy Desktop이 설치된 PC에서 다른 워크스페이스를 불러오지 않은 새 터미널을 사용합니다.

```bash
mkdir -p ~/Project/Cobot2
cd ~/Project/Cobot2
git clone --recurse-submodules https://github.com/YeongKyunJeong/cobot2_ws.git
cd cobot2_ws
bash setup.sh --install-deps
source install/setup.bash
```

`--install-deps`는 sudo로 APT 의존성을 설치하고 rosdep을 초기화·갱신한 뒤 전체 빌드와 검증까지 진행합니다.
패키지 변경 목록을 확인하고 진행하세요. 의존성이 이미 설치되어 있으면 `bash setup.sh`만 사용해도 됩니다.
일반 clone으로 받은 경우에도 스크립트가 서브모듈을 초기화합니다. 기존 a10 설치 스크립트는 다시 실행할 필요가 없습니다.

### 기존 일반 빌드에서 처음 전환할 때

기존 복사본과 링크가 충돌하지 않도록 한 번만 이전 빌드 결과를 워크스페이스 밖으로 옮깁니다.
이미 symlink 방식으로 빌드한 PC나 새로 clone한 PC에서는 생략하세요.
실행 중인 노드를 종료하고 새 터미널에서 워크스페이스 루트로 이동한 후 실행합니다.

```bash
backup=$(mktemp -d ../cobot2_ws-before-symlink.XXXXXX) &&
  mv build install log "$backup/" &&
  bash setup.sh &&
  source install/setup.bash
```

위 명령은 기존 `build/`, `install/`, `log/`가 모두 있는 경우에 사용합니다. 소스와 Git 기록은 그대로 유지됩니다.

## 프로젝트 구조

기존에 저장소 밖에 있던 `기획/` 폴더를 `docs/planning/`으로 옮겼습니다. 기획 자료는 이곳에서 관리하고, ROS 2 통신 설계서는 `docs/` 바로 아래에 둡니다.

```text
cobot2_ws/
├── README.md
├── LICENSE
├── .env.example                     # 팀이 공유하는 빈 API 키 템플릿
├── .env                             # 각 PC에서 생성하는 로컬 API 키 (Git 제외)
├── setup.sh                         # 의존성 설치, 빌드, 검증
├── .gitignore                       # 빌드 결과와 로컬 환경 제외
├── .gitmodules                      # 외부 저장소 주소와 경로
├── docker/voice/                    # 음성 이미지 빌드 설정과 컨테이너 진입점
├── scripts/
│   ├── cobot2-voice.sh              # 음성 이미지 빌드·점검·모델 준비·단독 시험·실기 연결
│   ├── publish_board_lines.py       # AI 없이 판서용 문자열 한 건 발행
│   └── board_lines.yaml             # 테스트 토픽과 수식 목록
├── docs/
│   ├── planning/                    # 학습 비서 기획 및 일정 관리
│   │   ├── 학습비서_로봇_프로젝트_개요서.md
│   │   ├── 학습비서_로봇_프로젝트_개요서.pdf
│   │   ├── 학습비서_개발_통합_일정.md
│   │   ├── 학습비서_화면_설계.md
│   │   ├── screens/                 # 3번 문제 풀이와 판서 화면 시안
│   │   │   ├── student-web.svg      # 학생 웹
│   │   │   └── operator-pc.svg      # 관리자 PC HMI
│   │   ├── agent.md                 # 개발 에이전트 지침
│   │   └── outputs/20261224-plan/
│   │       └── 학습비서_개발_통합_일정.xlsx
│   ├── ros2_communication.md        # 통신 흐름과 토픽명
│   └── ros2_interfaces.md           # 메시지·서비스·액션 필드 초안
├── references/                      # 강의 자료와 예제용 워크스페이스
│   ├── README.md                    # 예제 코드 분석과 실행 방법
│   ├── .gitignore                   # 강의 워크스페이스의 로컬 파일 제외
│   ├── COLCON_IGNORE                # 팀 빌드에서 이 트리 제외
│   ├── ros2_ws/src/
│   │   ├── pick_and_place_text/     # 텍스트 명령 기반 Pick and Place
│   │   ├── robot_control/           # 좌표 변환과 파지·이송
│   │   ├── rokey_cobot2/            # 로봇 기초 제어
│   │   ├── voice_processing/        # 호출어 감지와 음성 처리
│   │   └── yolo_container/          # 객체 인식과 깊이 좌표 계산
│   └── voice_ws/src/
│       ├── pick_and_place_voice/    # 음성 기반 통합 예제
│       └── od_msg                   # 공용 서비스 정의 링크
├── external/
│   ├── COLCON_IGNORE                # 통합 저장소 전체의 중복 탐색 방지
│   └── m0609_rg2_integration/       # 통합 저장소 서브모듈
│       └── src/m0609_rg2_bringup/   # 통합 Bringup 원본
├── src/                             # 팀의 새 ROS 2 패키지 개발 위치
│   ├── doosan-robot2/               # 두산 드라이버 서브모듈
│   ├── onrobot-ros2/                # RG2 드라이버 서브모듈
│   └── m0609_rg2_bringup            # 위 Bringup 원본을 가리키는 상대 링크
├── build/                           # 빌드 중간 결과 (Git 제외)
├── install/                         # 실행 파일과 환경 설정 (Git 제외)
└── log/                             # 빌드 로그 (Git 제외)
```

예를 들어 새 비전 패키지는 `src/vision/`에 만듭니다. 세 외부 저장소는 상위 저장소에 기록된 커밋으로 버전을 맞춥니다.
외부 드라이버를 교체할 때만 서브모듈 포인터를 갱신합니다. `src/m0609_rg2_bringup`은 저장소에 포함된 링크이므로
다른 PC에서도 동일한 구조로 동작합니다. 빌드가 만드는 링크와는 별개입니다.

## 환경 점검과 가상 로봇

```bash
bash setup.sh --check
```

설치나 빌드 없이 서브모듈 버전, 의존성, 패키지 경로와 launch 인자를 검사합니다. 실제 로봇과 통신하지 않습니다.

가상 로봇에는 Docker 사용 권한과 그래픽 환경이 필요합니다. 아래 launch는 기존
`dsr01_emulator` 컨테이너를 강제로 제거하고 다시 시작하므로 다른 작업에서 사용 중인지 먼저 확인하세요.

```bash
source install/setup.bash
docker pull doosanrobot/dsr_emulator:3.0.1
ros2 launch m0609_rg2_bringup bringup.launch.py mode:=virtual camera:=false
```

설치 스크립트는 Docker, USB 접근 규칙, DDS 설정, 사용자 셸 설정을 변경하지 않습니다.
D435i를 함께 사용하려면 카메라 연결과 USB 권한을 확인하고 `camera:=true`를 지정합니다.
