# 04-4 · HMI·DB 연동 개발 요청

**v1.0 · 2026-12-29 · 기준 main@493f7cd · [ROS 2 통신 v0.9](../../ros2_communication.md)**

학생 웹에서 **수학책 요청 → 펜과 지우개 요청 → 세 물품 정리**를 한 세션으로 진행하고, 관리자 PC에서 같은 작업의 진행 상황과 중단 원인을 확인할 수 있게 해 주세요. 화면 배치와 구현 방법은 HMI 담당자가 정하면 됩니다.

| 우선순위 | 요청 범위 | 완료 기준 |
| --- | --- | --- |
| 1차 통합 | Cyclone DDS 전환, 웹 명령 문장, `FETCH` 품목 표시, 질문·오류·DB 기록 | PM 모의 작업 관리자와 학생 웹·관리자 PC에서 같은 작업을 확인 |
| 병행 개발 | 관리자 전용 `BLOCKED` 복구 화면과 HMI 단독 모의 복구 | 실행 전 안내와 진행·거절·중단·완료 화면 검증 |
| 연동 후 검증 | AI의 배열 송신, PM의 복구 서비스, 로봇의 복구 동작 보고 | 담당 파트가 제공한 기능별로 연동 결과를 따로 보고 |

## 1. 학생 웹과 관리자 PC

[학생 웹 버튼과 문장 예시](../../../src/assistant_hmi/web/index.html)의 표시 문구와 실제 전송값을 함께 맞춰 주세요. 기존 `/assistant/task/submit`으로 요청문을 한 번씩 보냅니다.

| 화면 | 보낼 문장 | 기대 결과 |
| --- | --- | --- |
| 책 꺼내기 | 수학책 주세요 | `FETCH` · 수학책 |
| 텍스트 입력으로 복수 품목 시험 | 펜과 지우개 주세요 | `FETCH` · 펜 → 지우개 |
| 정리하고 끝내기 | 정리해 주세요 | `CLEANUP` · 같은 세션에서 가져온 물품 정리 |
| 풀이 안내 예시 | 3번 풀어 주세요 | 현재 AI의 `SOLVE` 문장 |

- **표시 이름** — `math_book`은 수학책, `pen`은 펜, `eraser`는 지우개입니다. 기존 `mechanical_pencil`은 샤프로 유지합니다. `FETCH`는 ‘물품 가져오기’로 표시하고 기존 `PREPARE` 지원도 유지합니다.
- **진행 상태** — 웹과 PC 모두 `/assistant/task/state`의 `current_object_id`, `completed_ids`, `unresolved_ids`로 현재·완료·미확인 품목을 구분합니다. 고정된 세 품목을 항상 표시하면 수학책 한 권만 요청해도 다른 품목이 대기 중으로 남습니다. 해당 작업에서 확인된 품목만 표시하고 이전 작업의 표시를 섞지 마세요.
- **품목 목록의 출처** — `class_ids`는 AI → 작업 관리자 간 [InterpretRequest 결과](../../ros2_interfaces.md)에만 추가됐습니다. `TaskState`에는 전체 요청 목록이 없습니다. HMI에서 해석 액션을 다시 부르거나 `detail`·요청문을 파싱하지 마세요. 첫 화면부터 전체 대기 목록이 필요하면 PM과 필드를 별도 협의합니다.
- **사용자 응답** — `SELECT_ITEM`·`CLOSE_BOOK`에서는 현재 질문과 선택지를 보여 주고 `task_id`·`prompt_id`·`choice_id`를 `/assistant/task/answer`로 보냅니다. `WAIT_ROBOT_READY`에서는 답변 버튼을 없애고 ‘안전 확인 대기 중’과 취소를 표시합니다. `RETREATING`은 ‘로봇이 물러나는 중’으로 표시합니다.
- **DB** — 기존 `session_id`와 `task_id`로 웹·음성 요청을 연결하고 `FETCH` 의도, 품목별 결과와 오류가 이력에 남는지 확인합니다. 같은 상태가 주기적으로 재발행되거나 재접속해도 작업·이벤트가 중복되면 안 됩니다. 모의 시험은 `MOCK`으로 유지합니다.

확인할 코드 · [상태 변환](../../../src/assistant_hmi/assistant_hmi/service.py) · [학생 웹](../../../src/assistant_hmi/web/app.js) · [관리자 화면](../../../src/assistant_hmi/assistant_hmi/operator_view.py) · [표시명](../../../src/assistant_hmi/assistant_hmi/operator_widgets.py) · [DB 기록](../../../src/assistant_hmi/assistant_hmi/records.py)

## 2. 오류 안내와 관리자 복구

**`BLOCKED` 안내를 개별 오류 문구보다 우선**해 주세요. 학생에게는 “로봇에 가까이 가지 말고 관리자에게 알려 주세요”를 표시합니다. 관리자 PC에는 작업 ID·중단 단계·코드·상세 사유·마지막 장비 상태 수신 시각을 표시합니다.

| 상태·코드 | 화면 처리 |
| --- | --- |
| `INVALID_ITEMS` · `NO_RECORD` | 요청 품목을 확인할 수 없음 · 이 세션에 정리할 물품 기록이 없음 |
| `ZONE_OCCUPIED` · `VERIFY_FAILED` | 놓을 곳이 차 있음 · 배치 확인 실패. 완료로 표시하지 않음 |
| `CANCELING` · `CANCELED` | 취소 진행과 실제 취소 완료를 구분. 일반 취소 접수 후에도 로봇이 움직일 수 있음을 안내 |
| `ROBOT_LOST` · `SAFETY_STOP` · `GRIP_UNCERTAIN` · `STOP_UNCONFIRMED` | 현장 확인 안내. 로봇 오류에 AI 재요청이나 일반 취소로 보류를 풀라는 안내를 표시하지 않음 |

[04-2 관리자 복구 요청서](04-2_BLOCKED_복구_및_HMI_연동_제안.md)의 실행 조건과 안내 문구를 그대로 적용해 주세요. 관리자 직접 확인 후 **복구 실행 한 번 → 그리퍼 개방 확인 → 홈 복귀·정지 확인** 순서입니다. 학생 웹에는 복구 버튼을 제공하지 않습니다.

- 지금은 [HMI 단독 모의 모드](../../../src/assistant_hmi/assistant_hmi/mock_manager.py)에서 복구 흐름을 시험합니다. 기존 모의 `BLOCKED → 일반 취소 → CANCELED` 동작과 시험도 새 흐름에 맞춥니다. 별도 승인 단계나 사전 안내에 없는 제한을 추가하지 않습니다.
- **PM 연동 대기** — `/assistant/task/recover`와 `RecoverTask.srv`는 아직 없습니다. `--manager` 모드는 서비스 없이도 시작되어야 하며, 복구 요청은 ‘작업 관리자 복구 서비스 미연결’로 표시합니다. 기존 취소 호출로 대신하지 않습니다.
- 서비스 제공 후 현재 `task_id`로 한 번만 요청합니다. 수락과 복구 완료를 구분하고, PM이 제공하는 복구 단계·완료 신호로 판단합니다. 중단된 작업은 `FAILED`로 남으므로 일반 `FAILED`만 보고 복구 성공으로 추정하지 않습니다. HMI가 직접 장비를 구동하거나 안전 정지를 해제하지 않습니다.

## 3. 통신 환경과 현장 연결 전 시험

[팀 Cyclone DDS 설정](../../cyclonedds.md)에 따라 [ros_node.py](../../../src/assistant_hmi/assistant_hmi/ros_node.py)와 [ros.yaml](../../../src/assistant_hmi/config/ros.yaml)을 맞춰 주세요. 현재 실행기는 `rmw_fastrtps_cpp`를 강제로 설정합니다.

- `rmw_cyclonedds_cpp`를 사용하고 Fast DDS 전용 XML 주입과 Discovery Server 필수 검사를 해제합니다. 기본은 도메인 `52`와 `LOCALHOST`, `--team`은 도메인 `50`, `--network`는 `SUBNET`으로 구분합니다. 네트워크 모드의 팀 지정 피어와 Cyclone DDS 설정은 유지합니다.
- 모의 로봇 상태는 `/assistant/test/robot/state`, 실제 장비 상태는 `/assistant/robot/state`입니다. 시험 설정에서만 `robot_topic`을 바꿉니다. 작업 상태는 양쪽 모두 `/assistant/task/state`입니다. 상태가 끊기면 마지막 READY를 계속 표시하지 않습니다.
- 최신 공통 패키지와 작업 관리자를 다시 빌드한 뒤 아래 두 명령을 저장소 루트의 별도 터미널에서 실행합니다. PM이 이미 같은 도메인에서 작업 관리자를 실행 중이라면 두 번째 명령만 사용하세요.

```bash
# 터미널 A · PM 작업 관리자와 모의 관측·로봇 서버
bash src/assistant_hmi/run_manager.sh mock:=true book_test:=true

# 터미널 B · HMI 백엔드
bash src/assistant_hmi/run_server.sh --manager
```

**인수 시험** — 수학책만 요청했을 때 펜·지우개가 대기 목록에 남지 않는지, 이어서 펜·지우개를 요청하고 정리했을 때 같은 세션에서 세 물품 모두 완료되는지 확인합니다. 웹과 PC의 결과, DB 중복 여부, 모의 복구 성공·실패 화면을 공유해 주세요.

현재 AI 송신부는 `detail`에 품목을 보내므로 실제 AI 연동은 [04-3 배열 전환](04-3_FETCH_품목_배열_전환_수정_개발_요청서.md) 이후 별도로 재시험합니다. 그전에도 위 `mock` 시험은 진행할 수 있습니다. 실기 구동과 학생 전환 기능 추가는 이번 요청 범위에서 제외합니다.
