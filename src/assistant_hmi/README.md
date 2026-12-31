# Doorain HMI

학습 비서 로봇의 학생 웹, 관리자 PC 앱, 백엔드, 학습 기록 DB다. 로그인 화면에서는 ‘두레인 선생님’, 그 밖에서는 `Doorain`이라는 이름을 쓴다.

**옵션 없이 켜면 실제 로봇의 팀 통신에 연결한다.** 로봇 서버까지 켜져 있으면 학생의 요청으로 실제 로봇이 움직인다. 로봇 없이 볼 때는 `--mock`을 붙인다.

| `run_server.sh` | 작업 관리자 | 통신 | 기록과 화면 |
| --- | --- | --- | --- |
| 옵션 없음 | 실제 로봇을 쓰는 [팀의 작업 관리자](../assistant_manager/README.md) | 도메인 50, 같은 네트워크의 다른 PC 포함 | `REAL`. 모의 안내, 시험 도구, 모의 기록이 나오지 않는다. |
| `--mock` | `mock_manager.py`가 준비·채점·힌트·풀이·정리의 전체 흐름을 흉내 낸다. | 쓰지 않음 | `MOCK` |
| `--test` | 이 PC에서 모의로 켠 팀의 작업 관리자 | 도메인 52, 이 PC 안 | `MOCK` |

실력 화면을 시연하려고 넣은 데모 기록(`demo_data.py`)은 실제에서도 보인다. 통신하는 값의 이름은 [인터페이스 정의](../../docs/ros2_interfaces.md) v0.9를, 취소·정지 구분과 `BLOCKED` 안내는 [5차 화면 설계](../../docs/planning/학습비서_화면_설계.md)를 따른다.

## 실행 (저장소 루트에서)

처음 한 번은 `.env`에 `NEO4J_PASSWORD`를 8자 이상으로 정하고 가상환경을 만든다.

```bash
python3 -m venv --system-site-packages .venv
.venv/bin/pip install -r src/assistant_hmi/requirements.txt
```

DB를 켠 뒤 백엔드와 관리자 앱을 각각 다른 터미널에서 실행한다. 백엔드는 Ctrl+C로 끈다.

```bash
docker compose --env-file .env -f src/assistant_hmi/docker-compose.yml up -d
./src/assistant_hmi/run_server.sh          # 로봇 없이 볼 때는 --mock
./src/assistant_hmi/run_operator.sh
```

| 화면 | 주소 |
| --- | --- |
| 학생 웹 | http://localhost:8000 |
| API 점검 | http://localhost:8000/docs |
| Neo4j | http://localhost:7474 (사용자 `neo4j`) |

DB를 끌 때는 첫 명령의 `up -d`를 `stop`으로 바꾼다. `down -v`는 저장한 데이터를 모두 지운다.

시험은 DB를 켜고 실행한다. 자신이 만든 데이터만 지운다. 작업 관리자 연결 시험은 `source install/setup.bash`를 먼저 적용해야 돌고, 아니면 건너뛴다.

```bash
set -a; source .env; set +a
(cd src/assistant_hmi && ../../.venv/bin/python -m pytest -q test)
```

## 팀의 작업 관리자와 연결

백엔드와 `run_manager.sh`는 [Cyclone DDS](../../docs/cyclonedds.md)를 사용한다. 각 ROS 실행 환경에 `ros-jazzy-rmw-cyclonedds-cpp`가 필요하다. 한 PC에서 함께 실행할 AI 노드와 ROS CLI도 `rmw_cyclonedds_cpp`와 같은 도메인·탐색 범위로 맞춘다.

처음 한 번, 그리고 팀의 메시지 정의가 바뀔 때마다 빌드한다.

```bash
source /opt/ros/jazzy/setup.bash
colcon build --symlink-install --packages-up-to assistant_manager
```

**실제 로봇으로 켤 때**는 PM이 `voice_robot.launch.py`로 작업 관리자를, 로봇 담당이 로봇 서버를 켜고, 우리는 백엔드만 옵션 없이 켠다. 어느 것을 먼저 켜도 된다.

| 요청 | 지금 되는지 |
| --- | --- |
| 가져오기, 펜과 지우개 정리 | 실제 로봇까지 이어진다. 실물로는 아직 확인하지 않았다. |
| 책 정리, 풀이, 채점, 힌트 | 작업 관리자에 아직 없어 “아직 할 수 없는 일이에요”가 나온다. |

- 관리자 앱의 로봇 조작은 두산 드라이버가 보이면 열린다. 자동 작업 중의 긴급 정지는 작업 취소만 요청하고 ‘정지 요청 실패’로 알리므로 **현장의 비상정지 버튼을 누른다.**
- 백엔드를 다시 켜면 하던 작업을 이어 간다. 작업 관리자가 다시 켜지면 하던 작업은 결과를 모르는 실패(`MANAGER_LOST`)로 남긴다.
- 상태가 3초 동안 오지 않으면 연결이 끊긴 것으로 보고 새 요청을 막는다.

**로봇 없이 통신만 시험할 때**는 두 터미널을 이렇게 켠다. 풀이는 미리보기까지, 물건은 모의 로봇으로 끝까지 된다.

```bash
./src/assistant_hmi/run_manager.sh             # AI 노드와 함께 쓰면 hybrid:=true
./src/assistant_hmi/run_server.sh --test

# 물건 가져오기와 정리까지 볼 때
./src/assistant_hmi/run_manager.sh mock:=true book_test:=true
./src/assistant_hmi/run_server.sh --book-test
```

모의에서는 “3번 문제 풀이를 써 줘”, “이 문제 풀어 줘”, “4번 문제 풀이를 써 줘”(검산 실패)처럼 `manager.yaml`과 똑같은 문장만 알아듣는다.

### Cyclone DDS로 여러 PC 연결

실제 실행은 도메인 50과 `SUBNET`이라 다른 PC와 바로 통신한다. 별도 Discovery Server는 필요 없고, 터미널의 `ROS_STATIC_PEERS`와 `CYCLONEDDS_URI`를 유지한다.

장비 없이 여러 PC에서 시험하려면 AI와 PM의 터미널도 모두 `52`·`SUBNET`으로 맞추고 양쪽에 `--network`를 붙인다.

```bash
./src/assistant_hmi/run_server.sh --test --network
./src/assistant_hmi/run_manager.sh --network hybrid:=true    # PM이 작업 관리자를 켜지 않은 경우만
```

이 설정은 ROS 탐색 범위만 바꾼다. 웹 서버와 Neo4j는 이 PC에서만 접속된다.

### 로그인한 학생 알리기

`--ros`를 붙이면 로그인한 학생이 바뀔 때 `/assistant/hmi/active_student`(`std_msgs/String`)로 학생 번호를, 로그아웃하면 빈 문자열을 보낸다. 통신 설정은 RELIABLE, TRANSIENT_LOCAL, depth 1이다. 작업 관리자가 받아서 이전 학생의 채점 결과와 힌트를 지우는 것은 시연 후에 연동한다.

## 학습 흐름

| 학생의 말 | 하는 일 |
| --- | --- |
| “수학책 주세요”, “펜과 지우개 주세요” | 말한 물건만 가져온다(`FETCH`). |
| “정리해 주세요” | 이 세션에서 가져온 물건을 모두 정리하고 세션을 끝낸다(`CLEANUP`). |
| “펜 정리해 주세요” | 말한 물건만 정리한다(`RETURN`). 세션은 이어진다. |
| “다 풀었어요” | 페이지를 촬영·채점해 문항별 새 시도로 저장한다. 두 번 촬영해도 못 읽으면 저장하지 않는다. |
| “3번 힌트 주세요” | 채점할 때 받아 둔 힌트를 문항마다 한 번 알려 준다. 채점 전이면 먼저 채점할지 묻는다. |
| “3번 풀어 주세요” | 번호와 식이 맞는지 확인받은 뒤 풀이를 보여 준다. |

- 물건은 작업 관리자가 완료, 진행 중, 미확인으로 알려 온 것만 보인다. 요청한 물건의 전체 목록은 오지 않아 다음 물건은 차례가 되면 나온다.
- 오류는 로봇, 카메라, AI, 물건으로 나눠 안내한다. 로봇이 멈춘 `BLOCKED`는 다른 오류보다 먼저 알린다(`messages.py`).
- 공부 화면의 대화에는 학생의 말과 Doorain의 답만, 관리자 앱에는 시각·단계·코드까지 나온다. 세션이 바뀌면 비우고, 힌트 내용은 관리자에게 보이지 않는다(`chat.py`).
- 음성으로 말하는 동안에는 학생 웹 아래에 점으로 된 뇌가 떠서 듣는 중·받아쓰는 중·전하는 중을 알린다. AI의 `/assistant/input/state`를 따르며, 시험 도구의 ‘음성으로 말한 것처럼 보내기’로도 볼 수 있다(`web/voice.js`).
- 힌트는 요청한 뒤에, 정답은 검산을 통과한 풀이에서만 보여 준다.
- 음성 요청은 작업 관리자로 바로 간다. 처음 보는 작업은 지금 로그인한 학생의 요청으로 기록한다.
- 작업 관리자는 학생을 모르므로 저장할 세션 번호는 백엔드가 학생별로 계산한다. 새 학생은 먼저 채점을 받아야 한다.
- 같은 문제는 쪽수와 번호로 찾는다. 쪽수가 없으면 같은 세션의 번호와 내용으로 찾는다(`textbook.py`).
- DB가 꺼지면 저장만 다시 시도한다. 저장하기 전에 백엔드까지 끄면 그 기록은 사라진다.

## 화면

**학생 웹**은 `공부`, `실력`, `기록` 세 화면이다. `web/`의 파일을 고치고 새로고침하면 바로 반영된다. 폰(360px)부터 PC까지 쓰며, 색과 크기의 기준은 `style.css` 맨 위에 있다. 모의 실행에서는 아래에 상황 고르기, 음성 흉내, 시험용 문제가 나온다. 표지 그림은 `design/cover_source/make_cover.py`로 다시 만든다.

**학생 계정**은 이름, 아이디, 네 글자 이상의 비밀번호로 만든다. 5번 틀리면 ‘아이디/비밀번호 찾기’를 안내하고, 관리자가 앱의 `학생 계정`에서 임시 비밀번호를 만들어 준다. 이름과 비밀번호는 오른쪽 위의 이름을 눌러 바꾼다. 백엔드를 다시 켜면 다시 로그인한다.

**관리자 앱**은 운영 현황, 카메라, 로봇 동작, 로봇 조작, 작업 이력, 학생 계정을 보여 준다. 맨 위에 지금 상황과 할 일을 적고, 확인이 필요하면 노란색, 이상이면 빨간색을 켠다. 백엔드와 같은 PC에서 켠다.

**카메라**는 왼쪽에 RGB 영상, 오른쪽에 포인트클라우드와 로봇을 보여 준다. RViz 대신 쓰며 보기만 한다(`operator_camera.py`, `cloud.py`).

- 모드 2가 돌면 잡을 곳 후보를 거르고 길을 찾는 과정도 나온다(`plan_trace.py`). 로봇이 움직이거나, 다음 물건으로 넘어가거나, 20초가 지나면 지운다. 지난 실행에는 이 과정이 남지 않는다.
- 위에서 지난 실행을 고르면 그때의 사진, 점, 움직임을 다시 본다. 로봇이 옮긴 물건의 점은 원래 자리에서 뺀다.
- `--mock`이 아니면 카메라의 지금 영상과 깊이를 받는다. 토픽은 `config/ros.yaml`에 있고, 화면이 열려 있는 동안만 받는다.

**로봇 동작**은 토크, 힘, 관절, 그리퍼, 계획한 길과의 차이를 실시간으로 보고, 기간과 데이터 이름으로 지난 값을 찾는다(`motion.py`, `motion_log.py`). 표의 줄을 두 번 누르면 카메라 화면에서 그 순간을 연다.

- 값은 모드 2의 `src/assistant_grasp/records`에서 읽는다. 모드 1이나 다른 PC의 로봇은 관절 각도만 보이고 토크와 단계는 없다.

**학생 웹의 로봇·카메라 버튼**은 드라이버와 D435i를 켜고 끈다(`devices.py`, `run_device.sh`). 로봇을 움직이지는 않는다.

- 같은 줄 왼쪽의 음성 레이블은 음성 노드의 `/assistant/input/state`를 따른다. 지금 “선생님” 하고 부르면 알아듣는지 보여 준다. 음성 노드가 꺼졌거나 로봇이 말하는 동안(마이크가 꺼진다)은 ‘불가’다(`web/voice.js`).
- 버튼은 `--mock`에서는 잠기고, 장비를 연결한 PC에서 백엔드를 켜야 한다. 도메인은 백엔드와 같다.
- 작업 중이거나 로봇이 움직이면 끌 수 없다. 다른 터미널에서 켠 장비는 켠 곳에서 끈다.
- 백엔드를 꺼도 장비는 켜진 채로 있고, 다시 켜면 버튼으로 끌 수 있다. 켜지지 않으면 `run/robot.log`나 `run/camera.log`를 본다.

## 로봇 조작

조그(X~RZ, J1~J6), 홈 이동, 그리퍼, 직접교시, 긴급 정지를 한다. `--mock`은 가짜 로봇을, 옵션 없이 켜면 **실제 로봇을 움직인다. 실물로는 아직 확인하지 않았다.** 규칙은 `manual.py`, 실제 로봇과의 통신은 `real_robot.py`, 속도는 `config/manual.yaml`에 있다.

- 버튼을 누르고 있는 동안만 움직이고, 신호가 0.4초 끊기면 멈춘다. 속도는 10mm/초와 30mm/초 두 가지다.
- 자동 작업과 수동 모드는 동시에 쓸 수 없다. 직접교시 중에는 이동 버튼과 그리퍼가 잠긴다.
- 작업 중에 멈추면 정지 해제 → 운영 현황의 복구 실행을 거친다. 작업이 없을 때는 수동 모드를 켜고 해제한다. 해제해도 로봇은 움직이지 않는다. **현장의 비상정지 버튼을 대신하지 않는다.**
- 복구는 버튼 한 번으로 그리퍼 열기 → 열림 확인 → 홈 복귀를 하고, 멈춘 작업은 실패로 남긴다. 취소로는 풀리지 않는다. 지금은 `--mock`에서만 되고, 실제에서는 작업 관리자의 `/assistant/task/recover`가 생길 때까지 ‘복구 서비스 미연결’로 잠긴다(`recovery.py`).
- 홈 이동은 팔이 낮으면 홈의 높이까지만 수직으로 올린 뒤 홈으로 간다.

### 실제 로봇

잠겨 있으면 화면에 이유가 나온다(드라이버가 안 보임, 두산 메시지 없음, 다른 프로그램이 쓰는 중, 서보 꺼짐, TCP 이름이 다름). 로봇 서버는 꺼져 있어도 된다.

- 두산 조그는 정지를 받을 때까지 움직이므로 쓰지 않는다. 최대 3초 길이의 이동을 이어 보내므로 3초마다 잠깐 멈칫하고, 백엔드가 갑자기 꺼져도 그 안에 선다.
- 켜져 있는 동안 로봇 담당의 프로그램과 같은 잠금(`build/pen_real.lock`)을 잡는다. **같은 PC의 같은 폴더에서 켠 프로그램만 막는다.** 다른 PC에서 로봇 서버를 켰으면 자동 작업이 시작될 때 수동 모드가 꺼지는 것이 전부이므로 함께 쓰지 않는다.
- 그리퍼는 로봇 담당의 `scripts/gripper.py`가 움직인다. 로봇과 랜선으로 연결된 PC에서 백엔드를 켰을 때만 된다.
- 팔꿈치부터 손끝까지 높이 50mm 아래로는 내려가지 않는다. 책꽂이, 보드, 카메라와의 충돌은 확인하지 않는다.
- 안전 정지와 비상정지는 여기서 풀지 않는다. 펜던트에서 푼다.
- 처음에는 비상정지 버튼을 잡고 `천천히`로 Z+ → 손 떼기 → J1 → 긴급 정지 → 홈 → 그리퍼 → 직접교시 순서로 확인한다.

## 실력 분석

학생 웹의 ‘실력’에 개념마다 이해도와 관계도를 보여 준다. 값은 모두 `config/analysis.yaml`에 있다.

```text
문제 하나의 무게 = 관련 점수 × 난이도 × 날짜
약한 정도 = 틀린 문제의 무게 합 ÷ 푼 문제 전체의 무게 합
이해도 = 100 × (1 - 약한 정도)      100이 가장 높다
```

| 값 | 기준 |
| --- | --- |
| 관련 점수 | 대표 개념(`concept_ids`의 첫 번째) 5, 대표가 아닌 틀린 원인(`cause_concept_ids`) 3, 나머지 2. 원인을 모르면 대표 개념에서 틀린 것으로 본다. |
| 난이도 | 맞히면 하 0.8 · 중 1 · 상 1.2, 틀리면 하 1.2 · 중 1 · 상 0.8. 모르면 중으로 본다. **팀 메시지에 아직 칸이 없어 지금은 모두 중이다.** |
| 날짜 | 마지막으로 공부한 날보다 하루 전일수록 0.02씩 줄고 0.4 아래로는 줄지 않는다. 쉬기만 해서는 이해도가 바뀌지 않는다. |
| 이어진 개념 | 관계도에서 한 칸 떨어진 개념이 더 약하면 그 차이의 30%만큼 낮춘다. 선후, 헷갈림, 같은 원리만 센다. |

| 판정 | 화면의 이름 | 이해도 |
| --- | --- | --- |
| `WEAK` | 지금 키울 개념 | 0~50 |
| `PRACTICE` | 거의 다 왔어요 | 51~70 |
| `GOOD` | 잘하고 있어요 | 71~89 |
| `MASTERED` | 내 것이 됐어요 | 90~100이고 5문제 이상, 이틀 이상에 걸쳐 맞힘 |
| `SUSPECT` | 확인해 볼 개념 | 3문제 미만인데 이어진 개념이 약하거나 2문제를 풀어 절반 이상 틀림 |
| `MORE` | 더 풀어 보기 | 3문제 미만 |

- 화면의 오답률은 **그 개념 때문에 틀린 문제** ÷ 그 개념이 나온 문제다. 다른 개념에서 막힌 문제는 넣지 않아서 이해도와 합쳐도 100이 되지 않는다.
- ‘N문제만 더 맞히면’은 그 개념이 대표인 보통 문제를 맞힌다고 보고 계산한다. 5문제가 넘으면 보이지 않는다.
- 문제마다 도움 없이 낸 마지막 답만 쓴다. 힌트나 풀이를 받으면 `retry_days`(3)일 뒤에 푼 답부터 다시 센다.
- 빈칸과 확인 필요는 세지 않고, 모의 실행과 실기의 기록은 섞지 않는다.

### 개념 그래프

원본은 `config/concepts.yaml`이고 백엔드를 켤 때 DB에 반영된다. 관계는 `PREREQUISITE_OF`(선후), `OPPOSITE_OF`(반대), `CONFUSED_WITH`(헷갈림), `SAME_PRINCIPLE`(같은 원리), `USED_WITH`(함께 씀)이며 `reason`은 학생에게 보여 줄 설명이다. 일반적인 중1-1 구성으로 만든 초안이라 교재와 대조해야 한다. 끝나면 `reviewed`를 `true`로 바꾼다.

### 데모 기록과 시험용 문제

화면을 보여 줄 때 쓰는 가짜 기록(2026-10-28~12-27, 약 200문제)은 `config/demo.yaml`에 있다. 지워도 실제 기록은 남는다. 모의 교재가 12쪽이라 데모에는 12쪽을 쓰지 않는다.

```bash
set -a; source .env; set +a
(cd src/assistant_hmi && ../../.venv/bin/python -m assistant_hmi.demo_data 로그인아이디)            # 넣기
(cd src/assistant_hmi && ../../.venv/bin/python -m assistant_hmi.demo_data 로그인아이디 --remove)   # 지우기
```

`config/problems.yaml`의 문제는 교재 없이 저장과 분석을 시험할 때 쓴다. `grading.py`가 AI 없이 채점한다.

## 저장 구조

```text
(Student)-[:STARTED]->(StudySession)-[:HAS_TASK]->(Task)-[:HAS_EVENT]->(TaskEvent)
                                                  (Task)-[:HAS_RESULT]->(Result)
                                                  (Task)-[:ABOUT]->(Problem)
(StudySession)-[:HAS_ATTEMPT]->(Attempt)
(StudySession)-[:HAS_PROBLEM]->(Problem)
(Student)-[:SUBMITTED]->(Attempt)-[:ON]->(Problem)-[:TESTS]->(Concept)
(Attempt)-[:HAS_HINT]->(Hint)      (Attempt)-[:CAUSED_BY]->(Concept)
(Student)-[:VIEWED_SOLUTION]->(Problem)
(Curriculum)-[:HAS_UNIT]->(Unit)-[:HAS_CONCEPT]->(Concept)-[관계 5종]-(Concept)
```

`Task`는 요청 한 건이고 `mode`로 실기와 모의 실행을 구분한다. `Problem`은 교재에서 읽은 문제와 시험용 문제다. 검산을 통과한 해설과 답만 저장한다.

## 코드 안내

| 파일 (`assistant_hmi/`) | 맡은 일 |
| --- | --- |
| `server.py`, `operator_api.py` | 학생용 창구, 관리자용 창구 |
| `schemas.py`, `replies.py` | 요청 형식, 함께 쓰는 응답 |
| `chat.py` | 이번 세션의 대화와 진행을 시간순으로 모으기 |
| `recovery.py` | 멈춘 작업의 복구 조건과 진행 |
| `messages.py` | 상태를 화면에 보일 말, 물건별 진행, 오류의 원인으로 바꾸기 |
| `service.py` | 작업 상태를 화면에 알리고 기록을 저장하는 흐름 |
| `mock_manager.py`, `ros_manager.py`, `ros_node.py` | 가짜 작업 관리자, 팀 작업 관리자 연결, ROS 2 통신 범위 |
| `records.py`, `textbook.py`, `accounts.py` | 학습 기록, 교재 문제와 채점 결과, 계정 |
| `concept_graph.py`, `analysis.py` | 개념 그래프, 이해도 계산과 판정 |
| `manual.py`, `real_robot.py`, `mock_robot.py`, `arm.py` | 수동 조작 규칙, 실제 로봇, 가짜 로봇, 팔 계산 |
| `sim_robot.py`, `sim_scene.py`, `gazebo.py` | Gazebo의 동작, 배치, 그리기 |
| `operator_*.py` | 관리자 앱의 창, 화면, 통신, 부품 |
