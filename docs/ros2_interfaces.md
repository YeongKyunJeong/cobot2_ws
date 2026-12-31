# ROS 2 메시지·서비스·액션 정의 초안

[통신 구조와 토픽명](ros2_communication.md) · v0.10 · 2026-12-30

v0.10은 `ExecuteMotion`의 동작 이름 `FETCH_ITEM`, `RETURN_ITEM`을 추가했다. 메시지 형식은 바뀌지 않아 다시 빌드할 필요가 없다. v0.9는 `InterpretRequest` 결과에 `class_ids` 배열을 추가하고 `FETCH` 의도를 반영했다. **액션 형식이 바뀌었으므로 이 액션을 쓰는 모든 환경에서 공통 패키지와 의존 패키지를 함께 다시 빌드한다.** 이송 XYZ, 취소·실패 판정, QoS와 [Cyclone DDS 팀 통합 기준](cyclonedds.md)은 v0.8과 같다. 아래 규칙에는 04단계 구현 예정 사항이 포함된다.

**2026-12-31에 `GradeResult`에 `difficulty`를 추가했다. 같은 시험에 참여하는 모든 PC와 음성 도커 이미지에서 같은 커밋으로 공통 패키지를 다시 빌드한다.** `TaskState`에도 이 메시지가 들어 있어 작업 관리자, HMI, 음성 노드가 모두 해당한다. 일부만 새로 빌드하면 오류 없이 채점 결과의 값만 깨지거나 아예 도착하지 않는다.

**2026-12-31에 `InterpretRequest` 결과에 `page`를, 서비스에 `FindProblem`을 추가했다.** 같은 시험에 참여하는 모든 PC와 음성 도커 이미지에서 같은 커밋으로 공통 패키지를 다시 빌드한다. 일부만 새로 빌드하면 말 해석 결과가 깨지거나 도착하지 않는다. AI가 `page`를 아직 채우지 않거나 HMI 백엔드가 `problem/find`를 열지 않아도 다른 기능은 전과 같다.

공통 패키지 [assistant_interfaces](../src/assistant_interfaces/)에는 메시지 11개, 서비스 5개, 액션 6개가 정의돼 있다. 노드별 발행·구독과 동작 구현 여부는 별도로 확인한다. 아래 블록은 파일별로 나누어 읽는다. 사용자에게 보이는 한국어 문구와 프로그램이 비교하는 대문자 상태 코드를 구분한다.

## 1. 공통 규칙

| 식별자 | 생성 주체 | 유효 범위 |
| --- | --- | --- |
| `request_id` | 입력 어댑터 | 한 발화 또는 한 번의 제출. 같은 요청을 재전송할 때 유지 |
| `session_id` | 작업 관리자 | 기본 범위는 학습 준비부터 정리까지다. 준비 없이 풀이·정리를 시작해도 발급하고 모르는 보관 위치는 확인한다. 후속 연동 시 학생 전환이나 로그아웃을 수신하면 기존 세션을 분리한다. |
| `task_id` | 작업 관리자 | 한 번의 준비·채점·힌트·풀이·정리. 접수된 요청마다 하나 |
| `step_id` | 작업 관리자 | 하위 액션 한 번. 재관측할 때 새로 발급하고 액션의 ROS Goal UUID와 매핑 |
| `observation_id` | AI | 한 번의 촬영·인식 결과. 같은 장면의 후보와 미리보기를 연결 |
| `prompt_id` | 작업 관리자 | 현재 질문 한 개. 수락·취소·문항 변경 후 만료 |
| `object_id` · `candidate_id` | AI와 작업 관리자 | 물체 ID는 세션에서 동일성 확인 후 유지하고 문항 후보 ID는 해당 관측 안에서만 사용 |

- 식별자는 문자열이다. 예시의 짧은 ID는 설명용이며 실제 구현은 재시작해도 이전 요청과 충돌하지 않도록 생성한다. 선택지·물체의 배열 순서를 ID로 사용하지 않는다.
- 상태의 `stamp`는 발행 시각, Scene의 `header.stamp`는 촬영 시각이다. ROS 시간 기준을 공유한다. 상태에서 활성 작업이 없으면 `task_id`와 `step_id`는 빈 문자열이다. 비어 있는 문자열과 배열은 값 없음이다. 확인하지 못한 상태는 `UNKNOWN`이다.
- 공통 `code`는 정상일 때 `OK`다. 거절·실패 시 기계가 읽을 사유를 넣고 `detail`에 표시용 설명을 담는다. 실패 결과의 좌표나 판서 줄은 사용하지 않는다. 액션은 ROS 종료 상태가 SUCCEEDED이고 결과 코드가 OK일 때만 다음 단계로 넘어간다.
- 물체 종류 예시는 `math_book`, `mechanical_pencil`, `eraser`, `board_marker`다. 구역 예시는 `bookshelf`, `shelf_03`, `pencil_cup`, `eraser_tray`, `marker_holder`, `desk`, `desk_book`, `desk_pencil`, `desk_eraser`, `board`다. 공통 설정에서 ID와 의미를 맞추고 실제 자세·작업점은 로봇 제어부에서 관리한다.

### 현재 학생 알림

**시연 후 연동할 제안**이다. HMI 백엔드는 발행 기능을 먼저 준비한다. 작업 관리자의 구독과 세션 전환은 1월 5일 시연 범위에서 제외한다.

| 항목 | 규격 |
| --- | --- |
| 토픽명 후보 | `/assistant/hmi/active_student` (팀 협의 전) |
| 발행 → 구독 | HMI 백엔드 → `task_manager` |
| 타입 | 표준 `std_msgs/msg/String`의 `data` 필드. 새 인터페이스 파일이나 기존 메시지 필드 추가 없음 |
| 로그인·학생 변경 | HMI가 관리하는 가명 학생 번호를 문자열로 전송한다. 예시 `data: "0042"`. 앞자리 0을 보존하며 이름·연락처·인증 정보는 싣지 않는다. |
| 로그아웃 | `data: ""`를 명시적으로 발행한다. 아직 한 번도 수신하지 않은 상태와 구분한다. |
| QoS 제안 | 양쪽 모두 Reliable / Transient Local / Keep Last 1 |

학생 번호는 현재 학습자를 구분하는 값이다. 작업 관리자가 발급하는 `session_id`와 구분하고, 로그인 인증이나 DB 조회 권한 판정에는 사용하지 않는다. 전환 순서는 [통신 설계의 학생 전환 절차](ros2_communication.md#학생-전환)를 따른다.

## 2. 상태와 인식 메시지

### msg/TaskState.msg

```text
builtin_interfaces/Time stamp
string session_id
string task_id
string step_id
string intent
string phase
string stage
string current_object_id
string[] completed_ids
string[] unresolved_ids
string observation_id
string prompt_id
string question
assistant_interfaces/Choice[] choices
string problem_text
string explanation
string[] board_lines
assistant_interfaces/GradeResult[] grades
string request_text
string page
string problem_number
string answer
string check_state
string code
string detail
```

시연은 종류별 한 개를 대상으로 한다. `current_object_id`·`completed_ids`·`unresolved_ids`에는 `math_book`·`mechanical_pencil`·`eraser` 등 품목 종류 키를 넣는다. 검증한 대상만 완료로 표시하고 제외된 품목은 미확인으로 세지 않는다. 세션·관측·로봇 목표·피드백·`held_object_id`는 개별 ID(예시 `book_7`)를 사용한다. 같은 종류를 여러 개 이송하려면 표시 규칙을 다시 정한다. 후퇴는 `operation=RETREAT`, `phase=EXECUTING`, `stage=RETREATING`으로 구분한다.

`grades`는 채점·힌트 작업에서만 채우고 정답은 넣지 않는다. HINT 요청 전에는 각 결과의 `hint`를 비워서 발행한다. `request_text`는 호출어 “선생님”을 뺀 요청 문장(예: “다 풀었어요”), `page`는 교재에 인쇄된 쪽수(채점은 `GradeResult.page`, 풀이는 Scene에서 읽은 값), `problem_number`는 HINT·SOLVE의 대상 문항이다. `check_state`는 SOLVE에서만 채우고, `answer`는 SOLVE의 `check_state=PASSED`일 때만 채운다. `phase`는 전체 상태, `stage`는 하위 동작이다. 예를 들어 EXECUTING 중 LIFTING을 표시한다. `completed_ids`는 검증을 마친 품목이다. `WAITING_USER`에서만 질문 필드를 채운다. 질문이 끝나면 질문과 선택지를 지우고, 다음 작업으로 넘어갈 때 이전 문제와 풀이를 지운다. 원본 음성·전체 페이지·API 키는 상태에 포함하지 않는다.

판서 경로만 확인한 작업은 `phase=PREVIEWED`, `code=PREVIEW_ONLY`로 종료하는 안을 제안한다. 결과를 표시할 때까지 해당 작업과 단계 ID를 유지한다. `RobotState.state=WRITING`은 실제 판서 중일 때만 쓴다.

### msg/RobotState.msg

```text
builtin_interfaces/Time stamp
string task_id
string step_id
string state
string safety_state
string gripper_state
string held_object_id
bool driver_connected
bool gripper_connected
bool can_execute
bool motion_inhibited
string code
string detail
```

`safety_state`는 NORMAL / PROTECTIVE_STOP / EMERGENCY_STOP / UNKNOWN, `gripper_state`는 OPEN / MOVING / CLOSED / HOLDING / UNKNOWN / ERROR를 제안한다. 닫힘과 파지 확인은 구분한다. `can_execute`는 새 목표 수락 가능 여부이고 `motion_inhibited`는 제어부가 재시작을 차단한 상태다. 둘 다 현장 안전 확인을 대신하지 않는다. 보호 상태를 확인할 수 없으면 새 동작을 허용하지 않는다.

책을 닫았다는 답변 후에는 답변 이후 발행된 상태에서 차단 해제와 동작 가능 여부를 다시 확인한다. `RobotState`는 상태 보고용이다. 현재 공통 서비스에는 재시작 차단이나 해제를 지시하는 기능이 없다.

### msg/AiState.msg

```text
builtin_interfaces/Time stamp
string task_id
string step_id
string state
bool camera_ready
bool detector_ready
bool solver_ready
string target
string observation_id
uint32 candidate_count
string code
string detail
```

`/assistant/ai/state/` 아래에 `interpret`, `solve`, `camera`, `voice`, `vision`, `grade`로 나눠 보낸다. 준비 여부 칸은 그 기능의 토픽에서만 채우고 나머지는 false로 둔다. `camera_ready`는 `camera`와 `vision`, `detector_ready`는 `vision`, `solver_ready`는 `solve`와 `grade`에서 읽는다. `candidate_count`는 아직 채우지 않는다.

카메라 장애와 풀이 API 장애를 구분한다. 검출 결과가 0개여도 모델은 정상일 수 있다. `solver_ready`는 풀이 기능의 준비 상태이며 해당 문항의 검산 성공을 보장하지 않는다.

### msg/InputState.msg

```text
builtin_interfaces/Time stamp
string state
string request_id
string code
string detail
```

선택 기능이다. AI 담당의 입력 어댑터가 발행한다. `state`는 IDLE / LISTENING / TRANSCRIBING / SUBMITTING / ERROR를 제안한다.

### msg/Choice.msg

```text
string choice_id
string label
```

문항은 후보 ID, 책은 물체 ID, 닫기 확인은 `CONFIRM`처럼 현재 질문에서 유일한 값을 사용한다. 표시 문구가 바뀌어도 동일 ID를 사용한다.

### msg/ObjectCandidate.msg

```text
string object_id
string class_id
string zone_id
string label
float32 confidence
bool grasp_valid
geometry_msgs/Pose grasp_pose
```

교재·필기구 `TRANSFER`에서 `grasp_valid=true`는 품목별로 합의한 **파지 기준점 XYZ 한 점**이 유효함을 뜻한다. AI는 `Scene.header`의 촬영 시각과 카메라 광학 프레임을 기준으로 `grasp_pose.position`을 m 단위로 채운다. 깊이가 없거나 기준점을 정할 수 없으면 `false`로 보내고 수신자는 좌표를 폐기한다. `confidence`는 0~1의 인식 점수이며 동작 허가를 뜻하지 않는다.

`grasp_pose.orientation`은 관례상 `(x,y,z,w)=(0,0,0,1)`로 채운다. 이송에서는 수신한 회전을 사용하거나 그 값으로 후보를 거절하지 않는다. AI가 최종 도구 자세·오프셋, 윤곽·네 꼭짓점·면 방향·점군을 보낼 필요는 없다. 이 규칙은 마카 판서 계약을 변경하지 않는다.

### msg/ProblemCandidate.msg

```text
string candidate_id
string problem_number
string text
string read_state
sensor_msgs/RegionOfInterest roi
```

`read_state`는 READABLE / UNCERTAIN / UNREADABLE로 구분한다. ROI는 원본 컬러 영상의 픽셀 좌표다. 번호와 판독문은 구분한다. 번호가 같아도 서로 다른 후보일 수 있다.

### msg/GradeResult.msg · 신규 제안

```text
string candidate_id
string page
string problem_number
string problem_text
string student_answer
string[] student_work
string grade_state
string feedback
string hint
string[] concept_ids
string[] cause_concept_ids
string difficulty
```

`page`는 교재에 인쇄된 쪽 번호(`130`)이고 읽지 못하면 비운다. `grade_state`는 CORRECT / INCORRECT / BLANK / UNCERTAIN이다. 손글씨 판독이나 정답 검산이 불확실하면 UNCERTAIN을 쓰고 이유를 `feedback`에 적는다. `student_answer`는 학생이 쓴 최종 답이다. 객관식은 고른 번호(`③`)이고, 여러 개를 묻는 문장 문제는 `소 8, 닭 5`처럼 이름을 붙인다. 네모 칸을 채우는 문제는 칸에 쓴 것을 `2, 2, 12, 6`처럼 차례로 적고, 못 읽은 칸은 `?`로 둔다. 부등호를 써넣는 문제는 칸에 쓴 `>`나 `<`다. `student_work`는 읽은 풀이 과정의 줄 목록이며 읽지 못하면 비운다. `feedback`과 `hint`에는 최종 답을 넣지 않는다. `hint`는 채점할 때 미리 만드는 1~2문장이다. BLANK에는 핵심 개념과 첫 단계를, INCORRECT에는 마지막으로 맞은 곳과 그다음에 필요한 개념을 안내한다. 오답은 확실하지만 풀이 과정을 읽지 못하면 관련 개념을 안내한다. UNCERTAIN은 인쇄된 문제를 믿을 수 있을 때만 같은 방법으로 만든다. 맞게 풀다가 답을 쓰지 않은 문항이 여기에 든다. CORRECT이거나 문제를 믿을 수 없거나 모르는 꼴이면 비운다. `concept_ids`는 문제에 쓰이는 개념, `cause_concept_ids`는 틀린 원인으로 보이는 개념이며 [개념 ID](#6-개념-id)에서만 고른다. 원인이 확실하지 않으면 비운다.

**`concept_ids`의 첫 번째는 그 문제의 대표 개념이다.** HMI는 첫 번째를 가장 크게 세고, 원인이 비어 있으면 첫 번째 개념에서 틀린 것으로 본다. 예를 들어 괄호가 있는 방정식은 `solve_complex`가 첫 번째다. 나머지 순서에는 뜻을 두지 않는다. 문제 종류마다의 대표 개념은 [AI README](../src/assistant_ai/README.md#힌트-만들기)에 있다.

`difficulty`는 LOW / MID / HIGH다. 학생의 답은 보지 않고 문제만 보고 정하므로 맞은 문항과 풀지 않은 문항에도 넣는다. 문제를 믿을 수 없거나 모르는 꼴이면 비운다. [점수 기준](../src/assistant_ai/README.md#난이도-정하기)은 풀이 단계, 필요한 개념의 수, 식의 형태다.

`problem_text`는 **문제의 물음만** 담는다. 보기 상자와 선택지(①~⑤)는 넣지 않는다. 필드는 바뀌지 않았다. `ai/solve`에 그대로 넘기면 AI가 보관해 둔 보기와 선택지를 `candidate_id`나 물음·번호로 찾아 함께 푼다. 채점 노드와 AI 노드를 같은 PC의 같은 폴더에서 켜야 찾을 수 있다. 안내문이 있어야 뜻이 정해지는 문제는 묻는 것을 뒤에 붙인다. 예: `x+5=3-8x (일차방정식이면 ○, 아니면 ×)`, `-6/7 (역수 구하기)`, `2x-7 (x=-3일 때 식의 값)`, `84 (소인수분해하기)`, `-7□-2 (□ 안에 알맞은 부등호 써넣기)`. `(안내문을 알 수 없음)`이나 `(○, ×로 답하기)`가 붙은 문제는 `ai/solve`가 `NOT_IMPLEMENTED`를 반환한다.

### msg/Scene.msg

```text
std_msgs/Header header
string task_id
string step_id
string observation_id
string zone_id
string occupancy
string book_state
string board_state
string page
assistant_interfaces/ObjectCandidate[] objects
assistant_interfaces/ProblemCandidate[] problems
string verification
string code
string detail
```

`header.frame_id`는 촬영 영상의 실제 광학 프레임이다. `occupancy`는 요청한 구역의 FREE / OCCUPIED / UNKNOWN, `book_state`는 OPEN / CLOSED / UNKNOWN, `board_state`는 CLEAR / OCCUPIED / UNKNOWN이다. 빈 검출 목록만으로 FREE를 추정하지 않는다. `page`는 읽은 교재 쪽수이고 못 읽으면 비운다. 페이지 전체가 흐리거나 가려졌으면 `code=PAGE_UNREADABLE`이다. 일부 문항만 흐리면 채점에서 UNCERTAIN으로 구분한다. `verification`은 VERIFY 요청의 MATCH / MISMATCH / UNKNOWN이다. 그 외에는 UNKNOWN을 쓴다.

### msg/ProblemPreview.msg

```text
string task_id
string observation_id
string candidate_id
sensor_msgs/CompressedImage crop
```

`crop.header`는 원본 영상의 시각과 프레임을 유지한다. 현재 작업·관측·후보 세 값이 일치할 때만 표시한다. 문항 크롭은 필요할 때만 발행하고 기본 로그나 녹화 대상에서 제외한다.

### 판서 시험 입력 · 기존 발행 형식

`/assistant/test/board_lines`의 현재 발행 타입은 `std_msgs/msg/String`이다. 아래 YAML은 세 줄을 포함한 **메시지 한 건**이다. 수신 측은 줄 순서를 보존하고 빈 입력을 거절한다.

```yaml
data: |-
  3x-2=2x+7
  3x-2x=7+2
  x=9
```

### msg/BoardPreview.msg

`/assistant/robot/board_preview`의 제안 타입은 `assistant_interfaces/msg/BoardPreview`다. 별도 PC에서도 열 수 있도록 로봇 PC의 파일 경로 대신 SVG 본문을 전달한다.

```text
builtin_interfaces/Time stamp
string source
string task_id
string step_id
string[] board_lines
string svg
string code
string detail
```

- `stamp`는 결과 생성 시각이다. `source=TEST`는 단독 입력으로 두 ID를 비우고 PC의 시험 화면에만 표시한다. `source=WRITE`는 액션 목표의 두 ID를 그대로 복사한다. 알 수 없는 출처와 지난 작업의 결과는 표시하지 않는다.
- `board_lines`는 입력 순서의 수식 배열이다. `svg`는 로컬 경로, URL, Base64 포장 없이 전송하는 UTF-8 SVG 문자열이다. HMI는 외부 참조와 스크립트 실행을 차단하고 정적 그림으로만 표시한다.
- 이 토픽에서 `code=OK`는 SVG 생성 성공만 뜻한다. 실패 시 `svg`는 빈 문자열이고 `code`와 `detail`에 원인을 적는다. 이전 그림을 지운다. 로봇 동작 결과는 액션에서만 판단한다.

## 3. 입력 서비스

### srv/SubmitTask.srv

```text
string request_id
string source
string text
---
bool accepted
string task_id
string code
string detail
```

`source`는 VOICE / TEXT / BUTTON 등 입력 경로다. 거절 시 작업 ID는 비운다. 서비스는 추론이나 로봇 이동이 끝날 때까지 기다리지 않는다.

### srv/AnswerPrompt.srv

```text
string task_id
string prompt_id
string choice_id
---
bool accepted
string code
string detail
```

문항 선택과 풀이 전 확인은 별개 질문이다. 문항이 하나로 정해져도 번호와 식을 읽고 새 `prompt_id`로 확인을 요청한다. 음성 입력과 웹은 현재 `TaskState.choices`에서 고른 `choice_id`를 보낸다. 긍정 응답을 받기 전에는 `solve`를 호출하지 않는다.

활성 질문에 포함된 선택지만 받는다. 질문이 만료되면 STALE_PROMPT, 목록 밖의 값이면 INVALID_CHOICE다. 답변이 수락되어도 장비와 현장 조건은 다시 확인한다.

### srv/CancelTask.srv

```text
string task_id
---
bool accepted
string code
string detail
```

작업 ID가 다르면 현재 작업에 영향을 주지 않는다. 취소 처리 중 같은 작업에 들어온 요청은 기존 처리 상태를 반환하며 중복 동작을 만들지 않는다.

`CancelTask`는 일반 취소만 요청한다. 긴급 정지 구분 필드가 없고 응답은 정지 완료를 보증하지 않는다. [통신 설계 4절](ros2_communication.md)의 종료 조건을 적용한다.

### srv/RecoverTask.srv

```text
string task_id
---
bool accepted
string code
string detail
```

보류(`BLOCKED`)된 작업의 그리퍼 열기와 홈 복귀를 한 번 요청한다. 응답은 접수 여부일 뿐이고 결과는 `TaskState`로 알린다. 거절 코드는 NOT_BLOCKED(보류 중인 작업이 아님), RECOVERING(이미 복구 중), NOT_READY(연결·안전 상태 때문에 시작할 수 없음)다. 작업 관리자의 `robot_mode`가 `sim`이나 `real`일 때만 서비스를 연다.

### srv/FindProblem.srv

```text
string page
string problem_number
---
bool found
string problem_text
string code
```

예전에 채점해 DB에 저장한 문제를 찾는다. 이름은 `/assistant/problem/find`, 서버는 HMI 백엔드, 호출은 작업 관리자다. 학생은 백엔드가 로그인한 학생으로 정한다. `page`와 `problem_number`는 항상 숫자 문자열로 둘 다 채워 보낸다(예: `"142"`, `"5"`).

- `problem_text`는 채점 때 받은 `GradeResult.problem_text`를 뒤의 안내문까지 그대로 돌려준다. 이 글을 `ai/solve`에 넘긴다.
- 찾았으면 `found=true`, `code=OK`다. 없으면 `found=false`이고 `code`에 사유를 넣는다(예: `NOT_FOUND`). `code`는 작업 관리자의 로그에만 남는다.
- 서비스가 없거나, `find_limit_seconds` 안에 답이 없거나, `problem_text`가 비었으면 찾지 못한 것으로 보고 먼저 채점할지 묻는다.

## 4. 하위 액션

각 블록은 목표, 결과, 피드백 순이다. 작업 관리자는 해당 목표의 UUID와 작업·단계 ID로 늦은 응답을 걸러낸다.

### action/InterpretRequest.action

```text
string task_id
string step_id
string text
---
string intent
string subject
string problem_number
string page
string[] class_ids
assistant_interfaces/Choice[] choices
string code
string detail
---
string stage
```

`intent`는 PREPARE / FETCH / RETURN / GRADE / HINT / SOLVE / CLEANUP / UNKNOWN이다. “수학책 주세요”처럼 물품을 지정하면 FETCH, “펜 정리해 주세요”처럼 지정한 물품만 정리하면 RETURN, 물품 없이 “다 정리해 주세요”나 “정리해 주세요”면 CLEANUP이다. 다만 음성 노드는 “정리해 주세요”를 보내기 전에 어떤 것을 정리할지 묻고 “펜 정리해 주세요”나 “다 정리해 주세요”로 바꿔 보낸다. 작업 관리자는 CLEANUP을 펜, 지우개 순서로 처리하고 책은 책상에 둔다. “공부 준비해 주세요”는 AI가 `["math_book", "pen", "eraser"]`을 담은 FETCH로 보낸다. RETURN은 CLEANUP과 달리 세션을 닫지 않는다. “다 풀었어요”는 GRADE, “힌트 주세요”는 HINT, “풀이해 주세요”는 SOLVE다. “142쪽 5번 풀어 주세요”의 쪽수는 `page`에 담는다. 모호한 요청은 UNKNOWN과 선택지를 반환해 질문으로 연결한다. 후보가 없으면 새 요청을 안내한다.

`class_ids`는 FETCH에서 가져올, RETURN에서 정리할 물품의 종류 ID를 말한 순서대로 담는다. “펜과 지우개 주세요”는 `["pen", "eraser"]`다. 다른 의도는 빈 배열을 보내며 작업 관리자도 두 의도에서만 읽는다. 목록이 비었거나 공백·미등록 ID가 섞이면 동작 전에 전체를 `INVALID_ITEMS`로 거절한다. `detail`은 설명과 오류 사유에만 쓰고 품목을 넣지 않는다.

`page`는 학생이 말한 교재 쪽수를 숫자만 담는다. “142쪽 5번 풀어 주세요”는 `page="142"`, `problem_number="5"`다. 말하지 않았으면 빈 문자열이다. 지금은 작업 관리자가 SOLVE에서만 읽는다.

### action/Observe.action

```text
string session_id
string task_id
string step_id
string purpose
string zone_id
string[] class_ids
string expected_object_id
string[] expected_lines
builtin_interfaces/Time not_before
---
assistant_interfaces/Scene scene
---
string stage
```

`purpose`는 LOCATE / INVENTORY / READ_PAGE / VERIFY다. 촬영 시각이 `not_before`보다 이른 프레임은 제외한다. AI는 같은 세션에서 물체의 동일성을 확인할 수 있을 때만 이전 ID를 유지한다. VERIFY에서는 대상 ID와 목적 구역 또는 판서 줄을 대조한다. 결과 코드는 `scene.code`를 사용한다. 관측 성공과 대상 일치는 별도 판정이다.

### action/GradePage.action · 신규 제안

```text
string session_id
string task_id
string step_id
string observation_id
---
assistant_interfaces/GradeResult[] results
string code
string detail
---
string stage
```

AI는 `observation_id`로 촬영한 페이지를 찾는다. 현재는 로봇이 저장한 사진 묶음의 이름(`left/20261230_180541`)이다. `detail`에는 학생에게 들려줄 요약 문장을 담으며 정답은 넣지 않는다. 해당 관측이 없으면 `STALE_OBSERVATION`을 반환하고 작업 관리자가 다시 촬영한다. 채점·피드백과 함께 힌트도 미리 만들어 반환한다. 작업 관리자는 해당 채점 시도와 문항에 연결해 힌트를 보관한다. HINT 요청 때 해당 힌트만 `TaskState.grades[].hint`로 웹에 표시하고 같은 문장을 `Speak`로 읽는다. 힌트를 위해 `grade`나 `solve`를 다시 호출하거나 판서를 요청하지 않는다. `code=OK`는 채점 처리가 끝났다는 뜻이며 모든 문항이 확정됐다는 뜻이 아니다.

### action/Speak.action · 신규 제안

```text
string task_id
string step_id
string text
---
bool completed
string code
string detail
---
string stage
```

채점 피드백, 힌트, 풀이 해설을 스피커로 재생한다. 재생하는 동안에는 로봇의 목소리를 호출어나 명령으로 받지 않는다.

### action/SolveProblem.action

```text
string task_id
string step_id
string observation_id
assistant_interfaces/ProblemCandidate problem
---
string explanation
string answer
string[] board_lines
string check_state
string code
string detail
---
string stage
```

`check_state`는 PASSED / FAILED / UNKNOWN이다. 검산을 통과하고 판서할 줄이 있을 때만 WRITE를 검토한다. `board_lines`는 최대 3줄이고 로봇의 `math_font.write_math`가 받는 LaTeX이다. 숫자, 문자, `+`, `-`, `×`, `=`, 괄호, `\frac{}{}`를 쓴다. 예: `\left(-\frac{9}{20}\right)×2`. 말로만 설명하는 ○×문제는 빈 목록이다. 이때는 판서 없이 음성만 재생한다. `explanation`은 음성 해설로도 읽으므로 말로 들었을 때 이해되는 문장으로 쓴다. AI가 반환하는 내용에는 로봇 좌표나 드라이버 호출이 없다.

### action/ExecuteMotion.action (설계 초안, 미구현)

```text
string task_id
string step_id
string operation
string zone_id
string destination_id
string observation_id
string object_id
string class_id
geometry_msgs/PoseStamped grasp_pose
string[] board_lines
---
string held_object_id
string gripper_state
bool motion_stopped
string code
string detail
---
string stage
string object_id
```

| operation | 필수 정보 | 로봇 담당의 완료 판정 |
| --- | --- | --- |
| FETCH_ITEM · RETURN_ITEM | `task_id`, `step_id`, `class_id`, 관리자가 발급한 `object_id`, 출발 `zone_id`, `destination_id`. 관측 ID와 파지 자세는 비운다 | 로봇이 찾기부터 놓기까지 맡는다. 배치 확인·이탈·정지·미보유·그리퍼 `OPEN`을 확인하면 `OK` |
| VIEW | 관측할 `zone_id` | 관측 자세 도달과 정지 확인 |
| TRANSFER | 출발 구역, 목적지, 관측 ID, 개별 ID·종류, 촬영 시각과 광학 프레임을 보존한 기준점 XYZ | 내려놓기·이탈·정지·미보유 확인 후 관리자가 영상으로 배치를 별도 검증 |
| WRITE · 미리보기 전용 서버 | `task_id`, `step_id`, `operation=WRITE`, 비어 있지 않은 `board_lines` | 경로만 생성하고 `code=PREVIEW_ONLY`를 반환한다. 파지 자세를 읽거나 장비를 호출하지 않는다. |
| WRITE · 실기 | 미리보기와 같다. 마카 자리와 보드는 로봇의 실측 설정을 쓴다 | 답까지 쓰기 시작, 마카 반납, 이탈·정지·미보유를 확인하면 `OK`. 글씨는 확인하지 않는다. 중단 시 보유 상태 보고 |
| RECOVER | `task_id`, `step_id`. 물체를 들고 있어도 받는다 | 그리퍼 `OPEN`, 홈 도착, 정지를 확인하면 `OK`. 열린 것을 확인하지 못하면 홈으로 가지 않는다 |
| RETREAT | 사전에 정의한 대기 구역 ID | 후퇴와 정지 확인 |

`FETCH_ITEM`·`RETURN_ITEM`의 피드백은 OBSERVING → GRASPING → MOVING → PLACING → VERIFYING → RETREATING 중 실제로 수행한 단계다. MOVING과 PLACING은 물건을 든 뒤에만 보낸다. 지원하지 않는 동작·품목은 움직이지 않고 `NOT_IMPLEMENTED`, 구역·품목·ID가 잘못된 목표는 `INVALID_GOAL`, 배치 근거가 없으면 `VERIFY_FAILED`를 반환한다. 종료 뒤 로봇 상태는 결과와 같은 장비 값으로 만들며 `OK`이면 `READY`, `can_execute=true`다.

`WRITE`의 피드백은 (보드에 글씨가 있으면 WIPING →) GRASPING → MOVING → WRITING → WRITING_ANSWER → PLACING → VERIFYING → RETREATING이다. WRITING_ANSWER는 마지막 줄(답)을 쓰기 시작할 때 보내며, 작업 관리자는 이때 해설을 읽게 한다. WIPING은 처음 지우기 직전에 한 번 보내며, 작업 관리자는 “기존 판서를 지울게요.”라고 말하게 한다. `TaskState.stage`에는 WRITE → (WIPING →) WRITING → RETREATING으로 나온다. 판서를 지원하지 않는 제어 방식은 `NOT_IMPLEMENTED`를 반환한다.

`RECOVER`의 피드백은 RECOVER_OPEN → RECOVER_HOME이며 `TaskState.stage`에 그대로 나온다.

**인수인계와 제안의 경계** — 팀원이 명시한 내용은 SVG 미리보기, `WRITE`의 `PREVIEW_ONLY` 반환, 실기 미동작이다. 아래 예시의 필수 필드, ROS 액션 종료 상태와 결과 코드 매핑은 협의용 제안이다. 기존 액션에 중복 명령 토픽을 추가하지 않는다.

```yaml
# 미리보기 전용 서버에 보낼 목표 예시
task_id: t-02
step_id: write-01
operation: WRITE
board_lines: ["3x-2=2x+7", "3x-2x=7+2", "x=9"]
---
# 같은 목표의 ExecuteMotion 결과 예시
code: PREVIEW_ONLY
detail: "SVG 경로 생성 완료 · 실기 미실행"
```

| 현재 목표의 종료 조건 | 작업 관리자 처리 |
| --- | --- |
| 미리보기 전용 서버에서 ROS 종료 상태 `SUCCEEDED`와 결과 `PREVIEW_ONLY` | `TaskState.phase=PREVIEWED`로 종료하고 결과 코드를 보존한다. 다음 동작이나 자동 재시도를 요청하지 않는다. |
| 실기 요청에 `PREVIEW_ONLY`가 오거나 미리보기에서 예상 밖의 `OK`가 옴 | 모드 불일치로 보류한다. 장비 상태를 확인하기 전 후속 실행을 막는다. |
| 취소·실패·이전 목표의 결과 | 해당 취소·실패 처리를 우선한다. 늦은 결과와 SVG로 상태를 덮어쓰지 않는다. |
| 실기에서 `SUCCEEDED`와 `OK` | 로봇이 마카 반납까지 확인한 결과이므로 `SUCCEEDED`로 끝낸다. 판서 결과를 카메라로 검증하는 단계는 아직 없다. |

시험과 실기 서버는 동시에 같은 액션 이름으로 실행하지 않는다. 배포 시 서버의 동작 모드를 명시적으로 맞춘다. 모드를 확인할 수 없으면 목표를 보내지 않는다. 누락된 파지 정보만으로 미리보기 모드를 추론하지 않는다. 미리보기의 미관측 장비 필드는 실제 정지·파지 상태의 근거로 쓰지 않는다.

`TRANSFER`에서 작업 관리자는 대상·구역·관측 ID와 `grasp_valid=true`, 촬영 시각(`header.stamp ≥ not_before`), 프레임, 유한한 XYZ와 양의 광학축 깊이 Z를 확인한다. `Scene.header`를 목표의 `grasp_pose.header`에, 후보의 `grasp_pose.position`을 `grasp_pose.pose.position`에 그대로 넣고 회전은 단위 회전으로 채운다. 로봇은 촬영 시각의 TF로 점을 변환하고 품목별 자세와 도구 보정을 적용한다. 대상·목적지·동작 조건을 독립적으로 검사하고 변환 불가, 미지원 동작, 필수값 누락은 거절한다. VIEW·RETREAT는 기본 자세를 사용하지 않는다.

**교재·필기구 이송 종료** — 잡기 전 취소는 목표 종료·정지·미보유를 확인한 뒤 `CANCELED`로 처리한다. 물체를 들었다면 일반 취소·일반 실패 시 검증된 조건에서만 같은 목표 안에서 내려놓고 이탈한다. 목표 종료, 내려놓기·이탈 확인, `motion_stopped=true`, 빈 `held_object_id`, `gripper_state=OPEN`이 모두 확인되어야 각각 `CANCELED`·`FAILED`로 끝낸다. 정상 이송도 같은 물리적 완료 조건이 필요하다. 결과 필드만으로 배치 확인을 대체하지 않는다.

비상·보호 정지, 로봇 단절, 파지 불명, 안전하게 놓을 수 없거나 이탈을 확인하지 못한 경우에는 `BLOCKED`가 우선이며 자동 이동·개방을 금한다. 상태 판정은 작업 관리자가 수행한다. 로봇 서버의 결과 보고 방식과 안전 절차는 실기 전에 합의한다.

## 5. 화면 없이 맞춰 볼 예시

아래는 모의 노드가 교환할 값의 예시다. 표시하지 않은 필드는 생략했다. 실제 장비를 호출하는 명령은 포함하지 않는다.

```yaml
# /assistant/task/submit 요청과 응답
request: {request_id: req-02, source: VOICE, text: "이 문제 풀이를 써 줘"}
response: {accepted: true, task_id: t-02, code: OK}
---
# /assistant/task/state
session_id: s-01
task_id: t-02
intent: SOLVE
phase: WAITING_USER
observation_id: obs-07
prompt_id: p-01
question: "어떤 문제를 풀까요?"
choices:
  - {choice_id: q2, label: "2번"}
  - {choice_id: q3, label: "3번"}
---
# /assistant/task/answer 요청
task_id: t-02
prompt_id: p-01
choice_id: q3
---
# 번호 선택 뒤 같은 작업의 풀이 전 확인 예시. 한 문항만 있어도 이 질문은 필요하다.
task_id: t-02
intent: SOLVE
phase: WAITING_USER
observation_id: obs-07
problem_number: "3"
problem_text: "2x+3=11"
prompt_id: p-02
question: "3번, 2x 더하기 3은 11, 맞나요?"
choices:
  - {choice_id: confirm, label: "맞아요"}
  - {choice_id: retry, label: "아니에요"}
---
# /assistant/task/answer 요청 예시. 거절하면 다시 촬영하거나 번호를 묻는다.
task_id: t-02
prompt_id: p-02
choice_id: confirm
```

| 코드 예시 | 작업 관리자 동작 |
| --- | --- |
| BUSY · ID_CONFLICT · STALE_PROMPT · INVALID_CHOICE | 기존 작업을 유지하고 거절 사유를 입력기에 반환 |
| INVALID_REQUEST | `request_id` 또는 요청문이 비어 있어 거절 |
| ALREADY_FINISHED | 이미 종료된 작업의 취소 요청 |
| MODE_MISMATCH | 미리보기에서 PREVIEW_ONLY 이외의 성공 결과를 받거나 실기에서 PREVIEW_ONLY를 받아 BLOCKED |
| OPERATOR_STOPPED | 로봇 PC의 작업자가 확인을 거절하거나 멈춤. 정지·미보유를 확인하면 FAILED |
| RETURN_MODE_MISMATCH | 가져온 제어 방식과 달라 반납하지 않음. 기록이 없으면 찾아서 반납 |
| ALREADY_IN_PLACE | 물건이 이미 목적지에 있어 로봇이 옮기지 않음. 로봇 서버만 보내며 해당 품목을 완료로 처리 |
| MOTION_INHIBITED | 동작은 끝났으나 재시작이 차단돼 성공으로 인정하지 않음 |
| NOT_IMPLEMENTED | 아직 구현하거나 연결하지 않은 기능 |
| SERVER_UNAVAILABLE | 발송 전 대기 중 서버 미발견 |
| SERVER_LOST | 처리 중 AI·비전 서버 소실 또는 재시작 |
| GOAL_REJECTED | 서버가 목표를 명시적으로 거절 |
| ACTION_FAILED | 사유 코드 없는 비정상 종료 또는 통신 예외. 발송 후 로봇 상태 불명은 BLOCKED 우선 |
| ROBOT_LOST | 04단계 신설 예정. 로봇 목표 발송 후 서버 소실로 결과 불명. 취소 중에도 BLOCKED |
| NOT_FOUND · INVALID_DEPTH · STALE_OBSERVATION · TF_UNAVAILABLE | 목표 좌표 폐기, 재관측 또는 사용자 확인 |
| PAGE_UNREADABLE | 한 번 다시 촬영하고, 또 실패하면 책을 바로 놓아 달라고 음성으로 안내 |
| API_ERROR · CHECK_FAILED · UNSUPPORTED_GLYPH · BOARD_OCCUPIED | 판서 보류, 사유 표시 |
| EMPTY_BOARD_LINES · BOARD_BOUNDS_EXCEEDED · SVG_ERROR | 각각 빈 수식, 판서 영역 초과, SVG 생성 실패를 표시한다. 실기 명령을 보내지 않는다. |
| GRIP_UNCERTAIN · SAFETY_STOP · DRIVER_LOST | 후속 동작 차단, 장비와 물체 안전 상태 확인 |

## 6. 개념 ID

중학 수학 1-1 기준 43개이며 HMI·DB 담당이 만든 초안이다. 교재 목차와 아직 대조하지 않았다. 합의한 뒤에는 ID를 바꾸지 않고 추가만 한다.

| 단원 | ID와 뜻 |
| --- | --- |
| 이전에 배운 내용 | `divisor_multiple` 약수와 배수 · `fraction_add` 분수의 덧셈과 뺄셈 · `fraction_mul` 분수의 곱셈과 나눗셈 · `ratio` 비와 비율 |
| 소인수분해 | `prime` 소수와 합성수 · `power` 거듭제곱 · `prime_factorization` 소인수분해 · `divisor_count` 소인수분해로 약수 구하기 · `gcd` 최대공약수 · `lcm` 최소공배수 |
| 정수와 유리수 | `signed_number` 양수와 음수 · `number_types` 정수와 유리수의 분류 · `number_line` 수직선 · `absolute_value` 절댓값 · `compare` 수의 대소 관계 · `add` 유리수의 덧셈 · `subtract` 유리수의 뺄셈 · `calculation_laws` 교환법칙과 결합법칙 · `multiply` 유리수의 곱셈 · `signed_power` 음수의 거듭제곱 · `distributive` 분배법칙 · `divide` 역수와 유리수의 나눗셈 · `mixed_calculation` 혼합 계산 |
| 문자와 식 | `variable` 문자를 사용한 식 · `omit_sign` 곱셈·나눗셈 기호의 생략 · `substitute` 대입과 식의 값 · `linear_expression` 다항식과 일차식 · `like_terms` 동류항 · `expression_multiply` 일차식과 수의 곱셈·나눗셈 · `expression_add` 일차식의 덧셈과 뺄셈 |
| 일차방정식 | `equation_meaning` 방정식과 항등식, 해의 뜻 · `equality_property` 등식의 성질 · `transpose` 이항 · `solve_equation` 일차방정식의 풀이 · `solve_complex` 괄호·분수·소수가 있는 일차방정식 · `word_problem` 일차방정식의 활용 |
| 좌표평면과 그래프 | `coordinate` 순서쌍과 좌표 · `quadrant` 사분면 · `read_graph` 그래프의 해석 · `direct_proportion` 정비례 관계 · `direct_graph` 정비례 관계의 그래프 · `inverse_proportion` 반비례 관계 · `inverse_graph` 반비례 관계의 그래프 |
