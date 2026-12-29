# PM 수정 개발 요청 04-3 · FETCH 품목 목록을 class_ids 배열로 전환

**요청서 v1.0 · 2026-12-29 · ROS 2 Jazzy · Cyclone DDS**

## Claude에게 요청하는 작업

[04단계 작업 관리자](04_교재_준비_정리_및_로봇_비전_연동_개발_요청서.md)는 이미 `FETCH`를 처리합니다. **`InterpretRequest.Result`에 `string[] class_ids`를 추가하고, PM 측에서 품목을 읽는 경로를 `detail` 문자열에서 이 배열로 전환해 주세요.** 모의 입력과 자동 시험도 수정하고 빌드·검증 결과를 보고해 주세요.

04 v1.1의 공통 인터페이스 변경 보류와 `detail` 임시 파싱 지침은 이 요청으로 대체합니다. 기존 교재 이송 순서, 세션·정리, 취소·정지 판정은 유지합니다. 모델의 최종 분류명이 바뀌어도 배열 형식은 유지할 수 있습니다.

- **작업 전** — [개발 지침](../agent.md)과 `git status -sb`를 확인하세요. 작성 기준은 `ef002e4` 위에 있는 로컬 04단계 구현입니다. `items.py`·`item_flow.py`·`test_book.py` 등 미추적 파일과 기존 수정분을 보존하세요. 해당 구현이 없는 작업 트리라면 04단계 소스가 있는지 먼저 확인하세요.
- **직접 수정** — `assistant_interfaces`의 해석 액션, `assistant_manager`의 수신·설정·시험, 해당 통신 문서와 README입니다.
- **팀 연동** — AI 담당자가 송신부를 전환합니다. HMI와 로봇 담당자에게 필요한 변경은 5절에 구분했습니다. 다른 파트의 구현, 브링업, 실물 장비 실행, 커밋·푸시는 이번 작업에서 제외합니다.

## 1. 액션 변경

액션 이름은 `/assistant/ai/interpret`입니다. [InterpretRequest.action](../../../src/assistant_interfaces/action/InterpretRequest.action)의 **Result**에서 `problem_number` 다음에 한 필드를 추가합니다. Goal·Feedback과 기존 필드를 유지합니다.

```text
string task_id
string step_id
string text
---
string intent
string subject
string problem_number
string[] class_ids
assistant_interfaces/Choice[] choices
string code
string detail
---
string stage
```

| 요청 | 의도 | `class_ids` | 작업 관리자의 처리 |
| --- | --- | --- | --- |
| 수학책 주세요 | `FETCH` | `["math_book"]` | 교재 한 권을 기존 순서로 이송 |
| 펜과 지우개 주세요 | `FETCH` | `["pen", "eraser"]` | 펜 다음 지우개만 이송 |
| 정리해 주세요 | `CLEANUP` | `[]` | 현재 세션에서 가져온 물품을 원래 위치로 복귀 |
| 수학 공부 준비해 줘 | 기존 모의 `PREPARE` | `[]` | YAML 과목별 준비 목록 사용. 현재 실제 AI는 이 문장을 `UNKNOWN`으로 해석 |

시연 문장은 **“수학책 주세요” → “정리해 주세요”**로 통일합니다. 실제 AI가 반환한 `FETCH`를 `TaskState.intent`에도 그대로 유지합니다. 나머지 의도는 빈 배열을 보내고, 수신부는 `FETCH`에서만 배열을 읽습니다. `detail`은 설명과 오류 사유에만 사용합니다.

[공통 CMake 설정](../../../src/assistant_interfaces/CMakeLists.txt)에 해당 액션은 이미 등록돼 있습니다. 새 액션·서비스·토픽을 추가하지 않습니다. [Observe.Goal.class_ids](../../../src/assistant_interfaces/action/Observe.action)는 현재 관측의 필터, [ExecuteMotion.Goal.class_id](../../../src/assistant_interfaces/action/ExecuteMotion.action)는 현재 이송할 한 종류입니다. 둘 다 기존 형식과 매핑을 유지합니다.

## 2. PM 코드 수정 위치

| 파일 | 수정할 내용 |
| --- | --- |
| [action_worker.py](../../../src/assistant_manager/assistant_manager/action_worker.py) | `on_result()`가 모든 Result 필드를 `Outcome.data`로 복사합니다. 기존 액션 클라이언트를 재사용하고 새 필드가 전달되는지 시험합니다. |
| [task_logic.py](../../../src/assistant_manager/assistant_manager/task_logic.py) | `self.item_text`를 품목 배열로 교체합니다. 새 요청마다 비우고 현재 단계의 성공한 `FETCH` 응답에서만 `outcome.data["class_ids"]`를 복사합니다. `after_interpret()`부터 `start_items()`까지 연결하고 이전 응답이 선택지·다음 요청에 섞이지 않게 합니다. |
| [item_flow.py](../../../src/assistant_manager/assistant_manager/item_flow.py) | `ItemFlow.begin()`에서 배열을 받아 `read_items()`에 전달합니다. `CLEANUP`은 계속 세션 기록을 사용합니다. `fetch()`·`tidy()`와 관측·이송 순서를 보존합니다. |
| [items.py](../../../src/assistant_manager/assistant_manager/items.py) | `read_items()`의 쉼표 분리를 제거합니다. 배열 전체를 검사하고 ID별 앞뒤 공백 정리 → `ai_ids` 대응 → 최초 순서 기준 중복 제거 순으로 처리합니다. `PREPARE`의 과목별 설정과 `robot_id` 변환은 유지합니다. |
| [worker.py](../../../src/assistant_manager/assistant_manager/worker.py) | `REQUEST_FIELDS`·`OPTIONAL_FIELDS`·`check_mock()`·`MockWorker.interpret()`를 맞춥니다. `class_ids`는 문자열 목록으로 검사해 `Outcome.data`에 넣고 생략 시 빈 목록으로 처리합니다. `detail`의 설명·오류 전달은 유지합니다. |
| [manager.yaml](../../../src/assistant_manager/config/manager.yaml) | `mock.requests`의 품목 문자열을 아래 배열로 교체합니다. 기존 `PREPARE`와 짧은 정리 문장, 기존 회귀 시험용 문장은 유지합니다. |

```yaml
# mock.requests 아래의 두 항목
fetch_book: {text: "수학책 주세요", intent: FETCH, class_ids: ["math_book"]}
fetch_two: {text: "펜과 지우개 주세요", intent: FETCH, class_ids: ["pen", "eraser"]}
```

**오류 처리** — ROS 종료 상태가 `SUCCEEDED`이고 `code=OK`일 때만 품목을 처리합니다. `FETCH` 목록이 없거나 비었거나, 공백 항목·미등록 품목·구역 설정 누락이 있으면 기존 `FAILED / INVALID_ITEMS`로 종료합니다. 첫 관측·동작 전에 목록 전체를 검증합니다. `["pen,eraser"]`도 잘못된 단일 ID입니다. 일부만 실행하거나 `detail` 또는 기본 준비 목록으로 대체하지 않습니다. 해석 액션 자체가 실패하면 원래 오류 코드와 설명을 보존합니다.

## 3. 인수 시험

| 시험 | 통과 기준 |
| --- | --- |
| 배열과 설명 분리 | `class_ids=["pen","eraser"]`, `detail="math_book"`이면 펜과 지우개만 처리합니다. 빈 배열에 `detail="math_book"`만 있어도 동작하지 않습니다. |
| 발화 순서와 중복 | `["eraser","pen","eraser"]`는 지우개 → 펜 순으로 한 번씩 처리합니다. 동일 품목의 별칭 중복도 확인합니다. |
| 오류와 이전 값 | 빈 배열·공백·미등록 혼합·쉼표를 포함한 ID·품목 없는 `FETCH` 선택을 시험합니다. 이전 요청의 물품을 가져오지 않고 `Observe`·`ExecuteMotion` 요청이 모두 0건이어야 합니다. |
| 실제 액션 전달 | 시험용 `InterpretRequest` 서버에서 배열을 반환해 `ActionWorker` → `TaskLogic` → `ItemFlow`까지 검증합니다. `detail`만 채운 시험으로 대체하지 않습니다. |
| 왕복과 회귀 | 한 세션에서 수학책 → 펜과 지우개 → 정리를 요청해 세 물품의 원위치 복귀를 확인합니다. 모의 `PREPARE`, 기존 풀이·선택·취소·단절·`BLOCKED` 시험도 유지합니다. |

[test_items.py](../../../src/assistant_manager/test/test_items.py)의 `read_items` 입력과 `bench.finish`, [test_book.py](../../../src/assistant_manager/test/test_book.py)의 `Table(details=...)`·복수 품목·오류 입력을 배열로 바꿉니다. 빈 배열은 ROS 파라미터 타입 추론에 의존하지 않고 필드 생략이나 직접 만든 빈 Result로도 검증합니다. [test_hybrid.py](../../../src/assistant_manager/test/test_hybrid.py)의 시험 서버를 활용하고 실제 AI 연동 시험은 별도로 남깁니다.

## 4. 전환 순서와 검증 명령

1. PM은 새 정의와 수신부를 격리된 시험 환경에서 빌드합니다. 팀 통합 환경은 양쪽이 준비될 때까지 기존 버전을 유지합니다.
2. AI 송신부 변경 전에도 모의 시험과 시험용 액션 서버 검증을 완료합니다. 실제 AI가 여전히 `detail`만 보내면 해당 연동은 전환 대기로 기록합니다. 시험을 삭제하거나 성공으로 간주하지 않습니다.
3. AI 변경이 반영되면 호스트와 AI 컨테이너에서 같은 액션 정의로 의존 패키지를 재빌드합니다. 새 터미널에서 설치 환경을 적용하고 관련 노드를 재시작합니다. 양쪽의 `ros2 interface show` 결과를 대조한 뒤 전체 시험을 실행합니다. 구·신규 정의를 섞어 배포하지 않습니다.

저장소 루트에서 실행합니다. 아래 도메인 번호는 예시이며 실제 장비와 분리합니다.

```bash
source /opt/ros/jazzy/setup.bash
export RMW_IMPLEMENTATION=rmw_cyclonedds_cpp
export ROS_DOMAIN_ID=77 ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST
unset ROS_DISCOVERY_SERVER ROS_SUPER_CLIENT ROS_STATIC_PEERS ROS_LOCALHOST_ONLY CYCLONEDDS_URI
colcon build --symlink-install --packages-up-to assistant_manager assistant_ai
source install/setup.bash
ros2 interface show assistant_interfaces/action/InterpretRequest

# AI 담당자 변경 전에도 실행할 품목·모의 왕복 시험
python3 -m pytest -q src/assistant_manager/test/test_items.py src/assistant_manager/test/test_book.py -k 'not test_launched_book_test or mock'

# AI 송신부 전환 후 실제 해석 노드와 모의 로봇의 왕복, 전체 회귀 시험
python3 -m pytest -q 'src/assistant_manager/test/test_book.py::test_launched_book_test[hybrid]'
colcon test --packages-select assistant_manager --event-handlers console_direct+
colcon test-result --test-result-base build/assistant_manager --verbose
```

수동 연동 시 `ros2 launch assistant_ai ai.launch.py voice:=false`와 `ros2 launch assistant_manager manager.launch.py hybrid:=true book_test:=true`를 별도 터미널에서 실행합니다. 현재 launch는 `book_test:=true`일 때 모의 서버를 함께 실행합니다. 관측·로봇 이름은 `/assistant/test/` 아래로 유지합니다.

## 5. 팀 전달 및 완료 보고

- **AI 담당** — [ai_node.py](../../../src/assistant_ai/assistant_ai/ai_node.py)의 `on_interpret()`에서 `result.class_ids = items`로 보내고 `result.detail = ','.join(items)`를 제거합니다. 새 정의로 빌드한 AI 환경에서 단일·복수·정리 응답을 확인합니다.
- **HMI 담당** — [학생 화면](../../../src/assistant_hmi/assistant_hmi/service.py)과 [관리자 화면](../../../src/assistant_hmi/assistant_hmi/operator_view.py)에 `FETCH`와 `pen` 표시를 반영합니다. `pen`과 `mechanical_pencil`을 임의로 합치지 않습니다. 해석 액션의 배열이 `TaskState`에 자동 전달되지는 않으므로 전체 요청 목록 표시 방식은 별도 협의합니다.
- **로봇 담당** — 현재 `math_book`·`pen`·`eraser`의 종류 ID 대응만 확인합니다. 물체별 이송과 경로 로직은 유지합니다.
- **PM 문서** — 구현과 함께 [인터페이스 정의](../../ros2_interfaces.md), [통신 설계](../../ros2_communication.md), [작업 관리자 README](../../../src/assistant_manager/README.md)와 04의 임시 규칙·실행 예시를 맞춥니다. [버전 관리 지침](../agent.md)에 따라 이미 공유한 문서의 첫 수정에서만 버전을 올립니다.
- **완료 보고** — 수정 파일, 빌드 및 시험 명령, 통과·실패·미실행 건수, 실제 수신한 배열과 이송 순서, 남은 팀별 작업을 정리합니다. PM 측 검증 완료와 실제 AI 연동 완료를 구분합니다.
