# assistant_manager

요청 접수, 확인 질문, 취소와 작업 상태 발행을 맡는 `/assistant/task_manager` 노드입니다. HMI와 음성 노드가 같은 서비스를 사용합니다. 해석과 풀이는 AI 노드의 액션에 연결할 수 있습니다. 물품 가져오기와 정리는 [로봇 서버](../assistant_robot/README.md)에 요청하거나 시험용 모의 서버로 진행합니다. 실제 로봇의 이송과 판서는 연결했지만 **실물로는 아직 확인하지 않았습니다**. `manager.launch.py`의 관측과 판서는 모의입니다.

## 실행

[팀 통신 기준](../../docs/cyclonedds.md)은 Cyclone DDS입니다. 작업 관리자는 실행 환경을 상속합니다. 아래는 한 PC에서 시험하는 예시입니다. 여러 PC의 팀 통합에는 도메인 `50`과 `SUBNET`을 적용합니다. HMI에서 `run_manager.sh`를 실행한다면 이 노드를 중복 실행하지 마세요. HMI와 한 PC에서 시험할 때는 아래 예시의 도메인 77을 HMI 기본값인 52로 바꾸세요.

```bash
cd ~/Project/Cobot2/cobot2_ws
source /opt/ros/jazzy/setup.bash
colcon build --symlink-install --packages-up-to assistant_manager
source install/setup.bash
# 실제 로봇이 쓰는 도메인(50)과 분리한다. 시험하는 모든 터미널에 같은 값을 적용한다.
export RMW_IMPLEMENTATION=rmw_cyclonedds_cpp
export ROS_DOMAIN_ID=77 ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST
ros2 launch assistant_manager manager.launch.py mock:=true
```

| 실행 인자 | 해석·풀이 | 관측·판서 | 질문 |
| --- | --- | --- | --- |
| 없음 | `FAILED`, `NOT_IMPLEMENTED` | 실행 안 함 | 없음 |
| `mock:=true` | 모의 | 모의 | 화면만 |
| `hybrid:=true` | `ai/interpret`, `ai/solve` 액션 | 모의 | 화면만 |
| `hybrid:=true speak:=true` | 위와 같음 | 모의 | 화면과 `ai/speak` 음성 |
| 위 세 가지에 `book_test:=true` 추가 | 그대로 | 그대로. 물품 준비·정리는 시험용 액션 서버 | 그대로 |

`mock`과 `hybrid`를 함께 켜거나, `hybrid` 없이 `speak`를 켜거나, `book_test`만 켜면 이유를 알리고 시작하지 않습니다. 시작 로그에 단계별 실행 방식이 나옵니다.

AI와 연동할 때는 양쪽 패키지를 빌드하고 새 터미널마다 `source install/setup.bash`와 위의 RMW·도메인·탐색 범위 설정을 적용합니다. AI 노드를 먼저 실행합니다. 마이크·GPU·API 키가 없어도 됩니다.

```bash
colcon build --symlink-install --packages-up-to assistant_manager assistant_ai
ros2 launch assistant_ai ai.launch.py voice:=false      # 터미널 A
ros2 launch assistant_manager manager.launch.py hybrid:=true  # 터미널 B
```

[fake_task_manager.py](../assistant_ai/test/fake_task_manager.py)와 이름이 겹치므로 함께 실행하지 않습니다.

## 요청해 보기

```bash
# 터미널 2 · 상태 관찰
ros2 topic echo /assistant/task/state assistant_interfaces/msg/TaskState \
  --qos-reliability reliable --qos-durability transient_local --qos-depth 1

# 터미널 3 · 요청. 응답의 task_id와 터미널 2의 prompt_id를 다음 명령에 넣는다.
ros2 service call /assistant/task/submit assistant_interfaces/srv/SubmitTask \
  "{request_id: 'demo-01', source: 'TEXT', text: '3번 문제 풀이를 써 줘'}"
ros2 service call /assistant/task/answer assistant_interfaces/srv/AnswerPrompt \
  "{task_id: '작업 ID', prompt_id: '질문 ID', choice_id: 'confirm'}"
ros2 service call /assistant/task/cancel assistant_interfaces/srv/CancelTask "{task_id: '작업 ID'}"
# BLOCKED인 작업의 복구. real이면 그리퍼가 열리고 로봇이 HOME으로 움직인다.
ros2 service call /assistant/task/recover assistant_interfaces/srv/RecoverTask "{task_id: '작업 ID'}"
```

`task/recover`는 `robot_mode`가 `sim`이나 `real`일 때만 열립니다. 끝나면 `FAILED`와 `stage=RECOVERED`가 되어 새 요청을 받고, 실패하면 `BLOCKED`에 `RECOVERY_FAILED`와 이유가 남습니다. 자동으로 다시 하지 않습니다.

새 작업을 시작할 때는 `request_id`를 바꿉니다. `mock:=true`의 결과는 [manager.yaml](config/manager.yaml)의 `mock`에 있고 요청문이 정확히 같아야 합니다. 항목이 빠지거나 자료형이 다르면 노드가 시작하지 않고 잘못된 위치를 모두 알려 줍니다.

| 요청문 | 예상 결과 |
| --- | --- |
| 3번 문제 풀이를 써 줘 | `INTERPRETING → OBSERVING → WAITING_USER`. `confirm`이면 `SOLVING → EXECUTING → PREVIEWED`, `retry`이면 다시 관측하고 새로 질문 |
| 이 문제 풀어 줘 | 2·3·4번 중에서 고른 뒤 번호와 식을 다시 확인 |
| 4번 문제 풀이를 써 줘 | 확인 후 `FAILED`, `CHECK_FAILED`. 답과 판서 줄은 비움 |
| 다 풀었어요 · 3번 힌트 주세요 | `FAILED`, `NOT_IMPLEMENTED` |
| 수학 공부 준비해 줘 · 수학책 주세요 · 펜과 지우개 주세요 · 펜 정리해 주세요 · 공부 끝났어. 정리해 줘 · 정리해 주세요 | `book_test:=true`에서만 진행. 없으면 `FAILED`, `NOT_IMPLEMENTED` |

모의 단계의 `detail`은 `모의 실행`으로, AI에 요청한 단계는 `AI 노드에 요청했습니다.`로 표시합니다. `PREVIEWED`는 실제 판서 성공이 아니며 SVG도 만들지 않습니다.

`hybrid:=true`에서는 해석과 풀이가 AI 노드의 결과로 정해집니다. AI 노드가 문제를 직접 계산하므로 4번은 `CHECK_FAILED`가 아니라 `x=2`로 풀립니다. AI가 모르는 꼴의 문제는 `NOT_IMPLEMENTED`로 끝납니다. 모의 관측에는 YAML의 문항을 그대로 씁니다.

## HMI 없이 음성으로 물건 옮기기

`voice_robot.launch.py`는 작업 관리자, AI 노드, 로봇 서버를 함께 띄웁니다. HMI와 DB는 필요 없습니다. `run_manager.sh`나 `manager.launch.py`와 동시에 실행하지 마세요. **`sim`은 로봇을 움직이지 않는 모의 실행입니다.**

```bash
colcon build --symlink-install --packages-up-to assistant_manager assistant_robot assistant_ai
source install/setup.bash
# 모든 시험 터미널에 같은 값을 적용한다. 도메인 50이거나 LOCALHOST가 아니면 sim은 시작하지 않는다.
export RMW_IMPLEMENTATION=rmw_cyclonedds_cpp
export ROS_DOMAIN_ID=77 ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST
ros2 launch assistant_manager voice_robot.launch.py robot_mode:=sim control_mode:=vision

# 다른 터미널 · 상태를 보면서 요청한다. request_id는 매번 바꾼다. 취소 방법은 위와 같다.
ros2 service call /assistant/task/submit assistant_interfaces/srv/SubmitTask \
  "{request_id: 'sim-book-01', source: 'VOICE', text: '수학책 주세요'}"
```

| 실행 인자 | 기본값 | 뜻 |
| --- | --- | --- |
| `robot_mode` | `sim` | `off`는 해석만, `sim`은 모의 로봇, `real`은 실제 로봇. `real`은 아래처럼 로봇 서버를 따로 실행해야 합니다. |
| `control_mode` | 없음 | `vision` 또는 `grasp`. 생략하면 [robot_server.yaml](../assistant_robot/config/robot_server.yaml)의 값을 쓰고, 그것도 비었으면 시작하지 않습니다. |
| `voice` | `false` | 마이크로 듣고 질문, 실패 사유, 채점 결과를 말합니다. |
| `grade` | `false` | 페이지 채점 노드를 함께 띄웁니다. `voice:=true`, `ai:=true`와 함께 씁니다. [음성으로 채점하기](#음성으로-채점하기) |
| `ai` | `true` | AI를 Docker 등에서 이미 실행 중이면 `false`로 둡니다. |
| `robot_server` | `true` | 로봇 PC에서 서버를 따로 실행하면 `false`로 둡니다. |

**음성 노드만 Docker로 분리할 때**는 [음성 Docker 실행 순서](../assistant_ai/README.md#도커에서-실행)를 따릅니다. 아래 작업 관리자 명령에 `ai:=false`를 추가하고 `voice:=true`를 유지합니다. 다른 터미널에서 `ros2 launch assistant_ai ai.launch.py voice:=false`로 해석 노드를 켜고, 음성은 `./scripts/cobot2-voice.sh run`으로 한 번만 실행합니다. 웹을 켠 다른 PC의 마이크와 스피커를 쓰려면 뒤에 `사용자@웹PC주소`를 붙입니다.

**실제 로봇으로 실행하기** — **요청하면 Enter 없이 바로 움직입니다(모드 1).** 로봇 서버는 바로 멈출 수 있게 launch에 넣지 않고 로봇 PC의 터미널에서 따로 켭니다. 로봇 실물로는 아직 확인하지 않았습니다. 확인·취소·정지 방법은 [로봇 README](../assistant_robot/README.md)를 먼저 읽으세요.

```bash
# 1. 로봇 PC. 드라이버와 카메라를 켠 뒤 실행한다. 움직이기 전마다 Enter로 확인하려면 뒤에 -p real.ask:=true
bash scripts/robot_server.bash vision
# 2. 작업 관리자 PC. 도메인 50, SUBNET, rmw_cyclonedds_cpp를 로봇 PC와 같게 맞춘다
ros2 launch assistant_manager voice_robot.launch.py robot_mode:=real control_mode:=vision robot_server:=false voice:=true
```

제어 방식은 1번에서 정한 값이 쓰입니다. 두 PC의 시계가 어긋나면 새 상태를 옛것으로 볼 수 있으니 시각을 맞춥니다.

**진행 규칙**

- 품목마다 로봇에 `FETCH_ITEM` 또는 `RETURN_ITEM`을 한 번만 요청합니다. 찾기부터 놓기, 물러나기까지는 로봇이 맡습니다. 로봇의 진행 단계는 `TaskState.stage`에 나옵니다.
- 이미 가져온 품목을 또 요청하면 움직이지 않고 성공으로 끝냅니다. "펜 다시 가져다줘"처럼 [manager.yaml](config/manager.yaml)의 `again_words`가 들어 있으면 기록과 상관없이 가지러 갑니다.
- **펜과 지우개는 가져온 기록이 없어도 로봇이 책상에서 찾아 정리합니다.** "다 정리해 주세요"는 기록과 상관없이 펜, 지우개 순서로 매번 찾아보고, 책상에 나와 있는 것만 돌려놓습니다. 책상이 비어 있어도 로봇이 확인하러 움직입니다.
- 정리할 물건을 찾지 못하면 하나만 말했을 때는 `NOT_FOUND`로 끝내고, 전체 정리에서는 넘어간 뒤 "펜은 찾지 못해 넘어갔습니다."처럼 `detail`에 남깁니다. 이미 제자리에 있으면(로봇 서버의 `ALREADY_IN_PLACE`) 완료로 봅니다. 로봇이 이 세션에서 돌려놓은 물건이 책상에 없을 때도 제자리에 있는 것으로 봅니다. 가려졌거나 집을 수 없는 곳에 있는 물건도 확인하지 못할 수 있으니 책상을 눈으로 확인하세요.
- 집은 뒤 취소·실패한 품목은 위치 미확인으로 남아 정리 대상이 됩니다.
- **책 반납은 지원하지 않습니다.** "다 정리해 주세요"는 책을 다루지 않고 펜과 지우개만 확인한 뒤 세션을 닫습니다. 책은 사람이 치웁니다. "수학책 정리해 주세요"처럼 책을 말하면 `unresolved_ids`에 남겨 `NOT_IMPLEMENTED`로 끝냅니다. 지원 품목은 [manager.yaml](config/manager.yaml)의 `return_items`입니다.
- 로봇 상태가 `server_lost_seconds` 동안 새로 오지 않거나 결과와 상태가 다르면 `BLOCKED`로 두고 다음 품목을 보내지 않습니다. 성공은 같은 `task_id`·`step_id`의 상태가 `READY`이고 `can_execute=true`일 때만 인정합니다.
- 채점, 힌트, 풀이는 `voice:=true`일 때만 됩니다. 아니면 `NOT_IMPLEMENTED`입니다.

## 한 번에 켜기

| 명령 (`ros2 launch assistant_manager ...`) | 켜는 것 |
| --- | --- |
| `student_web.launch.py` | 기록 DB, 웹 서버(http://localhost:8000) |
| `robot_system.launch.py` | 로봇 드라이버, 카메라, 로봇 서버, 작업 관리자, AI, 음성(Docker), 채점, 페이지 촬영, 관리자 앱 |

| 인자 | 기본값 | 뜻 |
| --- | --- | --- |
| `mode` | `real` | `real`은 도메인 50의 실제 로봇, `sim`은 도메인 52의 모의 로봇. 두 명령에 같은 값을 줍니다. |
| `voice` | `true` | 음성 노드. `sim`에서는 켜지 않습니다. |
| `web_pc` | 없음 | 마이크와 스피커를 쓸 다른 PC(`사용자@주소`). 비밀번호를 물을 수 없으니 [SSH 키를 먼저 등록](../assistant_ai/README.md#웹-pc의-마이크와-스피커-쓰기)합니다. |
| `grade` | `true` | 채점 노드와 페이지 촬영. [채점 환경](../assistant_ai/README.md#채점-환경-설치)을 먼저 설치하며, 없는 PC에서는 `false`를 줍니다. `voice:=false`일 때도 `false`를 줍니다. `sim`에서는 켜지 않습니다. **촬영은 Enter 없이 로봇이 움직입니다.** |
| `operator` | `robot_system`은 `true`, `student_web`은 `false` | 관리자 앱. **웹 서버와 같은 PC에서만 접속됩니다.** 웹만 다른 PC에서 켤 때는 `robot_system`에 `false`, `student_web`에 `true`를 줍니다. |

- **준비:** 실제 로봇은 `~/cobot2_ws`가 이 작업공간을 가리켜야 하고, 웹은 `.env`와 `.venv`가 있어야 합니다. 빠진 것이 있으면 이유를 알리고 아무것도 켜지 않습니다.
- **요청하면 Enter 없이 바로 움직입니다.** 제어 방식은 모드 1(`vision`)입니다. 움직이기 전마다 확인하려면 [robot_server.yaml](../assistant_robot/config/robot_server.yaml)의 `real.ask`를 `true`로 바꾸고, 새로 열린 "로봇 서버" 창에서 Enter를 누릅니다. 페이지 촬영은 이 설정과 관계없이 바로 움직입니다.
- **끄기:** `robot_system` 터미널에서 `Ctrl+C`를 한 번 누르고 끝날 때까지 기다립니다. 로봇 서버가 로봇을 멈추고 끝난 뒤에 드라이버를 끕니다. **급할 때는 물리 비상정지를 누릅니다.**
- 이미 켜진 프로그램이 있으면 시작하지 않습니다. `scripts/hmi.bash`와 함께 쓰지 않습니다.
- 하나만 도중에 꺼져도 자동으로 다시 켜지 않습니다. 전체를 끄고 다시 실행합니다.

## 음성으로 채점하기

"선생님, 다 풀었어요"라고 하면 로봇이 그 쪽을 촬영하고, AI가 채점한 결과를 말합니다. `voice_robot.launch.py`에서 `voice:=true`일 때만 연결합니다. 물러나 달라고 말할 수 없으면 로봇을 움직이지 않기 위해서입니다.

| 순서 | `phase` · `stage` | 하는 일 | 말 |
| --- | --- | --- | --- |
| 1 | `WAITING_USER` · `SELECT_PAGE` | 요청문에 "왼쪽"이나 "오른쪽"이 없을 때만 묻기. 음성 노드는 보내기 전에 먼저 묻습니다 | "왼쪽 페이지인가요, 오른쪽 페이지인가요?" |
| 2 | `EXECUTING` · `SPEAKING` | 안내를 끝까지 말하기 | "촬영할게요. 책에서 손을 떼고 물러나 주세요." |
| 3 | `EXECUTING` · `VIEWING` | [page_scan_wait.py](../../scripts/page_scan_wait.py)에 촬영 요청. **Enter 없이 바로 로봇이 움직입니다** | 없음 |
| 4 | `GRADING` · `GRADE` | `ai/grade`에 사진 묶음의 채점 요청 | "사진을 다 찍었어요. 채점하는 데 몇 분 걸려요. 잠시만 기다려 주세요." 그 뒤 30초마다 "아직 채점하고 있어요. 조금만 기다려 주세요." |
| 5 | `SUCCEEDED` | `grades`에 문항별 결과, `page`에 인쇄된 쪽 번호(못 읽으면 빈 글), `detail`에 요약 문장 | "채점했어요. 아홉 문제 중 다섯 문제를 맞았어요. …" |

로봇 없이 시험하기 — 가짜 촬영기가 이 PC에 저장된 사진을 지금 찍은 것처럼 알립니다. 도메인과 탐색 범위는 위와 같이 맞춥니다.

```bash
ros2 launch assistant_manager voice_robot.launch.py robot_mode:=sim control_mode:=vision voice:=true grade:=true
python3 src/assistant_ai/vision/scan_replay.py    # 다른 터미널
```

실제 로봇으로 실행하기 — **아직 로봇과 이어서 확인하지 않았습니다.** 비상정지를 누를 사람이 곁에 있을 때만 켭니다. 채점 노드는 사진 폴더를 직접 읽으므로 2번은 1번과 같은 PC에서 실행합니다.

```bash
# 1. 로봇 드라이버와 카메라를 켠 PC
source scripts/pen_env.bash && .venv/bin/python scripts/page_scan_wait.py
# 2. 같은 PC. cobot2_ws에서 실행하고 도메인과 RMW를 1번과 같게 맞춘다
ros2 launch assistant_manager voice_robot.launch.py robot_mode:=real control_mode:=vision robot_server:=false voice:=true grade:=true
```

- **시작 전 확인:** 촬영 프로그램이나 채점 노드가 꺼져 있으면 물러나라고 말하기 전에 `ROBOT_NOT_READY`나 `SERVER_UNAVAILABLE`로 끝냅니다. 로봇 서버가 켜져 있고 로봇이 물건을 들었거나 정지 상태면 `BLOCKED`입니다.
- **취소:** 촬영 프로그램에 취소가 없어, 촬영 중에 취소하면 다 찍고 돌아온 뒤 `CANCELED`가 됩니다. 위험하면 비상정지를 누릅니다. 채점 중 취소는 바로 멈춥니다.
- **채점 중 안내:** 촬영이 끝났는데 채점이 `grade_notice_seconds`(30초) 안에 끝나지 않으면 "아직 채점하고 있어요. 조금만 기다려 주세요."라고 말하고, 끝날 때까지 같은 간격으로 되풀이합니다. 채점이 길어지는데 아무 말이 없으면 로봇이 멈춘 것으로 보이기 때문입니다. 2026-12-31에 잰 시간(16~25초)이면 한 번도 말하지 않거나 한 번 말합니다. 30초는 **임시값**이며 실제로 들어 보고 정합니다. 결과가 나오면 하던 안내를 끊고 결과를 말합니다.
- **실패:** 촬영하지 못했으면 `SCAN_FAILED`이고 이유는 `detail`에 있습니다. 촬영 프로그램이 도중에 꺼지거나 `scan_limit_seconds`(240초) 안에 끝나지 않으면 로봇이 멈췄는지 알 수 없으므로 `BLOCKED`, `ROBOT_LOST`로 둡니다. 2026-12-30 실제 촬영은 돌아오기까지 한 쪽에 1분 5~20초 걸렸습니다.
- **토픽:** 이름은 [manager.yaml](config/manager.yaml)의 `scan_topic`에 있고 `page_scan.py`, `page_scan_wait.py`에 적힌 이름과 같아야 합니다. 시험이 이를 검사합니다. 로봇 담당이 임시로 정한 이름이라 바뀔 수 있습니다.

## 음성으로 힌트 듣기

채점한 뒤 "선생님, 7번 힌트 주세요"라고 하면 그 문항의 힌트를 말하고 `grades`에 그 문항 하나를 싣습니다. 힌트는 [AI가 채점할 때 만든 문장](../assistant_ai/README.md#힌트-만들기)이고 [hint_flow.py](assistant_manager/hint_flow.py)가 보관합니다. 다시 촬영하거나 채점하지 않으며 로봇도 움직이지 않습니다. 채점처럼 `voice:=true`일 때만 연결합니다.

| 상황 | 동작 | 말 |
| --- | --- | --- |
| 힌트가 있는 문항 | `GRADING` · `SPEAKING` → `SUCCEEDED` | "7번 힌트예요. …" |
| 같은 힌트를 또 부탁 | 다시 말하고 `code`를 `HINT_REPEATED`로 둠 | 위와 같음 |
| 번호를 말하지 않았거나 그 쪽에 없는 번호 | `WAITING_USER`. 힌트가 있는 번호 가운데 고르게 함 | "몇 번 힌트를 드릴까요?" |
| 채점한 적이 없음 | `WAITING_USER`. "네"면 같은 작업에서 채점을 시작 | "먼저 채점할까요?" |
| "142쪽 5번 힌트 주세요"인데 142쪽을 채점하지 않음 | `WAITING_USER`. "네"면 채점을 시작 | "142쪽은 아직 채점하지 않았어요. 먼저 채점할까요?" |
| 맞은 문항이거나 힌트를 만들지 못함 | `FAILED`, `NO_HINT` | "2번은 이미 맞은 문제예요." |

- **공개 시점:** 채점 결과를 발행할 때는 `hint`를 비웁니다. 힌트가 있는지는 요청하기 전에 알 수 없습니다.
- **두 쪽을 채점했을 때:** 쪽마다 따로 보관하고, 같은 번호가 있으면 가장 최근에 채점한 쪽의 힌트를 말합니다. "142쪽 5번"처럼 쪽을 말하면 그 쪽의 힌트만 찾습니다. 같은 쪽을 다시 채점하면 새 결과로 바꿉니다.
- **지우는 때:** 학습 세션이 바뀌면 이전 힌트를 쓰지 않습니다. 작업 관리자를 다시 켜도 사라집니다.

## 교재 준비와 정리 시험

`book_test:=true`는 모의 비전·로봇 서버(`book_test` 노드)를 함께 띄웁니다. **실물 왕복이 아닙니다.** 이름에 `test/`가 없는 액션이나 토픽을 설정하면 시작하지 않습니다.

```bash
ros2 launch assistant_manager manager.launch.py mock:=true book_test:=true

# 다른 터미널 · 첫 작업이 SUCCEEDED가 된 뒤 두 번째를 요청한다.
ros2 service call /assistant/task/submit assistant_interfaces/srv/SubmitTask \
  "{request_id: 'prepare-1', source: 'TEXT', text: '수학 공부 준비해 줘'}"
ros2 service call /assistant/task/submit assistant_interfaces/srv/SubmitTask \
  "{request_id: 'cleanup-1', source: 'TEXT', text: '공부 끝났어. 정리해 줘'}"
```

가져올 물품은 해석 결과의 `class_ids` 배열에서만 읽습니다. `detail`은 설명과 오류 사유입니다. `mock.requests`에서 품목이 없으면 빈 목록을 적지 말고 `class_ids`를 생략합니다.

실제 AI 해석은 `ros2 launch assistant_ai ai.launch.py voice:=false`를 먼저 띄우고 `hybrid:=true book_test:=true`로 시험합니다. "수학책 주세요", "펜과 지우개 주세요", "정리해 주세요"를 사용합니다. 현재 AI는 "수학 공부 준비해 줘"와 "공부 끝났어. 정리해 줘"를 `UNKNOWN`으로 해석해 선택지를 묻습니다.

- 모의 물체 위치, 목적지 상태, 책 상태와 실패 조건은 [book_test.yaml](config/book_test.yaml)에서 바꿉니다. 과목별 준비 목록, 품목 ID, 구역과 접속 이름은 [manager.yaml](config/manager.yaml)에 있습니다.
- 책 닫기는 `book_state: OPEN`으로 두고 실행해 시험합니다. 정리를 요청하면 책을 닫아 달라고 묻고, `release_seconds` 뒤 모의로 책이 닫히고 차단이 풀립니다. 답변의 `choice_id`는 `CONFIRM`입니다.

**진행 규칙**

- 가져오기와 정리 모두 출발지에서 물체를 확인한 뒤 지정된 목적지로 `TRANSFER`를 요청합니다. 여러 후보 중 사용자가 하나를 고르면 해당 물체를 다시 촬영합니다.
- 작업 관리자는 목적지의 빈자리를 확인하기 위한 `INVENTORY`를 요청하지 않습니다. `Scene.occupancy`가 `UNKNOWN`이어도 이송할 수 있습니다. 책상에 있는 물체를 찾을 때는 여전히 `INVENTORY`를 사용합니다.
- 이송 후 `VERIFY`로 배치를 확인하고 전 품목 처리와 후퇴가 끝나면 `SUCCEEDED`가 됩니다. 모의 로봇이 이미 차 있는 목적지로의 이송을 거절하는 등 작업이 실패하면 남은 품목은 시작하지 않습니다.
- 처음 옮기기 전에 원래 칸을 세션에 기록합니다. 정리는 그 세션에서 옮긴 물체 전부를 원래 칸으로 돌려놓고, 성공해야 세션을 닫습니다. 기록이 없으면 로봇을 움직이지 않고 `NO_RECORD`로 끝냅니다.
- `RETURN`("펜 정리해 주세요")은 `class_ids`의 품목만 돌려놓고 세션을 닫지 않습니다. 하나라도 가져온 기록이 없으면 아무것도 옮기지 않고 `NO_RECORD`로 끝냅니다.
- 이송 중 취소·실패하면 로봇 서버가 물체를 내려놓고 멈춘 결과를 확인한 뒤 끝냅니다. 비상·보호정지, 정지나 보유 상태 불명, 로봇 단절은 취소 중이어도 `BLOCKED`입니다.
- 로봇이 준비되지 않았으면 `server_wait_seconds`까지 기다린 뒤 `ROBOT_NOT_READY`로 끝냅니다.

## 음성으로 풀이와 판서 요청하기

채점이 끝난 뒤 "선생님, 3번 풀어 주세요"라고 하면 번호와 식을 확인받고, 풀이를 보드에 쓰면서 말로 설명합니다. 채점만으로는 시작하지 않고 답도 알려 주지 않습니다. 채점과 같이 `voice:=true`가 필요합니다.

| 순서 | `phase` · `stage` | 하는 일 | 말 |
| --- | --- | --- | --- |
| 1 | `WAITING_USER` · `CONFIRM_PROBLEM` | 이번 세션에 채점한 문제에서 찾아 확인. 다시 촬영하지 않습니다 | "3번, 2x+3=11, 맞나요?" 문장으로 된 문제는 "141쪽 13번 문제, 맞나요?" |
| 2 | `SOLVING` · `SOLVE` | `ai/solve`에 풀이와 검산 요청 | 없음 |
| 3 | `EXECUTING` · `WRITE` | 로봇에 `WRITE` 요청. **Enter 없이 바로 움직입니다** | 해설의 첫 줄(시작 안내) |
| 3-1 | `EXECUTING` · `WIPING` | **보드에 글씨가 남아 있을 때만** 지우개로 지우기 | "기존 판서를 지울게요." |
| 4 | `EXECUTING` · `WRITING` | 판서. 답을 쓰기 시작하면 해설 시작 | 해설의 나머지 |
| 5 | `EXECUTING` · `RETREATING` | 마카를 돌려놓고 HOME으로 이동 | 해설이 남았으면 계속 |

- 실제 로봇은 `SUCCEEDED`, 모의 로봇은 `PREVIEWED`로 끝납니다. 둘이 뒤바뀐 결과가 오면 `MODE_MISMATCH`로 보류합니다.
- 두 쪽에 같은 번호가 있으면 왼쪽인지 오른쪽인지 묻습니다. "왼쪽 3번 풀어 주세요"나 "142쪽 3번 풀어 주세요"처럼 말하면 묻지 않습니다.
- 쪽을 말했는데 그 쪽을 채점하지 않았으면 "142쪽은 아직 채점하지 않았어요. 먼저 채점할까요?"라고 묻습니다. 다른 쪽의 같은 번호를 대신 풀지 않습니다. 쪽 번호를 읽지 못한 채점 결과가 있으면 번호로 찾고 식을 확인받습니다.
- 번호가 없거나, 채점한 쪽에 없거나, 식이 틀렸다고 답하면 번호를 고르게 합니다. 식을 잘못 읽었으면 여기서 "다시 채점"을 고릅니다.
- **예전에 채점한 문제** — "142쪽 5번 풀어 주세요"처럼 쪽수를 말하면, 이번에 채점한 142쪽에서 먼저 찾습니다. 없으면 HMI 백엔드의 `problem/find`에 묻고 "142쪽 5번, 2x+3=11, 맞나요?"로 확인받습니다. 백엔드가 꺼져 있거나, `find_limit_seconds`(5초) 안에 답이 없거나, 저장된 문제가 없으면 먼저 채점할지 묻습니다. AI가 해석 결과의 `page`를 채우고 백엔드가 서비스를 열어야 동작합니다. 그 전에는 쪽수를 말하지 않은 요청과 똑같이 진행합니다.
- 채점한 적이 없으면 먼저 채점할지 묻습니다. 채점이 끝나면 풀이를 다시 요청해야 합니다.
- 검산하지 못한 풀이는 쓰지도 말하지도 않습니다. 쓸 수식이 없는 문제(일부 ○×)는 말로만 풀이하고 `SUCCEEDED`로 끝냅니다.
- 판서 중 취소하면 로봇이 마카를 돌려놓은 뒤 `CANCELED`가 됩니다. 마카를 든 채 멈췄으면 `BLOCKED`입니다.
- 실제 판서는 로봇 서버를 `vision`으로 켰을 때만 됩니다. **보드가 비었는지와 글씨가 잘 써졌는지는 사람이 확인합니다.** 자세한 내용은 [로봇 README](../assistant_robot/README.md)의 "보드에 판서하기"에 있습니다.

## AI 서버가 없거나 꺼질 때

- 요청할 때 서버가 없으면 `server_wait_seconds`(10초)까지 기다리고, 그 안에 켜지면 이어서 진행합니다.
- 처리 중 서버가 `server_lost_seconds`(5초) 동안 안 보이면 실패로 끝냅니다. 다시 켜진 서버는 이전 요청을 모르므로 역시 실패이며, 자동으로 다시 보내지 않습니다. 서버가 살아 있고 응답만 늦으면 계속 기다립니다.
- 꺼진 서버가 ROS 통신에서 사라지는 데 최대 10초쯤 더 걸립니다. 그래서 종료 방식에 따라 **실패까지 5~15초** 걸립니다.
- 취소는 AI 서버가 취소를 확인하거나 처리를 끝낼 때까지 `CANCELING`입니다. 그 사이 서버가 꺼지면 `CANCELED`로 끝냅니다. 현재 AI 노드의 해석·풀이는 취소를 거절하므로 처리가 끝난 뒤 `CANCELED`가 됩니다.
- 음성 서버가 없거나 재생에 실패하면 로그만 남기고 화면 답변으로 계속합니다. 음성은 질문마다 한 번만 읽고, 재생 중에 답하거나 취소하면 중단을 요청합니다.

## 화면·음성 담당이 알아 둘 규칙

- `stage`는 `INTERPRET`, `READ_PAGE`, `SELECT_INTENT`, `SELECT_PROBLEM`, `CONFIRM_PROBLEM`, `SOLVE`, `WRITE`입니다. 물품 작업은 `VIEW`, `LOCATE`, `INVENTORY`, `SELECT_ITEM`, `TRANSFER`, `VERIFY`, `RETREATING`, `CLOSE_BOOK`, `WAIT_ROBOT_READY`를 더 사용합니다. `voice_robot.launch.py`에서는 `FETCH_ITEM`·`RETURN_ITEM`으로 시작해 로봇이 알린 `OBSERVING`, `GRASPING`, `MOVING`, `PLACING`, `VERIFYING`, `RETREATING`이 나옵니다. 판서는 `WRITE`로 시작해 (지울 글씨가 있으면 `WIPING`,) `WRITING`, `RETREATING`이 나옵니다. 이때 `phase`는 `EXECUTING`입니다. 끝난 작업에는 마지막 단계가 남아 어디서 끝났는지 알 수 있습니다.
- 접수한 요청을 같은 내용으로 다시 보내면 처음 결과를 반환합니다. 거절한 요청은 기록하지 않으므로 `BUSY`가 풀린 뒤 같은 `request_id`로 다시 보낼 수 있습니다.
- `WAIT_ROBOT_READY`는 책을 닫았다는 답을 받은 뒤 차단 해제를 기다리는 상태입니다. `WAITING_USER`이지만 질문과 선택지가 비어 있고 취소할 수 있습니다.
- `current_object_id`, `completed_ids`, `unresolved_ids`에는 `math_book` 같은 품목 이름을 넣습니다. `book_7` 같은 개별 ID는 관측·동작 목표에만 씁니다.
- `retry`는 같은 문항 번호로 다시 관측합니다. 번호 자체가 틀렸다면 취소하고 새로 요청합니다.
- `BLOCKED`는 취소로 풀리지 않으며 `BUSY`를 반환합니다. 해제 절차가 정해질 때까지는 현장 확인 후 노드를 다시 시작해야 합니다.
- 요청 기록과 세션은 메모리에만 있습니다. **노드를 다시 시작하면 사라지고**, 이전 요청을 재전송하면 새 작업이 됩니다.

**[인터페이스 정의 v0.10](../../docs/ros2_interfaces.md)에 반영한 기존 코드**

| 코드 | 의미 |
| --- | --- |
| `INVALID_REQUEST` | `request_id`나 요청문이 비어 있음 |
| `ALREADY_FINISHED` | 이미 끝난 작업을 취소하려 함 |
| `MODE_MISMATCH` | 미리보기에서 `PREVIEW_ONLY`가 아닌 성공 결과가 오거나, 실제 판서에서 `PREVIEW_ONLY`가 옴. `BLOCKED`로 보류 |
| `NOT_IMPLEMENTED` | 연결되지 않은 기능. AI 풀이 모듈이 이미 사용 중 |
| `SERVER_UNAVAILABLE` | 기다려도 액션 서버가 나타나지 않음 |
| `SERVER_LOST` | 처리 중이던 액션 서버가 사라지거나 다시 시작됨 |
| `GOAL_REJECTED` | 액션 서버가 요청을 거절함 |
| `ACTION_FAILED` | 액션이 사유 코드 없이 비정상 종료되거나 통신 오류가 남 |
| `SCAN_FAILED` | 페이지를 촬영하지 못했거나, 촬영한 사진을 알려 오지 않음 |
| `SPEAK_FAILED` | 물러나 달라는 안내를 끝까지 말하지 못해 촬영하지 않음 |
| `ROBOT_LOST` | 동작 목표를 보낸 뒤 결과를 알 수 없거나 로봇 상태가 끊김. `BLOCKED`로 보류 |

**물품 작업에서 작업 관리자가 만드는 코드** (04단계 [요청서](../../docs/planning/PM/04_교재_준비_정리_및_로봇_비전_연동_개발_요청서.md))

| 코드 | 의미 |
| --- | --- |
| `INVALID_ITEMS` | 품목이 비었거나 등록되지 않음. 동작 전에 전체를 거절 |
| `NO_RECORD` | 이 세션에서 옮긴 물품이 없음. 실제 로봇 연동에서는 책처럼 돌려놓기를 지원하지 않는 품목에만 나옴 |
| `ROBOT_NOT_READY` | 기다려도 로봇이 새 동작을 받을 수 없음 |
| `STALE_OBSERVATION` · `INVALID_DEPTH` · `TF_UNAVAILABLE` | 이번 요청의 새 관측이 아님 · 좌표가 유효하지 않음 · 카메라 프레임 누락 |
| `ZONE_UNKNOWN` | 물체의 출발 칸을 특정할 수 없음 |
| `BOOK_STATE_UNKNOWN` · `VERIFY_FAILED` | 책이 닫혔는지 모름 · 옮긴 위치를 확인하지 못함 |
| `STOP_UNCONFIRMED` · `GRIP_UNCERTAIN` · `SAFETY_STOP` | 정지 미확인 · 보유 상태 불명 · 비상·보호정지. 모두 `BLOCKED` |

로봇 서버가 보내는 `OPERATOR_STOPPED`(작업자가 확인을 거절), `RETURN_MODE_MISMATCH`(가져온 제어 방식과 다름), `MOTION_INHIBITED`(재시작 차단)는 그대로 표시하고 `FAILED`로 끝냅니다.

설계에 있는 `NOT_FOUND`는 없는 작업의 취소, 이해하지 못한 요청에도 사용합니다.

## 코드와 시험

| 파일 | 역할 |
| --- | --- |
| [manager_node.py](assistant_manager/manager_node.py) | 서비스, 상태 토픽, 타이머 |
| [task_logic.py](assistant_manager/task_logic.py) | 접수·질문·취소와 단계 전환 규칙 |
| [worker.py](assistant_manager/worker.py) | 하위 단계 결과 형식, 모의 실행기, 단계별 실행기 묶음 |
| [action_worker.py](assistant_manager/action_worker.py) | 액션 목표 추적, 서버 대기와 취소, AI 호출과 질문 읽기 |
| [item_flow.py](assistant_manager/item_flow.py) | 준비·가져오기·정리 순서와 세션의 원래 칸 기록 |
| [delivery_flow.py](assistant_manager/delivery_flow.py) | 로봇이 스스로 찾아 옮길 때의 순서와 위치 기록 |
| [items.py](assistant_manager/items.py) | 품목 목록 변환, 관측과 파지 기준점 검사 |
| [grade_flow.py](assistant_manager/grade_flow.py) | 채점의 안내, 촬영, 채점 순서 |
| [solve_flow.py](assistant_manager/solve_flow.py) | 채점한 문제 가운데 풀 문제 찾기와 확인 질문 |
| [find_worker.py](assistant_manager/find_worker.py) | 예전에 채점한 문제를 HMI 백엔드에 묻기 |
| [scan_worker.py](assistant_manager/scan_worker.py) | 페이지 촬영 요청, 결과와 사진 묶음 이름 받기 |
| [robot_worker.py](assistant_manager/robot_worker.py) | 관측·동작 액션 요청, 로봇 상태 감시, 정지·보유 판정 |
| [book_test_node.py](assistant_manager/book_test_node.py) | 시험용 모의 비전·로봇 서버 |
| [question.py](assistant_manager/question.py) | 질문, 실패와 채점 안내 문장, 선택지 문구 |

```bash
colcon test --packages-select assistant_manager --event-handlers console_direct+
colcon test-result --test-result-base build/assistant_manager --verbose
```

통신 시험은 실제 로봇과 섞이지 않도록 이 PC 전용의 별도 도메인을 사용합니다. AI 연동 시험은 실제 `ai_node`와 시험용 액션 서버를 쓰며 마이크, GPU, 로봇, API 키가 필요 없습니다.

## 다음 단계에서 연결할 곳

실행기는 `describe(kind)`, `start(step_id, kind, state, finish, request=None)`, `cancel(step_id)`를 가집니다. 단계가 끝나면 `finish(step_id, Outcome)`을 부르고, 로봇이 멈춘 것을 확인하지 못했으면 `stopped=False`로 전달합니다. 새 실행기는 `manager_node.py`의 `make_worker()`에서 단계별로 바꿔 넣습니다.

- **관측(`observe`)**: `Observe(READ_PAGE)`의 `result.scene`에서 `observation_id`, `page`, `problems`를 `Outcome.data`에 넣습니다. 문항 원본은 이미 풀이까지 그대로 전달됩니다. 촬영 자세 이동(`VIEW`)이 먼저 필요합니다.

**모델과 실기 계약이 확정되면 바꿀 곳**

| 결정 | 바꿀 위치 |
| --- | --- |
| 과목별 준비 목록, 품목 ID, 구역과 목적지 | `manager.yaml`의 `subjects`, `items`, `area_zones`, `desk_zone`, `retreat_zone`. `pen`과 `mechanical_pencil`이 같은 물건이면 `pen.ai_ids`에 추가 |
| 의도 이름과 명령 문장 | `task_logic.py`의 `intents`, `manager.yaml`의 `mock.requests` |
| 실제 로봇 동작 | `assistant_robot`의 `real_runner.py`와 `scripts/`. 작업 관리자는 바꾸지 않는다 |
| 책 반납 지원 | `manager.yaml`의 `return_items`와 로봇 서버의 지원 품목 |
| 그리퍼 상태와 현장 확인이 필요한 코드 | `robot_worker.py`의 `EMPTY_GRIPS`, `UNSAFE_CODES`, `judge_motion()` |

미구현 범위는 풀이만을 위한 촬영, 판서 결과의 카메라 확인, 지우기, 학생 전환, 재시작 후 복구입니다.
