# M0609 실물 펜 픽업과 판서

실기는 pen_real CLI 또는 /assistant/pen 서비스로 제어한다. GUI는 가상 판서 전용이다.
현재 워크스페이스 루트에서 실행하며 config/pen_real.yaml 및 config/m0609_home.yaml 원본을 읽는다.

## 준비와 읽기 전용 점검

M0609 브링업 1개만 도메인 50에 둔다. RG2는 이 노드가 192.168.1.1 포트 502, 장치 65로 직접 제어한다.
다른 RG2 클라이언트나 자동화는 동시에 사용하지 않는다. /onrobot/sendCommand가 보이면 실행을 차단한다.
현재 PC는 pymodbus 3.6.9를 .venv-rg2에 따로 설치했다. 다른 PC에서 재현하려면 워크스페이스 루트에서
`python3 -m pip install --target .venv-rg2 pymodbus==3.6.9`를 실행한다.
전용 pen_bringup은 RG2 Modbus 드라이버를 중복 실행하지 않는다.

```bash
cd ~/cobot2_ws
source /opt/ros/jazzy/setup.bash
source install/setup.bash
export ROS_DOMAIN_ID=50 RMW_IMPLEMENTATION=rmw_fastrtps_cpp
export PYTHONPATH="$PWD/.venv-rg2:$PYTHONPATH"
ros2 run assistant_robot pen_real --check
```

## 티칭

GripperDA_v1 TCP를 그대로 유지한다. 거치대 위치, 펜의 돌출 길이와 파지 각도가 반복되어야 한다.
티칭 담당자가 각 위치에서 정지한 뒤 해당 이름으로 한 번씩 기록한다.
`--record`는 움직임 없이 현재 Base 좌표를 저장하고 기존 검증 표시를 초기화한다.
예를 들어 거치대의 실제 파지 자세에서만 다음을 실행한다.

```bash
ros2 run assistant_robot pen_real --record pick
```

| 이름 | 기록할 자세 |
|---|---|
| pick | 거치대에서 펜을 잡을 그리퍼 자세 |
| above | 비워 두면 pick 위 50 mm. 별도 기록 시에도 수직 위 50 mm, 동일 자세각 |
| via | 비워 두면 첫 획 위 법선 방향 50 mm. 별도 기록 시 필기 자세각, 평면 위 30 mm 이상 |
| contact | 펜을 동일하게 잡고 여백 안쪽에서 닿는 점 하나와 필기 자세를 기록한다. 현재 예제의 영역 중심 XY는 약 565, 78 mm다. 높이는 추정해서 입력하지 않는다. |

네 점은 경계 추정값이다. P2로 이동해 재측정하지 않는다. SVD로 추정한 법선과 contact의 높이 및 자세를 사용한다.
모서리마다 측정 자세가 다르므로 실제 펜촉 기준 기울기와 이격을 내부 여러 지점에서 확인한다.
보드 XY 경계를 40 mm 안으로 줄이고 P2보다 X가 120 mm 이상 큰 곳에 5:4 영역을 맞춘다.
HOME부터 복귀까지 모든 직선 TCP 구간이 P2 중심 반경 60 mm 구와 1 mm 완충 영역을 지나면 거부한다.
이 반경은 설계 가정이다. 도달 불가 영역 전체나 팔꿈치·장비의 충돌 범위를 나타내지 않는다.
검토 후 필요하면 pen_real.yaml에서 제외 범위를 넓힌다. 예제의 최소 3D 거리는 HOME에서 71.1 mm다.

기존 teaching_points.yaml과 pick_plan.yaml은 자동 복사하지 않는다.
config/pen_real.yaml에 오프셋 적용 폭 open_mm, close_mm, 선택 사항인 파지 폭 held_mm,
검증한 파지력 force_n 및 허용 TCP 범위 minimum, maximum [X,Y,Z] mm를 입력한다.
held_mm이 null이면 파지 폭 비교를 생략한다. contact 기록 시 측정 폭은 출력만 하며 RG2 파지 신호 검사는 유지한다.
설정 또는 펜이 바뀌면 두 검증 표시를 false로 되돌리고 재측정한다.

contact의 필기 각도는 보드 표면 기준 80±3도여야 한다. writing_angle_deg와 writing_angle_tolerance_deg로 설정한다.
거치대의 펜이 수직이라고 가정해 계산하며, 벗어나면 기록과 경로 생성을 거부한다.
grip_pen과 pick_pen은 닫힌 뒤 RG2 파지 신호가 없으면 실패를 반환한다. 이때 그리퍼를 자동으로 열지 않는다.

## 경로 검토와 시험

1. `ros2 run assistant_robot pen_real --plan '1'`로 접촉 목표와 순서를 검토한다.
   직선 경로의 도달성, 특이점, 관절 한계, 손목과 케이블, 거치대, 펜 이동 중 간섭은 자동 검증하지 않는다.
   현장 담당자가 전 구간과 보호 장치, 비상 정지, 펜촉의 기계적 유연성까지 확인한 뒤 verified를 true로 설정한다.
2. 펜을 거치대에 두고 빈 그리퍼로 HOME에서 시작한다.
   `ros2 run assistant_robot pen_real --air '1'`은 **실제로 펜을 집고** 보드에서 5 mm 띄워 경로를 따라간 뒤 반납한다.
3. 이격과 파지, 반납이 모두 확인되면 air_test_passed를 true로 저장한다.
   `ros2 run assistant_robot pen_real --write '1'`은 실물 접촉 동작이다.
   동일 설정과 문자열로 완료한 이격 시험 기록이 필요하다.
   필압 제어 없이 위치만 제어한다. 강성 펜의 과압 또는 보드 변형을 제어할 수 없다.
4. 오류 시 자동 복귀하거나 그리퍼를 풀지 않는다. Ctrl+C는 물리적 비상 정지가 아니다.
   전송 중단이나 통신 오류 시 현장에서 정지 상태와 펜을 확인하고 재시작 전 수동 복구한다.

[OnRobot RG2 매뉴얼](https://onrobot.com/sites/default/files/robot-comp-download/User_Manual_for_DOOSAN_v1.05_EN.pdf)의 상태 레지스터 268과 오프셋 적용 폭 275를 사용한다.

## ROS 2 서비스

기존 브링업을 유지한다. 서버와 호출 터미널에서 위 환경 설정을 적용한다.
서버를 한 번만 시작한다.

```bash
ros2 run assistant_robot pen_server
```

호출 터미널에서 아래 명령을 **각 단계별로 따로** 실행한다. check와 plan은 이동하지 않는다.
record는 해당 자세로 티칭한 후 정지 상태에서만 호출한다. point에는 pick, above, via, contact, p0, p1, p3 중 하나를 지정한다.

```bash
ros2 service call /assistant/pen assistant_interfaces/srv/PenCommand "{command: check}"
ros2 service call /assistant/pen assistant_interfaces/srv/PenCommand "{command: record, point: pick}"
ros2 service call /assistant/pen assistant_interfaces/srv/PenCommand "{command: plan, lines: ['1']}"
```

위의 실측 및 검증 절차를 마친 후 이격 시험을 요청한다. 실제 팔과 그리퍼가 움직인다.

```bash
ros2 service call /assistant/pen assistant_interfaces/srv/PenCommand "{command: air, lines: ['1']}"
```

이격 시험 결과를 확인하고 air_test_passed를 설정한 후 동일 문구로 접촉 판서를 요청한다.

```bash
ros2 service call /assistant/pen assistant_interfaces/srv/PenCommand "{command: write, lines: ['1']}"
```

서비스는 작업 종료 후 success와 message를 반환한다. 작업 중 추가 요청은 BUSY로 거절한다.
호출 터미널의 Ctrl+C는 서버에서 진행 중인 동작을 취소하지 않는다.
실물 제어 서비스는 신뢰하는 ROS 네트워크에서만 사용하고 작업 후 서버를 종료한다.

## 팀 수식 파일로 한 사이클 실행

워크스페이스 루트에서 위 환경 설정 후 `python3 scripts/pen_cycle.py plan`을 실행한다.
scripts/board_lines.yaml이 없으면 origin/main 93678ce의 예제를 복사한 src/assistant_robot/config/cycle_example.yaml을 쓴다.
--file로 별도 파일을 지정할 수 있다. 테스트 토픽 메시지로 실물을 자동 기동하지 않는다.
plan은 미측정 항목이 있어도 명목상 경로를 보여 준다. 성공은 실기 승인과 별개다.
접촉점은 `ros2 run assistant_robot pen_real --record contact`로 정지 상태에서 기록한다.
위의 설정 및 확인 절차를 마치고 pen_server 한 개를 켠 상태에서만 다음 단계를 개별 실행한다.

- `python3 scripts/pen_cycle.py air`로 실제 파지와 5 mm 이격 시험을 한다.
- 시험 결과를 확인하고 air_test_passed를 true로 변경한 뒤 `python3 scripts/pen_cycle.py write`로 같은 문구의 접촉 사이클을 1회 요청한다.

파지 전 2초간 정지한 후 상태를 다시 확인한다. 이때 작업 영역에 손을 넣지 않는다.
실제 파지 실패 시 다음 이동을 중단한다. [예제 경로 그림](../../docs/pen_cycle.png)

### HOME 시작 픽업 시험 및 전체 사이클 (경로 버전 5)

기존 브링업은 유지한다. 실행 중 작업이 없는 상태에서 터미널 2의 이전 pen_server를 종료하고 다시 시작한다.
source ~/cobot2_ws/scripts/pen_env.bash
ros2 run assistant_robot pen_server

터미널 3에서 아래 명령을 단계마다 별도로 실행한다. 다음은 이동 없는 확인이다.
source ~/cobot2_ws/scripts/pen_env.bash
ros2 service call /pen_server/check_pick std_srvs/srv/Trigger '{}'

실기 별도 시험. 각 단계 성공과 현장 상태 확인 후 다음 단계를 실행한다. 전체 판서 전에 별도로 실행할 필요는 없다.
1. 빈 HOME에서 96 mm / 20 N 개방, MoveJ로 펜 위 50 mm, MoveL 수직 하강, 2초 뒤 15 mm / 40 N 파지. 파지 위치에서 멈춘다.
ros2 service call /pen_server/pick_pen std_srvs/srv/Trigger '{}'
2. 파지 위치와 RG2 상태를 확인하고 Base Z로 50 mm 상승한다.
ros2 service call /pen_server/lift_pen std_srvs/srv/Trigger '{}'
3. 펜 위 50 mm에서만 수직으로 내려가 거치대에서 3초 대기 후 개방한다. 수직 상승 후 저장한 HOME 관절각으로 복귀한다.
ros2 service call /pen_server/return_pen std_srvs/srv/Trigger '{}'

전체 write는 HOME에서 시작하며 파지와 상승, 보드 이송, 판서, 거치대 반납과 복귀까지 포함한다.
직접 MoveJ로 낮은 파지점에 진입하면 거치대 옆 35 mm에서 여유 높이가 약 8 mm라 상단 경유 후 수직 하강한다.
실물 check_pick 성공, 테스트 49개 통과. 관절 보간 표본 및 TCP 검사는 팔 전체 충돌이나 작업자 접근을 검출하지 않는다.
실물 이동은 아직 시험하지 않았다. 전체 판서는 contact, held_mm, minimum, maximum 실측 및 새 이격 시험 필요.

### contact 기록을 포함한 첫 사이클

펜을 잡고 거치대 위 50 mm에 있을 때 board_ready는 추정 보드면 중앙 위 50 mm로 80도 자세를 만들어 이동한다.
수동으로 천천히 내려 펜촉을 살짝 대고 record contact를 실행한 뒤 board_back으로 보드에서 띄워 거치대 위로 돌아온다.
두 이동은 P2, TCP 범위, 역기구학 연속성을 표본 검사한다. 팔 전체 충돌은 검사하지 않는다.
속도는 pen_real.yaml의 joint_speed_deg_s, line_speed_mm_s, touch_speed_mm_s로 설정한다.

touch_contact는 보드 위 20~80 mm에서 순응 제어로 내려가 접촉 힘을 확인하고 contact를 자동 저장한 뒤 시작 높이로 돌아온다.
probe_force_n(N), probe_step_mm(mm), probe_stiffness로 조정한다. 전체 순서는 `bash scripts/pen_real_cycle.bash 123`으로 실행한다.

## 실물 없이 개발하기

ROS 2 Jazzy, 이 저장소의 빌드 결과와 Docker 이미지 doosanrobot/dsr_emulator:3.0.1이 필요하다. 저장소는 ~/cobot2_ws에 둔다.

- 터미널 1: `bash scripts/pen_virtual.bash start`
- 터미널 2: `bash scripts/pen_virtual.bash 'x^2 = 9' 'x = 3'`

도메인 197과 가상 시스템인지 확인한 뒤에만 이동한다. 도달한 획은 build/virtual_board.svg에 저장한다.
그리퍼는 항상 성공하는 모의 동작이다. 파지, 필압, 충돌과 contact는 실물에서만 검증한다.

실물에 돌아오면 펜과 거치대를 확인하고 contact를 다시 측정한 뒤 이격 연습부터 진행한다.
2026-12-24 18:34에 반납 하강 중 충돌이 감지되어 verified와 air_test_passed를 false로 되돌렸다.
거치대 위에서 멈췄으면 `ros2 run assistant_robot pen_real --lift_clear`로 곧게 올린다.
