[실물 M0609 펜 픽업과 판서 CLI](PEN_REAL.md) · [Cyclone DDS 팀 통합 가이드](../../docs/cyclonedds.md)

실기 통합은 `rmw_cyclonedds_cpp`, 도메인 50, `SUBNET`을 브링업과 모든 제어·조회 터미널에 함께 적용한다. `main@52aa004`의 [pen_env.bash](../../scripts/pen_env.bash)는 Fast DDS와 고정 경로를 지정한다. `feature/update@cae943f`는 RMW를 전환했으며 경로 수정은 남아 있다. 스크립트 적용 후 실제 설정을 확인한다. 아래 가상 시험은 실기망과 분리한다.

# 두산냥이 화이트보드 판서 미리보기

ROS 2 Jazzy에서 수식 문자열을 보드 평면 위 선분으로 바꾸고 SVG로 확인한다. **M0609나 RG2에 명령을 보내지 않는다.** 카메라, API 키, 로봇 브링업은 필요 없다.

![세 줄 판서 예시](../../docs/whiteboard_sample.svg)

## 1. 빌드와 미리보기

Ubuntu 24.04에서 ROS 2 Jazzy, colcon, NumPy, PyYAML과 pytest를 준비한다. 저장소 루트에서 실행한다.

```bash
cd ~/cobot2_ws
source /opt/ros/jazzy/setup.bash
colcon build --symlink-install --packages-up-to assistant_robot
source install/setup.bash
ros2 run assistant_robot board_preview "2x + 5 = 15" "2x = 10" "x = 5"
python3 -m pytest -q src/assistant_robot/test
```

현재 폴더의 `board_preview.svg`를 브라우저에서 연다. 기본 출력은 실행할 때마다 덮어쓴다. 다른 이름은 `-o example.svg`로 지정한다. 음수로 시작하는 줄은 `board_preview -- "-2x = 4"`처럼 입력한다.

- 한 인자가 한 줄이다. 숫자, 소문자 x, 공백, +, -, =를 지원한다.
- 가상 보드는 300 × 240 mm다. 여백 15 mm, 글자 12 × 24 mm, 줄 간격은 시작점 기준 40 mm다. 실제 보드의 좌표를 적용하지 않는다.
- 예제는 49개 선분이다. 각 선분을 독립된 획으로 취급한다. 빈 줄, 미지원 기호, 범위 초과는 각각 EMPTY_LINE, UNSUPPORTED_GLYPH, OUT_OF_BOARD로 차단한다.
- P1 오차 50.42 mm는 실측값 재확인이 필요하다는 진단이다. SVG는 이 좌표를 사용하지 않는다.

[팀 인수인계](../../docs/whiteboard_handoff.md) · [인터페이스 정의](../../docs/ros2_interfaces.md)

## 2. 토픽으로 가상 펜 이동 시험

위 빌드 후 A, B 두 터미널에서 각각 다음 환경을 준비한다.

```bash
cd ~/cobot2_ws
source /opt/ros/jazzy/setup.bash
source install/setup.bash
export RMW_IMPLEMENTATION=rmw_cyclonedds_cpp
export ROS_DOMAIN_ID=198 ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST
```

A에서 화면을 연다. GUI는 python3-tk와 그래픽 세션이 필요하다. 화면 없이 시험하려면 --ros-args 이후를 생략한다.

```bash
ros2 run assistant_robot writing_test --ros-args -p gui:=true
```

B에서 아래 요청 중 하나를 보낸다. DONE 이후 다음 요청을 보내면 이전 그림이 지워진다.

```bash
ros2 topic pub --once /assistant/test/write std_msgs/msg/String "{data: '123'}"
ros2 topic pub --once /assistant/test/write std_msgs/msg/String '{data: "2x + 5 = 15\n2x = 10\nx = 5"}'
ros2 topic pub --once /assistant/test/cancel std_msgs/msg/String "{data: 'CANCEL'}"
```

- status와 frame은 각각 /assistant/test/status 및 /assistant/test/frame에서 std_msgs/msg/String으로 발행한다. frame의 JSON에는 simulation, stage, xyz_mm, grip가 담긴다. 실행 중 추가 입력은 BUSY로 거절한다.
- 가상 펜은 거치대에서 가상 파지 후 상승하고, 획마다 이동·하강·그리기·상승한 뒤 반납한다. 취소하면 가상 상태만 초기화한다. 테스트 취소는 물리적 비상정지 기능이 없다.
- 보드 로컬 좌표의 데모 영역은 X 30~210, Y 30~150 mm다. 과도한 길이는 OUT_OF_BOARD로 거절한다. 아래쪽 P2 영역 표시와 가상 높이는 실제 교시점이나 안전 경계와 무관하다.
- 시간에 따른 3차 보간을 사용한다. 각도, 관절, 속도 피드백, 실제 파지 및 충돌은 시뮬레이션하지 않는다. 이 노드에는 실기 출력을 켜는 옵션이 없다.

### 파지와 필기 방식 변경

서버 시작 시 config/pick_plan.yaml의 Base 기준 RG2 TCP 목표 후보와 누락값을 출력한다. null은 실측 전이다. GUI의 HOME과 거치대는 화면용 예시이고 실기 좌표를 재현하지 않는다.

1. 홈에서 열고 홈 TCP Z를 유지하며 파지점 XY로 접근한다. 하강 전에 파지 자세를 맞춘다.
2. Base Z로만 내려가 파지 후 확인한다. 가상 확인 단계는 센서 신호가 아니다.
3. 파지점 Z 169.53에서 50 mm 상승하면 219.53 mm다. 거치대 이탈과 회전 여유는 실측해야 한다.
4. MOVEJ_PLACEHOLDER는 전환 표시만 한다. 보드 접근 관절값과 중간 관절 경로는 검증 전이다. 화면의 TRAVEL은 가상 직선이다.
5. 첫 판서는 위치 목표를 잇는 movel 방식으로 계획한다. speedl과 순응 제어는 사용하지 않는다. 현재 노드는 펜촉의 2D 획만 모사한다. 실제 펜 자세, 접촉 깊이, 안전 경계는 별도 검증한다.

RG2 목표 폭은 15 mm, 설정 힘은 40 N이다. 실제 파지 성공 여부는 별도로 확인한다. 열림 폭은 미정이다.
## 위첨자 테스트

`x^2`와 `x²`는 같은 경로를 만든다. 숫자나 x 바로 뒤의 ²만 지원한다. 위첨자는 일반 숫자 크기의 절반이다.

```bash
ros2 run assistant_robot board_preview 'x^2 +3x + 4 = 42' -o quadratic.svg
ros2 topic pub --once /assistant/test/write std_msgs/msg/String "{data: 'x^2 +3x + 4 = 42'}"
```
