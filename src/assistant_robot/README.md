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

# 물건 옮기기 액션 서버

`robot_server`는 작업 관리자의 `FETCH_ITEM`, `RETURN_ITEM` 요청을 받아 품목 하나를 옮기고, `WRITE` 요청을 받아 보드에 수식을 쓰고, `RECOVER` 요청을 받아 그리퍼를 열고 HOME으로 간다. `RobotState`도 발행한다. 음성까지 포함한 전체 실행은 [작업 관리자 README](../assistant_manager/README.md)를 본다.

## 모의 로봇으로 실행

```bash
export ROS_DOMAIN_ID=77 ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST
ros2 launch assistant_robot robot_server.launch.py robot_mode:=sim control_mode:=vision
ros2 topic echo /assistant/test/robot/state   # 다른 터미널. 같은 도메인 설정이 필요하다
```

- `sim`은 `/assistant/test/robot/...`, `real`은 `/assistant/robot/...` 이름을 쓴다. `sim`은 도메인 50이거나 `LOCALHOST`가 아니면 시작하지 않는다.
- 실패 재현, 품목별 구역, 모의 지원 품목은 [robot_server.yaml](config/robot_server.yaml)에서 바꾼다.

## 실제 로봇으로 실행

**요청이 오면 실제 로봇이 움직인다. 아직 실물로 확인하지 않았다.** 로봇 PC에서 드라이버와 카메라를 먼저 켜고, 화면 앞에 사람이 앉은 터미널에서 실행한다.

```bash
bash scripts/robot_server.bash vision     # 모드 1. 모드 2는 grasp
ros2 topic echo /assistant/robot/state    # 다른 터미널. can_execute가 true면 준비된 것이다
```

이 스크립트는 자기 위치로 작업공간을 찾으므로 어느 폴더에서 실행해도 된다. 준비되지 않았으면 `RobotState.detail`에 빠진 것이 나온다. 로봇 프로그램을 실행할 Python(`.venv/bin/python`), 카메라 이름, RG2 주소는 [robot_server.yaml](config/robot_server.yaml)의 `real`에서 바꾸거나 `-p real.camera:=/camera`처럼 뒤에 붙인다.

- **자동** — 모드 1은 요청이 오면 Enter 없이 바로 움직인다(판서 포함). 요청하기 전에 가는 길에서 사람과 물건을 비운다. 움직이기 전마다 확인하려면 `-p real.ask:=true`를 붙인다. 모드 2는 언제나 확인한다.
- **확인** — 확인할 때는 움직이기 전마다 이 터미널에서 Enter를 누른다. 요청 전에 눌러 둔 Enter는 버린다. 무엇을 기다리는지는 `RobotState.detail`에도 나온다. `ros2 launch`로 띄우면 Enter를 받을 수 없어 준비되지 않은 상태로 남는다.
- **거절** — 확인을 거절하려면 Ctrl+D를 누른다. `OPERATOR_STOPPED`로 끝난다. 모드 2의 질문에는 화면에 나온 s, q도 쓸 수 있다.
- **취소** — `/assistant/task/cancel`이 로봇 프로그램까지 전달된다. 물건을 들기 전이면 그 자리에서 멈춘다. **든 뒤에는 멈추지 않고 정해진 자리에 놓고 HOME까지 간 다음** `CANCELED`로 끝난다. 확인하는 방식이면 이때도 Enter가 계속 필요하다.
- **급할 때는 물리 비상정지를 누른다.** 작업 취소와 Ctrl+C는 비상정지가 아니다. Ctrl+C, 서버 종료, 터미널 닫기는 물건을 들었어도 그 자리에 멈추게 한다.
- **멈춘 뒤** — 들기 전에 취소하면 HOME이 아닌 곳에 서 있을 수 있다. 그러면 다음 요청이 `ROBOT_NOT_READY`로 끝나므로 HOME으로 보낸 뒤 다시 요청한다. 작업이 `BLOCKED`면 관리자 앱의 복구 버튼을 쓴다. 정지를 확인하지 못해 재시작이 차단됐으면 현장을 확인하고 이 서버를 다시 시작한 뒤 복구한다. 다시 켜도 이전 동작을 이어서 하지 않는다.
- **제어 방식** — 시작할 때 한 번 정하고 실패해도 바꾸지 않는다. 정리는 가져온 방식으로만 한다. 다르면 `RETURN_MODE_MISMATCH`로 끝난다. `log/robot_mode.json`에 기록이 없으면 사람이 꺼낸 물건으로 보고 지금 방식으로 찾아본다.
- **이미 목적지에 있는 지우개** — 집지 않고 `ALREADY_IN_PLACE`로 끝난다. 모드 1의 지우개만 알아본다. 펜이 연필꽂이에 있으면 `NOT_FOUND`다.
- 서버를 켠 동안 `scripts/`의 로봇 프로그램이나 `real_test.sh`를 따로 실행하지 않는다.

## 멈춘 뒤 복구하기 (`RECOVER`)

작업 관리자가 관리자 앱의 복구 요청을 받으면 보낸다. 제어 방식과 상관없이 [recover_home.py](../../scripts/recover_home.py)가 그리퍼 열기 → 열림 확인 → HOME 순서로 한 번 움직인다.

- **Enter를 묻지 않는다.** 누르자마자 들고 있던 물건이 그 자리에서 떨어지고 팔이 움직이므로, 버튼을 누르기 전에 물건을 받치거나 치우고 주변에서 물러난다.
- HOME보다 낮으면 먼저 곧게 올라간 뒤 관절로 간다. 저장한 자세들에서는 고정물에 닿지 않는 것을 계산으로 확인했다. **책상에 새로 놓인 물건은 피하지 못한다.**
- 열린 것을 확인하지 못하면 움직이지 않는다. 비상·보호 정지, 연결 끊김, 수동 모드에서는 시작하지 않는다.

```bash
source scripts/pen_env.bash
python3 scripts/recover_home.py plan   # 이동 없이 지금 자세에서 갈 수 있는지만 확인
```

**아직 실물로 확인하지 않았다.**

## 보드에 판서하기 (`WRITE`)

목표에는 `task_id`, `step_id`, `board_lines`만 넣는다. 마카 자리와 보드 위치는 [pen_real.yaml](config/pen_real.yaml)의 실측값을 쓴다. **모드 1(`vision`)에서만 된다.** 모드 2는 `NOT_IMPLEMENTED`로 거절하고 모드 1로 바꿔 시도하지 않는다.

[board_write.py](../../scripts/board_write.py)가 `pen_write.bash`와 같은 순서를 한 프로세스에서 한다. HOME에서 시작해 집기, 들기, 쓰기, 돌려놓기를 **Enter 없이** 이어서 한다. `real.ask`가 true면 단계마다 한 번씩 모두 네 번 누른다.

```bash
python3 scripts/board_write.py plan -- '2x=11-3' '2x=8' 'x=4'   # 이동 없이 글자, 보드 범위와 획 수만 확인
```

- **쓰기 전에 카메라로 보드를 확인한다.** 서버는 `board_write.py`를 감싼 [board_cycle.py](../../scripts/board_cycle.py)를 실행한다. 지금 자리에서 보드 위로 가서 찍고, 글씨가 없으면 바로 쓴다. 남아 있으면 보드 지우개를 찾아 지운 뒤 다시 찍어 확인하고 쓴다. 두 번 지워도 남으면 쓰지 않고 끝낸다. 그래서 판서에도 카메라가 켜져 있어야 한다. 확인만 해 보려면 `python3 scripts/board_cycle.py look`을 쓴다. **실물로는 아직 확인하지 않았다.**
- 빈 줄, 쓸 수 없는 글자, 보드를 벗어나는 수식은 움직이기 전에 `EMPTY_BOARD_LINES`, `UNSUPPORTED_GLYPH`, `BOARD_BOUNDS_EXCEEDED`로 거절한다.
- 보드에 글씨가 남아 있으면 처음 지우기 직전에 `WIPING`을 한 번 보낸다. 작업 관리자가 이때 "기존 판서를 지울게요."라고 말하게 한다. 두 번째로 지울 때는 보내지 않는다.
- 그 뒤의 피드백은 `GRASPING → MOVING → WRITING → WRITING_ANSWER → PLACING → VERIFYING → RETREATING`이다. `WRITING_ANSWER`는 마지막 줄의 첫 획을 긋기 직전이며, 작업 관리자가 이때 해설을 읽게 한다. 시간으로 어림한 값이 아니다.
- 쓰는 중에 취소하면 긋던 획까지만 쓰고, 마카를 돌려놓고 HOME까지 간 다음 `CANCELED`로 끝난다.
- `OK`는 답까지 쓰기 시작했고 마카를 돌려놓은 뒤 HOME에 도착했다는 뜻이다. **글씨가 제대로 써졌는지는 확인하지 않으므로** 눈으로 본다.
- 마카를 헛집거나 쓰다가 자세가 어긋나면 `GRIP_UNCERTAIN`으로 끝나고 집게를 자동으로 열지 않는다. 마카를 받치고 현장을 정리한 뒤 서버와 작업 관리자를 다시 시작한다.
- `sim`은 단계만 흉내 내고 `PREVIEW_ONLY`로 끝낸다.

## 실기 실행부의 구조

| 파일 | 역할 |
| --- | --- |
| [robot_server.py](assistant_robot/robot_server.py) | 목표 검사, 상태 발행, 결과와 장비 상태 대조 |
| [robot_runner.py](assistant_robot/robot_runner.py) | 실행부가 지킬 형식과 모의 실행부 |
| [real_runner.py](assistant_robot/real_runner.py) | 로봇 프로그램을 자식 프로세스로 실행하고 결과 판정 |
| [device_watch.py](assistant_robot/device_watch.py) | 드라이버와 RG2의 상태 읽기. 명령은 보내지 않는다 |
| [board_check.py](assistant_robot/board_check.py) | 판서할 수식을 쓸 수 있는지 검사 |
| [action_bridge.py](../../scripts/action_bridge.py) | 자식 안에서 진행 상황을 파이프로 보내고 취소를 Ctrl+C로 바꾼다 |

실행할 프로그램은 [robot_mode.py](../../scripts/robot_mode.py)의 `TASKS`와 `command()`가 정한다. 판서만 `board_cycle.py`를 쓴다. `robot_mode.py`의 `write`는 취소를 받지 않고 진행을 알리지 않기 때문이다. 진행 상황은 [book_pick.py](../../scripts/book_pick.py)와 [pen_pick.py](../../scripts/pen_pick.py)의 `report()` 호출, 모드 2의 `Session`·`Worker` 함수에서 나온다. 화면의 글은 읽지 않는다. **이 함수들의 이름이나 순서를 바꾸면 `test_real_runner.py`를 함께 돌려 본다.**

- `OK`의 근거는 목표 자세 도달, 집게 열림, 이탈과 HOME 도착, 끝난 뒤 새로 읽은 정지·안전·집게 상태다. 종료 코드만으로 성공하지 않는다.
- 모드 1의 지우개는 잡아도 RG2 신호가 없다. 들었는지 확인하지 못했다고 `detail`에 적고 보유 ID는 비워 둔다. 그래서 **헛집어도 끝까지 가면 `OK`가 나올 수 있다.** 놓인 지우개를 눈으로 확인한다.
- 로봇 프로그램이 도는 동안 서버는 RG2에 접속하지 않는다. 로봇 드라이버가 이동 중에 상태를 답하지 않으면 안전 상태를 `UNKNOWN`으로 발행하고, 끝난 뒤 다시 읽어 판정한다.

## 제어 방식별 실기 지원표

대체 장비로 연결을 확인한 것과 실물로 확인한 것은 다르다. 로봇 담당자와 확인한 뒤 실물 결과를 채운다.

| 제어 방식 | 수학책 가져오기 | 펜 가져오기 / 반납 | 필기용 지우개 가져오기 / 반납 | 수학책 반납 | 판서 |
| --- | --- | --- | --- | --- | --- |
| `vision` | 연결됨 · 실물 미검증 | 연결됨 · 실물 미검증 | 연결됨 · 실물 미검증 | 후속 개발 | 연결됨 · 실물 미검증 |
| `grasp` | 연결됨 · 실물 미검증 | 연결됨 · 실물 미검증 | 연결됨 · 실물 미검증 | 후속 개발 | 지원하지 않음 |
