# 학습 비서 로봇 ROS 2 통신 설계

**v0.1 · 2026-12-24 · 팀 협의용 초안 · ROS 2 Jazzy**

학습 준비, 문제 풀이 판서, 학습 종료를 하나의 작업 관리자(`task_manager`)가 조율한다. **HMI는 요청을 보내고 상태를 표시한다. AI는 관측과 해설을 반환한다. 로봇 제어부만 장비를 움직인다.** 화면을 바꾸거나 음성 입력을 다른 프로세스로 옮겨도 작업·인식·제어 인터페이스는 유지한다.

이 문서의 `/assistant/*`는 새로 제안하는 이름이다. 기존 브링업과 강의 예제는 변경하지 않는다. 필드와 자료형은 [인터페이스 정의 초안](ros2_interfaces.md)에 모았다.

## 1. 통신 구조와 담당

```mermaid
flowchart LR
  U["호출어·STT / 임시 입력기"] -->|submit · answer · cancel| M["작업 관리자"]
  M -->|interpret · observe · solve| A["AI / 비전·의도·풀이"]
  M -->|execute| R["로봇 제어 / M0609·RG2"]
  C["D435 / RGB·정렬 깊이·내부 파라미터"] --> A
  R -->|장비 명령| D["기존 두산·OnRobot 드라이버"]
  D -->|상태·관절값| R
  A -->|인식 상태·결과| M
  R -->|장비 상태·결과| M
  M -->|task/state| H["임시 HMI"]
  A -->|ai/state · scene · preview| H
  R -->|robot/state| H
  U -->|input/state| H
```

| 논리 노드 | 담당 제안 | 소유하는 판단 |
| --- | --- | --- |
| `task_manager` | PM · 제어 보조 | 요청 중복 방지, 작업 단계, 질문과 답변 연결, 보관 위치 기록, 결과 검증, 취소 전파 |
| `robot_controller` | 로봇 제어 | 장비 상태 수집, 관측 자세, 시각별 좌표 변환, 경로 및 동작 가능 여부, 파지·배치·판서 |
| `ai_worker` | AI | 의도 분석, 물체와 위치 인식, 문항 판독, 해설·검산, 작업 후 영상 확인 |
| `input_adapter` · `hmi` | HMI 임시 분담 | 호출어와 음성 전사, 텍스트 입력, 문항 선택, 확인·취소 요청, 상태 표시 |

노드는 책임 구분이다. 처음에는 AI 기능을 같은 프로세스에서 제공해도 된다. HMI가 준비되기 전에는 텍스트 입력기가 같은 서비스를 사용한다. UI 위젯 이름, 버튼 좌표, 특정 음성 모델은 공통 규격에 넣지 않는다.

## 2. 팀 공통 통신표

이름은 기본 네임스페이스를 포함한 전체 경로다. 구현은 `assistant` 네임스페이스 아래 상대 이름을 사용하고 launch와 YAML에서 설정을 공유한다. 아래 타입은 모두 제안 패키지 `assistant_interfaces` 기준이다. 예를 들어 `RobotState`는 `assistant_interfaces/msg/RobotState`다.

### 상태 토픽

| 토픽 | 타입 | 발행 → 구독 | 언제 무엇을 보내나 |
| --- | --- | --- | --- |
| **`/assistant/task/state`** | TaskState | 작업 관리자 → HMI·입력 | 접수·단계 변경·확인 대기·종료 시 작업 전체 상태, 진행 품목, 질문, 풀이, 실패 사유 |
| **`/assistant/robot/state`** | RobotState | 로봇 제어 → 작업 관리자·HMI | 연결과 동작 상태, 보호 정지, 그리퍼 상태, 보유 물체와 동작 가능 여부 |
| **`/assistant/ai/state`** | AiState | AI → 작업 관리자·HMI | 카메라·모델 준비 여부, 인식 단계, 현재 대상, 결과 요약, 실패 사유 |
| `/assistant/ai/scene` | Scene | AI → HMI·진단 도구 | 관측 완료 시 대상 후보, 위치 유효성, 인식 점수, 교재·판서 공간 상태 |
| `/assistant/ai/problem_preview` | ProblemPreview | AI → HMI | 문항 선택에 필요한 후보별 부분 이미지. 화면 기능에 따라 생략 가능 |
| `/assistant/input/state` | InputState | 입력 어댑터 → HMI | 호출어 대기·듣는 중·전사 중·입력 오류. 음성 UI가 없으면 생략 가능 |

**처음 연결할 토픽은 굵게 표시한 세 개다.** HMI의 전체 진행 문구와 완료 판정은 `task/state`를 따른다. AI가 인식을 마쳐도 팔은 아직 움직이는 중일 수 있다. `ai/scene`은 화면과 디버깅용이다. 작업 관리자는 요청했던 액션의 결과만 다음 동작에 사용한다.

### 짧은 요청과 응답

| 서비스 | 타입 | 호출 → 제공 | 요청과 응답 |
| --- | --- | --- | --- |
| `/assistant/task/submit` | SubmitTask | 입력 → 작업 관리자 | 요청 ID, 입력 경로, 확정된 발화 또는 텍스트 → 접수 여부, 작업 ID, 사유 |
| `/assistant/task/answer` | AnswerPrompt | 입력 → 작업 관리자 | 작업 ID, 질문 ID, 선택 ID → 현재 질문에 반영했는지와 사유 |
| `/assistant/task/cancel` | CancelTask | 입력 → 작업 관리자 | 작업 ID → 취소를 접수했는지와 사유 |

응답은 접수 결과다. 실제 완료는 같은 `task_id`의 `task/state`에서 확인한다. 호출어만 들렸을 때와 전사 중간 결과에는 `submit`을 호출하지 않는다. 클릭과 음성은 같은 요청 경로를 쓰며, 질문 중 “3번이야”는 현재 선택지의 문항 번호와 유일하게 일치할 때만 `answer`로 보낸다. 모호하면 화면이나 음성으로 다시 묻는다.

### 진행 상황과 취소가 필요한 작업

각 액션의 클라이언트는 작업 관리자다. 서버는 피드백과 최종 결과를 해당 목표에 돌려준다. ROS 2가 만드는 내부 피드백·취소 채널은 별도 토픽으로 만들지 않는다.

| 액션 | 타입 · 서버 | 목표 → 피드백 → 결과 |
| --- | --- | --- |
| `/assistant/ai/interpret` | InterpretRequest · AI | 최종 요청문 → 해석 중 → PREPARE / SOLVE / CLEANUP, 과목, 문항 번호 또는 확인용 선택지 |
| `/assistant/ai/observe` | Observe · AI | 구역·찾을 대상·관측 목적 → 촬영·검출·판독 → 시각이 있는 Scene과 후보 목록 |
| `/assistant/ai/solve` | SolveProblem · AI | 확정 문항과 판독문 → 해설 생성·검산 → 설명, 답, 판서용 줄 목록, 검산 상태 |
| `/assistant/robot/execute` | ExecuteMotion · 로봇 제어 | 관측 자세 이동·물체 이송·판서·후퇴 중 한 동작 → 접근·파지·이송 등 → 동작 결과와 물체 보유 상태 |

## 3. 실제 요청이 흐르는 순서

### 준비 · “수학 공부 준비해 줘”

1. 입력기가 `submit(request_id=req-01, text="수학 공부 준비해 줘")`를 보내고 `task_id=t-01`을 받는다. 작업 관리자가 `interpret` 결과로 `PREPARE, math`를 얻는다.
2. 작업 관리자가 `execute(VIEW, bookshelf)` 완료를 기다린 후 `observe(LOCATE, bookshelf, [math_book])`를 요청한다. 현재 통합 URDF는 손목 장착을 기준으로 한다. 관측 자세에 이미 도달해 정지한 경우 이동을 생략할 수 있다.
3. 예를 들어 수학책이 `shelf_03`에 있으면 이동 전에 물체 ID와 원래 칸을 학습 세션에 기록한다. 후보가 여러 권이면 질문을 발행하고 선택 후 다시 확인한다. 목적지가 비어 있는지도 확인한다. 목적지 확인 때문에 시점을 바꿨다면 다시 출발 구역을 촬영해 파지 후보를 갱신한다.
4. `execute(TRANSFER, book_7, desk_book)`에 검증할 파지 후보와 관측 ID를 전달한다. 로봇이 배치한 뒤 `observe(VERIFY, desk_book, [math_book])`로 확인한다. 같은 절차로 샤프와 지우개를 옮긴다.
5. 후퇴 완료와 각 품목의 배치 확인이 모두 들어오면 `SUCCEEDED`를 발행한다. 준비 작업이 끝나도 원래 보관 위치는 다음 정리 요청까지 유지한다.

### 풀이 · “이 문제 풀이를 써 줘”

1. 새 작업에서 `interpret → VIEW(desk_book) → observe(READ_PAGE)`를 수행한다. 두 문항이 보이면 `task/state`에 `WAITING_USER`, 질문 ID, 선택지와 관측 ID를 담는다. HMI는 관측 ID와 후보 ID가 맞는 미리보기만 표시한다.
2. 사용자가 3번을 선택하면 `answer(task_id=t-02, prompt_id=p-01, choice_id=q3)`로 회신한다. 페이지가 바뀌었다면 선택을 폐기하고 다시 관측한다. 판독한 식이 불명확하면 재촬영 또는 사용자 확인 단계로 돌아간다.
3. `solve`가 검산을 통과한 경우에만 판서 줄을 사용한다. 예를 들어 `["2x + 3 = 11", "2x = 8", "x = 4"]`를 보낸다. 작업 관리자는 마카와 판서 공간을 확인한다. 로봇 제어부는 지원 문자, 판의 경계, 펜 끝 기준과 전체 경로를 검사한다.
4. `execute(WRITE)` 안에서 마카 파지, 획별 판서, 마카 반납까지 처리한다. 판서 결과와 거치 상태를 재관측한다. 자동 판독이 어려우면 사용자에게 결과 확인을 요청한다. API 오류나 검산 실패 시 마카를 집지 않는다.

### 정리 · “공부 끝났어. 정리해 줘”

1. `CLEANUP`은 새 작업 ID를 받되 기존 학습 세션의 보관 기록을 사용한다. `observe(INVENTORY, desk)`로 현재 위치를 다시 구한다. 책이 열려 있으면 팔을 물리고 재시작 차단을 확인한 뒤 사용자에게 책을 닫아 달라고 요청한다.
2. 확인 답변 후 작업 구역과 장비 상태를 다시 확인한다. 사용자 응답만으로 재시작 차단을 해제하지 않는다. 현장에서 안전 절차를 거쳐 제어부가 동작 가능 상태를 보고한 후 재관측한다. 재관측한 물체 ID와 원래 보관 위치를 연결한다. 이미 제자리에 있는 물건은 건너뛴다. 원래 칸을 알 수 없거나 다른 물건이 차지하고 있으면 임의로 놓지 않는다.
3. 물체별 이송 후 보관 위치와 책상 양쪽을 대조한다. 누락된 샤프가 있으면 `unresolved_ids`에 남긴다. 모든 대상 확인과 후퇴가 끝났을 때만 세션을 닫는다.

## 4. 상태와 오류 처리

| 발행 주체 | 대표 상태 | 해석 |
| --- | --- | --- |
| 작업 관리자 | IDLE → INTERPRETING → OBSERVING → EXECUTING → VERIFYING → SUCCEEDED | 품목마다 관측과 실행을 반복한다. 풀이에는 SOLVING, 재질문에는 WAITING_USER를 삽입한다. |
| 작업 관리자 | CANCELING → CANCELED / FAILED / BLOCKED | 취소 중, 취소 완료, 실패, 장비나 현장 확인이 필요한 보류를 구분한다. |
| 로봇 제어 | OFFLINE / INITIALIZING / READY / MOVING / HOLDING / WRITING / STOPPED / ERROR | 동작 상태와 별도로 보호 상태, 그리퍼 상태, `can_execute`를 보낸다. |
| AI | OFFLINE / LOADING / READY / INTERPRETING / DETECTING / READING / SOLVING / CHECKING / ERROR | 기능별 준비 여부와 현재 처리 중인 작업을 구분한다. |

- **중복과 지연** — 같은 `request_id`를 재전송하면 기존 접수 결과를 돌려준다. 동일 ID로 내용이 바뀌면 `ID_CONFLICT`다. 활성 작업 중 독립적인 새 요청은 우선 `BUSY`로 응답하는 안이다. 종료나 취소 후 도착한 과거 액션 결과와 이미 소비한 질문의 답은 적용하지 않는다.
- **취소와 보호 정지** — “공부 끝났어”는 정리 요청이고 “지금 작업 취소”는 현재 작업의 취소 요청이다. 취소를 받으면 다음 동작 발행을 막고 진행 중인 목표에 취소를 요청한다. 하위 동작 종료와 로봇 정지 여부가 확인돼야 `CANCELED`로 전환한다. 보호 정지, 연결 단절, 파지 상태 불명은 `BLOCKED`로 두고 자동 복귀·재시작·그리퍼 개방을 금한다. HMI 취소는 물리 비상정지를 대신하지 않는다.
- **재연결** — HMI는 최신 상태를 받아 다시 그린다. 상태 수신이 끊기면 마지막 READY를 계속 표시하지 않고 UNKNOWN으로 표시한다. 관리자가 재시작하면 진행 중 동작과 세션 기록을 대조하기 전까지 새 동작을 발행하지 않는다. 현장 복구 절차는 로봇 담당과 별도 합의한다.

## 5. 기존 장비와 연결하는 경계

아래는 [현재 브링업 소스](../src/m0609_rg2_bringup/launch/bringup.launch.py)와 드라이버를 기준으로 한 경로다. 실제 장비에서 토픽 및 QoS 일치 여부를 확인한 후 연결한다.

| 기존 경로 | 타입 | 사용할 곳 |
| --- | --- | --- |
| `/camera/color/image_raw` · `/camera/aligned_depth_to_color/image_raw` | sensor_msgs/msg/Image | AI가 같은 시점의 RGB와 정렬 깊이를 사용 |
| `/camera/color/camera_info` | sensor_msgs/msg/CameraInfo | AI가 카메라 내부 파라미터와 광학 프레임 확인 |
| `/dsr01/joint_states` · `/gripper_joint_states` | sensor_msgs/msg/JointState | 로봇 제어부가 관절 상태 확인. 관절값만으로 파지 성공을 판정하지 않음 |
| `/dsr01/dsr_controller2/system/get_robot_state` | dsr_msgs2/srv/GetRobotState | 두산 상태 조회. 조회 실패와 보호 정지를 분리 |
| `/onrobot/sendCommand` | onrobot_rg_msgs/srv/SetCommand | 로봇 제어부만 호출. 실기에서는 송신 응답과 실제 파지를 별도로 확인 |
| `/tf` · `/tf_static` | tf2_msgs/msg/TFMessage | 촬영 시각의 카메라 → 로봇 기준 변환이 유효한지 검증 |

좌표를 보낼 때는 카메라 광학 프레임과 촬영 시각을 유지한다. 거리 단위는 m, 회전은 단위 쿼터니언을 사용한다. 드라이버별 mm·각도 변환은 로봇 제어부 한 곳에서 수행한다. TF와 별도 손목 보정을 중복 적용하지 않는다. 프레임 누락, 깊이 결측, 오래된 관측, 변환 불가 시 동작을 거절한다.

## 6. QoS와 첫 통합 시험

| 채널 | QoS 초안 | 이유 |
| --- | --- | --- |
| task/state · robot/state · ai/state · input/state | Reliable, Transient Local, Keep Last 1 | 발행·구독 양쪽에 맞춰 늦게 열린 화면도 현재 상태를 받는다. 상태 변경 시와 주기적으로 발행한다. |
| ai/scene | Reliable, Volatile, Keep Last 1 | 새 관측만 표시한다. 과거 장면을 재사용하지 않는다. |
| ai/problem_preview | Reliable, Volatile | 후보별 크롭만 보낸다. 미리보기를 놓쳐도 선택지 문구로 응답하거나 재촬영할 수 있다. |
| 카메라 영상 | 센서 데이터용 QoS, 발행자와 호환 확인 | 최신 프레임 위주로 처리한다. CameraInfo도 실제 제공 QoS를 확인한다. |
| 서비스·액션 | ROS 2 기본 프로파일 | 명령을 상태 토픽처럼 보존하지 않는다. 완료·취소는 액션 결과로 확인한다. |

상태 발행 주기, 연결 끊김 판정 시간, 관측 유효 시간, 허용 시간차, 재시도 규칙과 인식 임계값은 실측 뒤 정한다. 합의 전 실기 기본값으로 가정하지 않는다.

| 모의 시험 | 통과 기준 |
| --- | --- |
| 같은 준비 요청을 두 번 전송 | 같은 작업 ID를 받고 각 품목은 한 번만 이송한다. |
| 수학책 후보 두 권 또는 문항 두 개 | 유효한 선택이 오기 전까지 다음 파지·판서 목표가 없다. 지난 질문의 응답은 거절한다. |
| 깊이 결측, TF 누락, 샤프 위치 변경 | 과거 좌표로 이동하지 않는다. 재관측 결과 또는 보류 사유가 표시된다. |
| API 실패, 검산 불일치 | WRITE 목표가 발행되지 않는다. HMI에서 원인을 구분할 수 있다. |
| 판서 도중 취소, 파지 중 단절 | 취소 접수와 정지 확인을 구분한다. 자동 개방·복귀가 없다. |
| HMI 재접속, 노드 재시작 | 진행 작업과 질문을 복원하고 오래된 READY나 이전 목표를 재실행하지 않는다. |

**첫 합의 순서** — 공통 상태 3종과 접수·답변·취소 서비스부터 고정한다. 그다음 AI와 제어 담당이 같은 물체·구역 ID, 파지 자세의 축 정의, 관측 시각, 검증 기준을 맞춘다. HMI의 화면 구성과 미리보기 표현은 독립적으로 변경한다.

설계 근거 · [ROS 2 Actions](https://design.ros2.org/articles/actions.html) · [ROS 2 Jazzy QoS](https://github.com/ros2/ros2_documentation/blob/jazzy/source/Concepts/Intermediate/About-Quality-of-Service-Settings.rst)
