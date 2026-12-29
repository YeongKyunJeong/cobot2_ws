# 학습 비서 로봇 · Cyclone DDS 팀 통합 가이드

**v1.1 · 2026-12-29 · [통신 설계 v0.8](ros2_communication.md) · [인터페이스 정의 v0.8](ros2_interfaces.md)**

팀 통합에 참여하는 ROS 2 노드는 **ROS 2 Jazzy + Eclipse Cyclone DDS**를 사용한다. 이 결정은 노드의 실행 환경에 적용한다. 기존 `/assistant` 이름, QoS, 메시지·서비스·액션 21개와 두산 드라이버의 기존 이름은 유지한다.

## 무엇을 맞추나

| 실행 환경 | `RMW_IMPLEMENTATION` | `ROS_DOMAIN_ID` | `ROS_AUTOMATIC_DISCOVERY_RANGE` |
| --- | --- | --- | --- |
| 여러 PC의 팀 통합과 실기 | `rmw_cyclonedds_cpp` | `50` | `SUBNET` |
| 한 PC의 HMI 연동 시험 목표 | `rmw_cyclonedds_cpp` | `52` | `LOCALHOST` |
| 한 PC의 작업 관리자·AI 시험 예시 | `rmw_cyclonedds_cpp` | `77` | `LOCALHOST` |

같은 시험에 참여하는 노드와 ROS CLI는 같은 행을 사용한다. 단독 모의 시험은 다른 빈 도메인도 쓸 수 있다. 여러 PC에서 장비 없이 먼저 시험할 때는 다 같이 별도 시험 도메인과 `SUBNET`을 사용한다. 예를 들어 HMI 전환 후에는 `--network`만 추가하고 PM·AI도 `export ROS_DOMAIN_ID=52 ROS_AUTOMATIC_DISCOVERY_RANGE=SUBNET`으로 맞춘다. `50`에는 실기 장비가 있을 수 있다. 도메인 분리는 장비 안전장치를 대신하지 않는다.

**적용 현황** · `main@52aa004`의 HMI 실행기와 로봇 환경 스크립트에는 Fast DDS 설정이 남아 있다. 로봇 `feature/update@cae943f`는 Cyclone DDS로 변경했다. 한 PC에서 HMI 통신 모듈의 설정을 임시로 바꾸고 작업 관리자와 AI를 연결해 풀이·확인·취소를 검증했다. 기본 HMI 실행기 전환, 여러 PC 및 비전 컨테이너를 포함한 통합 시험은 남아 있다.

## 각 담당자가 바꿀 부분

| 담당 | 수정·확인할 위치 | 완료 기준 |
| --- | --- | --- |
| PM · 작업 관리자 | [작업 관리자 실행법](../src/assistant_manager/README.md)에 따라 실행 환경을 통일한다. 작업 관리자 자체는 터미널 설정을 상속한다. 팀에서 한 PC만 `task_manager`를 실행하고 각 PC의 브랜치·도메인·탐색 범위를 대조한다. | HMI에서 제출·확인·취소가 되고, AI 액션 결과와 같은 `task_id`의 최종 상태를 받는다. |
| 로봇 제어 | [pen_env.bash](../scripts/pen_env.bash)의 Fast DDS 지정과 고정된 홈 경로를 확인한다. `feature/update` 병합 시 Cyclone DDS 설정을 유지하고, 경로는 스크립트 위치에서 저장소 루트를 찾도록 수정한다. 브링업·제어 노드·점검 CLI의 설정을 맞춘다. | 기존 브링업과 제어 노드가 같은 도메인에서 보이고 상태 조회가 된다. 통신 시험에는 이동·파지 명령을 사용하지 않는다. |
| AI · 비전·음성 | [Docker 실행 환경](../src/assistant_ai/README.md)과 이미지 빌드 설정을 확인한다. ROS 노드가 실행되는 곳에 RMW를 설치하고 실행 시 환경변수를 전달한다. 호스트와 컨테이너에서 같은 `assistant_interfaces`를 각각 빌드한다. | 다른 PC에서 `ai/interpret`와 `ai/solve` 액션을 호출해 결과를 받는다. 음성을 켜면 `ai/speak`, 비전을 연결하면 카메라 입력도 점검한다. |
| HMI · DB | [ros_node.py](../src/assistant_hmi/assistant_hmi/ros_node.py)의 `read_config()`, `ros_environment()`와 [ros.yaml](../src/assistant_hmi/config/ros.yaml)을 수정한다. [run_server.sh](../src/assistant_hmi/run_server.sh)와 [run_manager.sh](../src/assistant_hmi/run_manager.sh)가 같은 설정을 쓰는지 확인한다. | 백엔드와 작업 관리자가 각각 다른 PC에서도 연결된다. 학생 웹, 관리자 앱의 HTTP·WebSocket과 Neo4j 접속 방식은 유지한다. |

### HMI 실행 옵션의 전환 기준

- `--team`은 도메인만 52에서 50으로 바꾼다. `--network`는 다른 PC 탐색을 허용한다. 두 옵션은 독립적으로 유지하고, 기본 실행은 로컬로 격리한다.
- `rmw_fastrtps_cpp` 강제 지정, [Fast DDS 전용 XML](../src/assistant_hmi/config/ros_local.xml) 주입, `ROS_DISCOVERY_SERVER` 필수 검사와 공유 서버 시작 절차를 제거한다. 로컬에서는 외부 피어와 사용자 XML이 격리를 깨지 않게 한다. 네트워크 모드에서는 팀이 지정한 `ROS_STATIC_PEERS` 또는 `CYCLONEDDS_URI`를 지우지 않는다.
- `--manager`는 팀 작업 관리자를 사용한다. `--ros`는 로그인 학생 변경을 알리는 별도 옵션이다. [학생 알림](../src/assistant_hmi/assistant_hmi/student_topic.py)도 같은 통신 환경을 적용한다. 이 변경으로 학생 전환 기능의 시연 범위가 달라지지 않는다.
- [작업 관리자 통신 시험](../src/assistant_hmi/test/test_ros_manager.py)과 [학생 알림 시험](../src/assistant_hmi/test/test_student_topic.py)에서 기존 Fast DDS 전용 가정을 대체한다. 서버 주소 없이 네트워크 모드가 시작되는지, 로컬 격리·연결 복구·늦은 구독이 유지되는지 확인한다.

## 실행 환경 준비

ROS 2 노드를 실행하는 Ubuntu 24.04 환경마다 `ros-jazzy-rmw-cyclonedds-cpp`를 설치한다. 컨테이너에서는 이미지 빌드 단계에 포함한다. 패키지가 이미 설치되어 있으면 설치를 생략한다.

```bash
sudo apt install ros-jazzy-rmw-cyclonedds-cpp
```

저장소 루트에서 빌드를 마친 뒤 각 터미널에서 아래 공통 설정을 적용한다. 전역 셸 설정을 바꾸지 않아도 된다. 다음은 별도 XML 없이 시작하는 예시다.

```bash
source /opt/ros/jazzy/setup.bash
source install/setup.bash
unset ROS_DISCOVERY_SERVER ROS_SUPER_CLIENT FASTRTPS_DEFAULT_PROFILES_FILE FASTDDS_DEFAULT_PROFILES_FILE
unset ROS_LOCALHOST_ONLY ROS_STATIC_PEERS CYCLONEDDS_URI
export RMW_IMPLEMENTATION=rmw_cyclonedds_cpp
```

아래에서 **하나만** 선택한다.

```bash
# 팀 통합
export ROS_DOMAIN_ID=50 ROS_AUTOMATIC_DISCOVERY_RANGE=SUBNET
```

```bash
# 한 PC에서 장비 없이 작업 관리자와 AI를 시험
export ROS_DOMAIN_ID=77 ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST
```

RMW를 바꾼 뒤에는 실행 중인 노드를 새 환경에서 다시 시작한다. ROS CLI가 예전 설정을 계속 쓰면 해당 도메인의 터미널에서 `ros2 daemon stop` 후 다시 조회한다. 아래 출력은 **현재 터미널에서 새로 시작한 프로세스** 기준이다. 스크립트가 별도로 덮어쓰는 값은 해당 프로세스의 시작 로그에서도 확인한다.

```bash
python3 -c 'import rclpy; print(rclpy.get_rmw_implementation_identifier())'
printenv ROS_DOMAIN_ID ROS_AUTOMATIC_DISCOVERY_RANGE
```

다른 PC가 보이지 않으면 네트워크 연결, 방화벽, 무선 단말 간 차단과 사용 중인 랜카드를 확인한다. 멀티캐스트만 제한되고 PC 간 직접 통신이 가능한 환경에서는 상대 PC 주소를 `ROS_STATIC_PEERS`에 지정해 다시 시작한다. 예를 들어 `export ROS_STATIC_PEERS='192.168.0.11;192.168.0.12'`의 주소는 현장 PC 주소로 교체한다. 로봇 전용 유선망과 팀 네트워크를 함께 쓰면 필요에 따라 `CYCLONEDDS_URI`로 인터페이스를 선택한다. 현장 주소나 특정 PC의 XML 경로를 소스에 고정하지 않는다.

## AI 컨테이너에서 DDS가 필요한 경우

| 실행 방식 | 적용할 곳 |
| --- | --- |
| 컨테이너 안의 비전·음성 노드가 ROS 2 토픽·서비스·액션을 직접 사용 | 컨테이너 안에도 Jazzy, Cyclone DDS RMW와 사용하는 ROS 인터페이스를 설치한다. 카메라 드라이버가 호스트에 있다면 호스트의 해당 노드도 같은 통신망에 둔다. |
| 컨테이너는 추론만 수행하고 호스트의 ROS 노드가 HTTP 등으로 호출 | DDS는 호스트 ROS 노드에만 필요하다. 추론 컨테이너의 CUDA·PyTorch·YOLO 버전은 독립적으로 관리한다. |

팀 기준은 RMW 종류와 통신 설정, ROS 인터페이스의 일치다. 모든 머신의 DDS 패치 버전이나 AI 라이브러리 버전을 일괄 고정하지 않는다. 문제 재현을 위해 실제 패키지 버전과 이미지 태그를 남긴다.

Linux Docker에서 ROS 노드를 직접 실행하는 경우의 환경 전달 예시다. 위에서 선택한 호스트 값을 전달하며, `AI_IMAGE`는 팀이 빌드한 이미지 이름으로 먼저 지정한다. 이 예시는 이미지 안의 RMW만 점검한다. GPU·카메라·음성 장치 옵션과 노드 실행은 [AI 실행법](../src/assistant_ai/README.md)을 따른다.

```bash
docker run --rm --network host \
  -e RMW_IMPLEMENTATION -e ROS_DOMAIN_ID -e ROS_AUTOMATIC_DISCOVERY_RANGE \
  -e ROS_STATIC_PEERS \
  "$AI_IMAGE" bash -lc 'source /opt/ros/jazzy/setup.bash && python3 -c "import rclpy; print(rclpy.get_rmw_implementation_identifier())"'
```

`--network host`는 호스트 네트워크를 공유한다. 셸 변수나 파일은 자동으로 전달되지 않는다. XML을 쓰는 경우에만 `-v "$PWD/cyclonedds.xml:/etc/cyclonedds.xml:ro" -e CYCLONEDDS_URI=file:///etc/cyclonedds.xml`처럼 실제 파일을 읽기 전용으로 연결한다. 예시 파일명은 저장소에 포함된 설정이 아니다.

## 통합 시험 순서

**v1.1 추가 · 촬영 시각 확인** — PM·로봇 PC와 AI 호스트·컨테이너가 같은 ROS 시간 기준을 쓰는지 점검한다. 실기 시각과 모의 시각을 섞지 않는다. 카메라의 촬영 시각이 공통 시간 기준으로 변환되어 `Scene.header.stamp`에 들어가는지, 새 촬영이 `Observe.not_before` 이상인지, 해당 시각의 TF를 조회할 수 있는지 확인한다. 시계가 어긋나면 원인을 먼저 해결한다. 수신 시각으로 덮어쓰지 않는다. 동기화 방법과 허용 오차는 팀이 실측 후 정한다.

1. **장비 없는 시험** · 같은 시험 도메인에서 AI는 `ros2 launch assistant_ai ai.launch.py voice:=false`, PM은 `ros2 launch assistant_manager manager.launch.py hybrid:=true`로 한 번씩 실행한다. HMI의 `run_manager.sh`를 추가로 실행하지 않는다.
2. **다른 PC에서 확인** · 여러 PC라면 모두 `SUBNET`을 쓴다. 아래 명령으로 상태 수신, 서비스 타입과 액션 서버를 확인한다. HMI 설정 전환 후에는 [HMI 실행법](../src/assistant_hmi/README.md)에 따라 백엔드를 연결한다.
3. **왕복 확인** · “3번 문제 풀이를 써 줘”를 제출하고 현재 질문에 동의하면 `x=4`와 `PREVIEWED`가 나오는지 확인한다. 별도 요청을 취소해 `CANCELED`까지 확인한다. [CLI 요청 예시](../src/assistant_manager/README.md)를 사용할 수 있다. 이 시험의 관측·판서는 모의다.
4. **실기망 확인** · 담당자가 도메인 50에서 브링업을 확인한 뒤 상태 수신부터 점검한다. 카메라는 실제 프레임 수신과 QoS를 확인한다. 노드 목록에 표시되는 것만으로 장비 동작이나 통합 성공을 판정하지 않는다.

```bash
ros2 node list
ros2 topic echo --once /assistant/task/state assistant_interfaces/msg/TaskState \
  --qos-reliability reliable --qos-durability transient_local --qos-depth 1
ros2 service type /assistant/task/submit
ros2 action info /assistant/ai/interpret
ros2 action info /assistant/ai/solve
```

설정 방법은 [ROS 2 Jazzy의 RMW 선택](https://github.com/ros2/ros2_documentation/blob/jazzy/source/How-To-Guides/Working-with-multiple-RMW-implementations.rst), [탐색 범위와 피어 지정](https://github.com/ros2/ros2_documentation/blob/jazzy/source/Tutorials/Advanced/Improved-Dynamic-Discovery.rst), [Cyclone DDS 탐색 설정](https://cyclonedds.io/docs/cyclonedds/latest/config/discovery-config.html), [Docker 호스트 네트워크](https://docs.docker.com/engine/network/drivers/host/)에서 확인할 수 있다.
