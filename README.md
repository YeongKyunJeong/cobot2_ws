# Cobot2 · M0609 + RG2

Ubuntu 24.04와 ROS 2 Jazzy에서 두산 M0609, OnRobot RG2, RealSense D435i를 사용하는 팀 워크스페이스입니다.
워크스페이스 루트가 Git 저장소입니다. **팀 패키지는 `src/` 바로 아래에 추가하고, 빌드에는 `--symlink-install`을 사용합니다.**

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

```text
cobot2_ws/
├── README.md
├── setup.sh                         # 의존성 설치, 빌드, 검증
├── .gitignore                       # 빌드 결과와 로컬 환경 제외
├── .gitmodules                      # 외부 저장소 주소와 경로
├── external/
│   ├── COLCON_IGNORE                # 통합 저장소 전체의 중복 탐색 방지
│   └── m0609_rg2_integration/       # 통합 저장소 서브모듈
│       └── src/m0609_rg2_bringup/   # 통합 Bringup 원본
├── src/
│   ├── doosan-robot2/               # 두산 드라이버 서브모듈
│   ├── onrobot-ros2/                # RG2 드라이버 서브모듈
│   └── m0609_rg2_bringup            # 위 Bringup 원본을 가리키는 상대 링크
├── build/                           # 패키지별 빌드 중간 결과
├── install/                         # 실행 파일과 환경 설정
└── log/                             # 빌드 로그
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
