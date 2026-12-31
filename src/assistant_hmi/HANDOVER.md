# HMI에서 다른 담당에게 전달할 사항

2026-12-30 · `main@d2cfe55` 코드 기준. HMI 쪽은 아래 연결을 받을 준비가 되어 있고, 없어도 켜진다.

## 먼저 볼 것

웹과 음성의 가져오기·정리 요청은 이제 실제 로봇까지 코드로 이어진다(`voice_robot.launch.py`, `robot_server.bash`). **실물로는 아직 확인하지 않았다.** 아래 표에서 로봇 제어 1·2번과 PM 1번은 끝난 일이다.

## 로봇 제어

| 순서 | 부탁할 것 | 이유 |
| --- | --- | --- |
| 1 | `/assistant/robot/execute`(`ExecuteMotion`)를 받아 물건을 옮기는 노드. `TRANSFER`와 `RETREAT` 두 가지 | 이것이 있어야 웹·음성 요청으로 로봇이 움직인다. `robot_mode.py`의 할 일을 불러 쓰는 방법도 있다. |
| 2 | `/assistant/robot/state`(`RobotState`)를 1초마다 발행 | 관리자 앱의 로봇·그리퍼 표시에 쓴다. 3초 동안 안 오면 ‘연결 끊김’으로 보인다. |
| 3 | 복구 동작: 그리퍼 열기 → 열림 확인 → 홈 → 정지 확인 | 관리자 앱의 복구 버튼이 PM을 거쳐 부른다. |
| 4 | (여유가 되면) 파지점과 이동 경로 발행 | RViz로 보여 줄 수 있다. 이름과 형식은 함께 정한다. |

- `robot_mode.py`의 할 일에 **책 정리(`book_return`)가 없다.** “정리해 주세요”에는 필요하다. 모드 2의 `mode2.py book return`은 이미 받으므로 목록에 추가하면 된다.
- 책 정리 코드는 `main`(`d2cfe55`)에서 새 방식으로 바뀌었다. 책을 매달아 북엔드 사이에 넣은 뒤 아래 모서리를 축으로 세운다. **시뮬레이션까지만 확인했다.** 실기에서는 `--step`으로 단계마다 확인한다.
- 북엔드 폭은 8cm로 맞춰야 하고, 옆에 세워 두던 책(버질 아블로)은 빼야 한다.
- `segment.py`, `locate.py`, `book_pose.py`, `reach.py`는 바뀌지 않았다. `shelf.py`는 옆 책을 재던 함수 두 개만 빠졌고 `big_plane`은 그대로다.
- 카메라 이름이 두 가지다. 스크립트는 `/camera/camera/…`, AI와 HMI는 `/camera/…`이다. 하나로 정해야 화면과 인식이 같이 된다.

## PM (작업 관리자)

| 순서 | 부탁할 것 | 이유 |
| --- | --- | --- |
| 1 | 실제 `/assistant/robot/execute`, `/assistant/robot/state`, `/assistant/ai/observe`에 연결하는 실행 방법 | 지금은 이름에 `test/`가 없으면 시작하지 않는다. |
| 2 | `/assistant/task/recover`와 `RecoverTask.srv` | 버튼과 화면은 만들어 두었다. 생기기 전까지 ‘복구 서비스 미연결’로 잠긴다. |
| 3 | 채점(`GRADE`)과 힌트(`HINT`)를 시연에 넣을지 결정 | 지금은 `NOT_IMPLEMENTED`로 끝난다. HMI는 모의에서만 끝까지 된다. |
| 4 | `manager.yaml` 모의 문장에 “3번 풀어 주세요”, “공부 준비해 주세요” 추가 | 모의는 글자가 똑같아야 알아듣는데, AI가 쓰는 문장과 다르다. |
| 5 | 채점을 넣는다면 `GradeResult.msg`에 `string page` 추가 | 책을 펼치면 두 쪽이 함께 보이는데 지금은 작업 전체에 쪽수가 하나뿐이라 왼쪽 3번과 오른쪽 3번을 구분하지 못한다. 추가하면 모든 PC에서 `assistant_interfaces`를 다시 빌드해야 한다. HMI는 이미 받을 수 있고, 칸이 없거나 비어 있으면 `TaskState`의 쪽수를 쓴다. |

복구할 때 맞출 값(HMI 제안):

| `phase` | `stage` | 뜻 |
| --- | --- | --- |
| `BLOCKED` | `RECOVER_OPEN` | 그리퍼 여는 중 |
| `BLOCKED` | `RECOVER_HOME` | 홈으로 가는 중 |
| `FAILED` | `RECOVERED` | 복구 완료. 그냥 `FAILED`와 구분한다. |

- 복구 조건에서 `can_execute`는 뺐다. 물건을 잡고 있으면 false라서, 정작 필요할 때 복구를 못 하기 때문이다. 대신 `motion_inhibited`를 본다.
- 작업 관리자 README의 ‘실제 AI 연동 전환 대기’는 지난 내용으로 보인다. AI가 이제 `class_ids`로 보낸다. 확인 후 고치면 된다.

## AI

| 순서 | 부탁할 것 | 이유 |
| --- | --- | --- |
| 1 | `GradeResult.msg`에 `string difficulty`(`LOW`, `MID`, `HIGH`, 모르면 빈 문자열) 추가 | 이해도 계산에 쓴다. HMI는 받을 준비가 됐고 지금은 모두 `MID`로 본다. 메시지가 바뀌면 모든 PC에서 `assistant_interfaces`를 다시 빌드해야 한다. |
| 2 | 채점을 한다면 문항마다 쪽수(`page`, 위 ‘PM’ 5번), 문항 번호, 개념 ID 담기 | 같은 문제는 쪽수와 번호로 찾는다. 쪽수는 ‘왼쪽’이 아니라 교재에 인쇄된 숫자다. 개념 ID는 `config/concepts.yaml`에 있는 것만 쓴다. 목록에 없으면 실력 분석에서 빠진다. |

- AI 상태 토픽 6개(`/assistant/ai/state/<기능>`)는 `main`에 올라와 HMI와 맞췄다(2026-12-31, `023db57`). 카메라가 실제로 켜진 상태는 아직 확인하지 않았다.
- 음성 상태(`/assistant/input/state`)는 이미 맞게 온다. 바꿀 것이 없다.

## 모두

- 시험 도메인은 HMI 기본값이 **52**, 팀 통합은 **50**이다. AI·작업 관리자 README와 `docs/cyclonedds.md`의 예시에 다른 팀이 쓰는 **77**이 남아 있어 바꾸는 것이 좋다.
- HMI 백엔드는 옵션 없이 켜면 실제 로봇의 팀 통신(도메인 50)에 연결하고 기록을 `REAL`로 남긴다. 로봇 없이 볼 때는 `--mock`, 모의 작업 관리자와 시험할 때는 `--test`를 붙인다.
