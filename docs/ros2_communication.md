# 학습 비서 로봇 ROS 2 통신 설계

**v0.4 · 2026-12-28 · 팀 협의용 초안 · ROS 2 Jazzy**

> 현재 판서 구현은 [펜 서비스](../src/assistant_robot/PEN_REAL.md)의 `/assistant/pen`을 사용한다. 아래 로봇 액션과 상태 토픽은 설계 제안이다.

학습 준비, 채점과 피드백, 문제 풀이 판서, 학습 종료를 하나의 작업 관리자(`task_manager`)가 조율한다. **HMI는 화면·텍스트 요청을 보내고 상태를 표시한다. AI는 음성 요청을 전달하고 관측과 해설을 반환한다. 로봇 제어부만 장비를 움직인다.** 화면을 바꾸거나 음성 입력을 다른 프로세스로 옮겨도 작업·인식·제어 인터페이스는 유지한다.

이 문서의 `/assistant/*`는 새로 제안하는 이름이다. 기존 브링업과 강의 예제는 변경하지 않는다. 필드와 자료형은 [인터페이스 정의 초안](ros2_interfaces.md)에 모았다.

> **12월 24일 로봇 제어 인수인계** — 팀원이 공유한 버전은 실기 연결 없이 판서 경로를 SVG로 확인하며 `WRITE` 결과로 `PREVIEW_ONLY`를 반환한다. 현재 팀 저장소에는 [테스트 발행 스크립트](../scripts/publish_board_lines.py)가 있다. 아래 수신 노드, SVG 전송 규격과 상태 매핑은 구현 전 제안이다. 팀원 자료에는 실제 노드명, 토픽명, 액션 종료 상태와 메시지 정의가 없다.

## 1. 통신 구조와 담당

```mermaid
flowchart LR
  U["음성 입력(AI) · 텍스트 입력(HMI)"] -->|submit · answer · cancel| M["작업 관리자"]
  M -->|interpret · observe · grade · solve · speak| A["AI / 비전·의도·채점·풀이·음성 출력"]
  M -->|execute| R["로봇 제어 / M0609·RG2"]
  C["D435 / RGB·정렬 깊이·내부 파라미터"] --> A
  R -->|실기 모드만| D["기존 두산·OnRobot 드라이버"]
  D -->|상태·관절값| R
  A -->|인식 상태·결과| M
  R -->|장비 상태·결과| M
  M -->|task/state| H["학생 웹 서비스"]
  M -->|task/state| P["관리자 PC HMI"]
  A -->|ai/state · scene| P
  R -->|robot/state| P
  A -->|ai/state · problem_preview| H
  R -->|robot/state| H
  U -->|input/state| H
  T["판서 테스트 스크립트"] -->|test/board_lines| B["board_preview · 단독 시험"]
  B -->|robot/board_preview · TEST| P
  R -->|robot/board_preview · WRITE| P
```

| 논리 노드 | 담당 제안 | 소유하는 판단 |
| --- | --- | --- |
| `task_manager` | PM · 제어 보조 | 요청 중복 방지, 작업 단계, 질문과 답변 연결, 보관 위치 기록, 결과 검증, 취소 전파 |
| `robot_controller` | 로봇 제어 | 장비 상태 수집, 관측 자세, 시각별 좌표 변환, 경로 및 동작 가능 여부, 파지·배치·판서 |
| `board_preview` · 신규 제안 | 로봇 제어 | 단독 시험에서만 문자열을 받아 공통 판서 경로 생성 함수를 호출한다. SVG 또는 오류만 발행하며 장비·액션 클라이언트는 두지 않는다. |
| `ai_worker` | AI | 의도 분석, 물체와 위치 인식, 문항과 손글씨 판독, 채점·피드백·힌트, 해설·검산, 작업 후 영상 확인, 음성 안내 재생 |
| `input_adapter` | AI | 호출어와 음성 전사, 확정된 발화 제출, 음성 입력 상태 발행 |
| `hmi` | HMI | 텍스트 입력, 문항 선택, 확인·취소 요청, 상태 표시 |

노드는 책임 구분이다. 처음에는 AI 기능을 같은 프로세스에서 제공해도 된다. HMI가 준비되기 전에는 텍스트 입력기가 같은 서비스를 사용한다. UI 위젯 이름, 버튼 좌표, 특정 음성 모델은 공통 규격에 넣지 않는다.

## 2. 팀 공통 통신표

이름은 기본 네임스페이스를 포함한 전체 경로다. 구현은 `assistant` 네임스페이스 아래 상대 이름을 사용하고 launch와 YAML에서 설정을 공유한다. 별도 표기가 없는 타입은 제안 패키지 `assistant_interfaces` 기준이다. 예를 들어 `RobotState`는 `assistant_interfaces/msg/RobotState`다.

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

### 판서 경로 미리보기

| 경로 | 타입 | 발행 → 구독 | 용도 |
| --- | --- | --- | --- |
| `/assistant/test/board_lines` | `std_msgs/msg/String` | 기존 테스트 스크립트 → `board_preview` | 단독 시험 입력. 줄바꿈으로 구분한 수식을 한 건으로 받는다. |
| `/assistant/robot/board_preview` | `assistant_interfaces/msg/BoardPreview` | 단독 시험은 `board_preview`, 통합은 `robot_controller` → 관리자 PC HMI | 경로 SVG 또는 생성 실패 사유를 표시한다. 장비 명령이나 작업 완료 신호로 사용하지 않는다. |

- **단독 시험** — [설정 파일](../scripts/board_lines.yaml)의 세 줄을 `msg.data.splitlines()`로 분리한다. `board_preview`는 입력 한 건에 결과 한 건을 `source=TEST`로 발행한다. 작업 관리자, AI, 마카 관측, 드라이버 연결은 필요 없다. 학습 이력과 실기 통계에는 넣지 않는다.
- **통합 시험** — 기존 `robot_controller`가 `ExecuteMotion(WRITE)` 안에서 같은 경로 생성 함수를 사용한다. 결과 그림은 `source=WRITE`로 보내고 작업 관리자에게는 액션 결과를 반환한다. 이때 단독 시험 노드는 띄우지 않는다. 같은 판서 줄을 두 경로로 중복 전송하지 않는다.
- **화면** — `ai/problem_preview`는 교재에서 잘라낸 문제 이미지이고, `robot/board_preview`는 생성된 획 경로다. PC는 현재 작업·단계가 일치하는 그림만 표시한다. SVG 수신과 액션 결과의 도착 순서에 의존하지 않는다. 그림을 놓치면 ‘미리보기 이미지 없음’을 표시하고 동작을 재요청하지 않는다.
- **연동 전 확인** — 팀원 패키지를 받은 뒤 `ros2 node list`, `ros2 topic list -t`, `ros2 action list -t`, `ros2 interface show assistant_interfaces/action/ExecuteMotion`으로 실제 이름·필드와 결과 코드를 대조한다. 인수인계에 적힌 SVG 파일 출력만으로 토픽 발행을 가정하지 않는다.

### 짧은 요청과 응답

| 서비스 | 타입 | 호출 → 제공 | 요청과 응답 |
| --- | --- | --- | --- |
| `/assistant/task/submit` | SubmitTask | 입력 → 작업 관리자 | 요청 ID, 입력 경로, 확정된 발화 또는 텍스트 → 접수 여부, 작업 ID, 사유 |
| `/assistant/task/answer` | AnswerPrompt | 입력 → 작업 관리자 | 작업 ID, 질문 ID, 선택 ID → 현재 질문에 반영했는지와 사유 |
| `/assistant/task/cancel` | CancelTask | 입력 → 작업 관리자 | 작업 ID → 취소를 접수했는지와 사유 |

응답은 접수 결과다. 실제 완료는 같은 `task_id`의 `task/state`에서 확인한다. “선생님”만 들리면 입력 어댑터가 “네. 부르셨어요?”라고 답한 뒤 명령을 듣는다. “선생님 다 풀었어요”처럼 이어 말하면 응답 없이 “다 풀었어요”를 바로 명령으로 처리한다. 호출어만 들렸을 때와 전사 중간 결과에는 `submit`을 호출하지 않는다. 클릭과 음성은 같은 요청 경로를 쓰며, 질문 중 “3번이야”는 현재 선택지의 문항 번호와 유일하게 일치할 때만 `answer`로 보낸다. 모호하면 화면이나 음성으로 다시 묻는다.

### 진행 상황과 취소가 필요한 작업

각 액션의 클라이언트는 작업 관리자다. 서버는 피드백과 최종 결과를 해당 목표에 돌려준다. ROS 2가 만드는 내부 피드백·취소 채널은 별도 토픽으로 만들지 않는다.

| 액션 | 타입 · 서버 | 목표 → 피드백 → 결과 |
| --- | --- | --- |
| `/assistant/ai/interpret` | InterpretRequest · AI | 최종 요청문 → 해석 중 → PREPARE / GRADE / HINT / SOLVE / CLEANUP, 과목, 문항 번호 또는 확인용 선택지 |
| `/assistant/ai/observe` | Observe · AI | 구역·찾을 대상·관측 목적 → 촬영·검출·판독 → 시각이 있는 Scene과 후보 목록 |
| `/assistant/ai/grade` · 신규 제안 | GradePage · AI | 푼 페이지의 관측 ID → 판독·채점·피드백·힌트 생성 → 문항별 채점 상태, 피드백, 힌트 |
| `/assistant/ai/speak` · 신규 제안 | Speak · AI | 읽을 문장 → 재생 중 → 재생 완료 여부 |
| `/assistant/ai/solve` | SolveProblem · AI | 확정 문항과 판독문 → 해설 생성·검산 → 설명, 답, 판서용 줄 목록, 검산 상태 |
| `/assistant/robot/execute` | ExecuteMotion · 로봇 제어 | 관측 자세 이동·물체 이송·판서·후퇴 중 한 동작 → 접근·파지·이송 등 → 동작 결과와 물체 보유 상태 |

## 3. 실제 요청이 흐르는 순서

### 준비 · “수학 공부 준비해 줘”

1. 입력기가 `submit(request_id=req-01, text="수학 공부 준비해 줘")`를 보내고 `task_id=t-01`을 받는다. 작업 관리자가 `interpret` 결과로 `PREPARE, math`를 얻는다.
2. 작업 관리자가 `execute(VIEW, bookshelf)` 완료를 기다린 후 `observe(LOCATE, bookshelf, [math_book])`를 요청한다. 현재 통합 URDF는 손목 장착을 기준으로 한다. 관측 자세에 이미 도달해 정지한 경우 이동을 생략할 수 있다.
3. 예를 들어 수학책이 `shelf_03`에 있으면 이동 전에 물체 ID와 원래 칸을 학습 세션에 기록한다. 후보가 여러 권이면 질문을 발행하고 선택 후 다시 확인한다. 목적지가 비어 있는지도 확인한다. 목적지 확인 때문에 시점을 바꿨다면 다시 출발 구역을 촬영해 파지 후보를 갱신한다.
4. `execute(TRANSFER, book_7, desk_book)`에 검증할 파지 후보와 관측 ID를 전달한다. 로봇이 배치한 뒤 `observe(VERIFY, desk_book, [math_book])`로 확인한다. 같은 절차로 샤프와 지우개를 옮긴다.
5. 후퇴 완료와 각 품목의 배치 확인이 모두 들어오면 `SUCCEEDED`를 발행한다. 준비 작업이 끝나도 원래 보관 위치는 다음 정리 요청까지 유지한다.

### 채점 · “다 풀었어요”

1. 학생이 푸는 동안 로봇은 촬영 자세에서 기다리지 않고 물러나 있는다. `interpret`에서 `GRADE`를 얻으면 “촬영할게요. 책에서 손을 떼고 물러나 주세요”라고 안내한다. 현장 안전 절차로 학생이 작업 구역에서 벗어난 것을 확인한 뒤 관측 자세로 이동하고 `observe(READ_PAGE)`로 페이지를 촬영한다. 음성 안내는 안전 확인을 대신하지 않는다. `PAGE_UNREADABLE`이면 한 번 다시 촬영하고, 또 실패하면 책을 바로 놓아 달라고 안내한다.
2. `grade`에 관측 ID를 전달해 문항별 채점 상태와 피드백, 틀리거나 비워 둔 문항의 힌트를 한 개씩 받는다. 작업 관리자는 힌트를 보관하고 요청 전에는 발행하지 않는다. AI는 학생 답을 정답으로 가정하지 않고 문제를 직접 풀어 검산한 답과 비교한다. 판독이나 검산이 불확실하면 `UNCERTAIN`이다.
3. 결과를 `task/state`에 싣고 `speak`로 짧은 피드백을 재생한다. 정답은 싣지 않는다. 작업은 여기서 `SUCCEEDED`로 끝나고 학생이 다시 푸는 동안 로봇은 대기한다.
4. “3번 힌트 주세요”는 `HINT` 작업이다. 보관한 힌트를 `speak`로 읽어 주며 AI를 다시 호출하지 않는다. 같은 문항의 힌트를 또 요청하면 다시 풀거나 풀이를 요청하도록 안내한다. 아직 채점하지 않았으면 “먼저 채점할까요?”라고 묻는다.
5. 다시 “다 풀었어요”라고 하면 새 작업과 새 관측으로 채점한다. 이전 채점 결과를 덮어쓰지 않고 새 시도로 남긴다.

### 풀이 · “3번 풀이해 주세요”

채점에서 틀렸다는 이유로 자동 시작하지 않는다. 학생이 요청한 경우에만 진행하며 맞힌 문항도 요청할 수 있다. 최근 채점에 그 번호가 하나만 있으면 판독 결과를 다시 쓰고, 없으면 새로 촬영한다. **풀이를 시작하기 전에 번호와 식을 읽어 확인받는다.** 예를 들어 “3번, 2x 더하기 3은 11, 맞나요?”라고 묻고 `WAITING_USER`로 기다린다. 맞다는 답을 받아야 `solve`를 시작하고, 아니라고 하면 다시 촬영하거나 번호를 묻는다.

1. `interpret`에서 요청 번호를 얻고 교재를 관측한다. 3번이 한 곳에서 명확히 읽히면 위의 확인 질문으로 넘어간다. 번호가 없거나 두 페이지에 같은 번호가 있어 대상을 특정할 수 없으면 `WAITING_USER`와 현재 질문·관측 ID를 보낸다. 페이지가 바뀌면 후보를 폐기한다.
2. `solve`가 검산을 통과하면 `board_lines`를 순서대로 전달한다. `explanation`은 `speak`로 재생한다. 판서와 음성을 줄 단위로 맞출지는 시험 뒤 정한다. AI는 로봇에 직접 명령하지 않는다. 오프라인 통합 시험에서는 관측 자세 이동과 카메라 입력도 모의 결과로 대체한다.
3. **현재 미리보기** — 미리보기 전용 서버에 `execute(WRITE)`를 요청해 문자, 줄 배치와 판 경계를 검사한다. SVG 생성 후 `PREVIEW_ONLY`가 반환되면 작업 관리자는 아래 규칙에 따라 종료한다. 마카 관측·파지, 실제 판서·반납, 장비 후퇴를 요청하지 않는다.
4. **향후 실기** — 실기 지원과 현장 안전 조건을 별도로 확인한 후 마카와 판서 공간을 새로 관측한다. 제어부가 파지 자세, 펜 끝 기준과 전체 경로를 확인하고 마카 파지·판서·반납·이탈을 수행한다. 액션 성공과 `OK`를 받은 뒤 거치 상태와 판서 결과까지 검증해야 작업을 성공으로 기록한다. 미리보기에서 실기로 자동 전환하지 않는다.

### 정리 · “공부 끝났어. 정리해 줘”

1. `CLEANUP`은 새 작업 ID를 받되 기존 학습 세션의 보관 기록을 사용한다. `observe(INVENTORY, desk)`로 현재 위치를 다시 구한다. 책이 열려 있으면 팔을 물리고 재시작 차단을 확인한 뒤 사용자에게 책을 닫아 달라고 요청한다.
2. 확인 답변 후 작업 구역과 장비 상태를 다시 확인한다. 사용자 응답만으로 재시작 차단을 해제하지 않는다. 현장에서 안전 절차를 거쳐 제어부가 동작 가능 상태를 보고한 후 재관측한다. 재관측한 물체 ID와 원래 보관 위치를 연결한다. 이미 제자리에 있는 물건은 건너뛴다. 원래 칸을 알 수 없거나 다른 물건이 차지하고 있으면 임의로 놓지 않는다.
3. 물체별 이송 후 보관 위치와 책상 양쪽을 대조한다. 누락된 샤프가 있으면 `unresolved_ids`에 남긴다. 모든 대상 확인과 후퇴가 끝났을 때만 세션을 닫는다.

## 4. 상태와 오류 처리

| 발행 주체 | 대표 상태 | 해석 |
| --- | --- | --- |
| 작업 관리자 | IDLE → INTERPRETING → OBSERVING → EXECUTING → VERIFYING → SUCCEEDED | 품목마다 관측과 실행을 반복한다. 채점에는 GRADING, 풀이에는 SOLVING, 재질문에는 WAITING_USER를 삽입한다. |
| 작업 관리자 | EXECUTING → PREVIEWED | 제안한 미리보기 종료 상태. 같은 WRITE 목표의 정상 종료와 `code=PREVIEW_ONLY`를 확인한 경우에만 사용한다. 실기 완료 품목에 추가하지 않는다. |
| 작업 관리자 | CANCELING → CANCELED / FAILED / BLOCKED | 취소 중, 취소 완료, 실패, 장비나 현장 확인이 필요한 보류를 구분한다. |
| 로봇 제어 | OFFLINE / INITIALIZING / READY / MOVING / HOLDING / WRITING / STOPPED / ERROR | 동작 상태와 별도로 보호 상태, 그리퍼 상태, `can_execute`를 보낸다. |
| AI | OFFLINE / LOADING / READY / INTERPRETING / DETECTING / READING / GRADING / SOLVING / SPEAKING / CHECKING / ERROR | 기능별 준비 여부와 현재 처리 중인 작업을 구분한다. |

- **중복과 지연** — 같은 `request_id`를 재전송하면 기존 접수 결과를 돌려준다. 동일 ID로 내용이 바뀌면 `ID_CONFLICT`다. 활성 작업 중 독립적인 새 요청은 우선 `BUSY`로 응답하는 안이다. 작업 중 호출어가 들리면 입력 어댑터가 “잠시만요”를 재생하고 요청을 제출하지 않는다. 이때 취소는 화면에서 한다. 종료나 취소 후 도착한 과거 액션 결과와 이미 소비한 질문의 답은 적용하지 않는다.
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
| test/board_lines | Reliable, Volatile, Keep Last 10 | 기존 발행 스크립트 설정. 한 메시지에 여러 줄이 들어간다. 늦게 연결된 시험 노드에 예전 요청을 재생하지 않는다. |
| robot/board_preview | Reliable, Volatile, Keep Last 1 | 제안값. 현재 그림만 사용하고 재접속한 화면에 과거 경로를 자동 표시하지 않는다. |
| 카메라 영상 | 센서 데이터용 QoS, 발행자와 호환 확인 | 최신 프레임 위주로 처리한다. CameraInfo도 실제 제공 QoS를 확인한다. |
| 서비스·액션 | ROS 2 기본 프로파일 | 명령을 상태 토픽처럼 보존하지 않는다. 완료·취소는 액션 결과로 확인한다. |

상태 발행 주기, 연결 끊김 판정 시간, 관측 유효 시간, 허용 시간차, 재시도 규칙과 인식 임계값은 실측 뒤 정한다. 합의 전 실기 기본값으로 가정하지 않는다.

| 모의 시험 | 통과 기준 |
| --- | --- |
| 같은 준비 요청을 두 번 전송 | 같은 작업 ID를 받고 각 품목은 한 번만 이송한다. |
| 수학책이나 문항을 하나로 특정할 수 없음 | 유효한 선택이 오기 전까지 다음 파지·판서 목표가 없다. 지난 질문의 응답은 거절한다. |
| 깊이 결측, TF 누락, 샤프 위치 변경 | 과거 좌표로 이동하지 않는다. 재관측 결과 또는 보류 사유가 표시된다. |
| 흐린 손글씨 또는 정답 검산 실패 | 해당 문항만 `UNCERTAIN`이다. 틀림으로 기록하지 않는다. |
| 틀린 문항에 대한 힌트 요청 | 힌트에 최종 답이 없고 WRITE 목표가 발행되지 않는다. |
| API 실패, 검산 불일치 | WRITE 목표가 발행되지 않는다. HMI에서 원인을 구분할 수 있다. |
| 세 줄 단독 시험 후 구독자 재접속 | SVG에 세 줄이 순서대로 나타난다. 이전 입력의 재발행, 장비 호출, 학생 이력이 없다. |
| 미리보기 WRITE의 PREVIEW_ONLY 반환 | 대조한 작업과 단계만 PREVIEWED로 종료한다. 실기 성공·반납 기록과 후속 동작이 없다. |
| SVG 누락·지연 또는 취소 뒤 도착 | 이전 그림을 지우고 액션 결과와 취소 상태를 유지한다. 그림만으로 작업을 완료하거나 재실행하지 않는다. |
| 미지원 문자·판 경계 초과 | 오류 사유를 표시하고 유효한 SVG나 장비 명령을 보내지 않는다. |
| 판서 도중 취소, 파지 중 단절 | 취소 접수와 정지 확인을 구분한다. 자동 개방·복귀가 없다. |
| HMI 재접속, 노드 재시작 | 진행 작업과 질문을 복원하고 오래된 READY나 이전 목표를 재실행하지 않는다. |

**첫 합의 순서** — 공통 상태 3종과 접수·답변·취소 서비스부터 고정한다. 그다음 AI와 제어 담당이 같은 물체·구역 ID, 파지 자세의 축 정의, 관측 시각, 검증 기준을 맞춘다. HMI의 화면 구성과 미리보기 표현은 독립적으로 변경한다.

설계 근거 · [ROS 2 Actions](https://design.ros2.org/articles/actions.html) · [ROS 2 Jazzy QoS](https://github.com/ros2/ros2_documentation/blob/jazzy/source/Concepts/Intermediate/About-Quality-of-Service-Settings.rst)
