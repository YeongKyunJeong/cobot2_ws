# 학습 비서 로봇 개발을 위한 강의 코드 길잡이

**처음에는 카메라 입력 → 검출 → 3차원 좌표 → 로봇 제어 순으로 읽는다.** 음성은 대상과 목적지를 정하는 별도 입력이다. 아래 설명은 강의 코드가 현재 하는 일과 학습 비서에서 바꿔야 할 일을 구분한다.

팀 개발 위치는 [워크스페이스의 src](../src/)다. 이 폴더는 `COLCON_IGNORE`로 팀 빌드에서 제외했다. 새 프로젝트 패키지가 강의용 Python 모듈이나 설치 경로를 직접 참조하지 않도록 한다.

> **실행 전 주의**  제어 모듈은 import할 때 ROS 초기화와 RG2 연결을 시도한다. 제어 노드를 만들면 사용자 입력을 받기 전에 준비 자세 이동과 그리퍼 열기가 시작된다. 아래 검증 명령은 빌드와 경로 조회만 수행한다.

## 1. 어디부터 읽을까

| 찾는 기능 | 패키지와 코드 | 읽을 지점 |
| --- | --- | --- |
| 카메라 연결 확인 | [realsense_subscriber](ros2_ws/src/yolo_container/realsense_subscriber/realsense_subscriber/) | `subscriber_txt.py`는 영상 크기, `subscriber_img.py`는 RGB와 깊이 색상 지도를 표시한다. |
| 입력 프레임과 카메라 내부 파라미터 | [object_detection/realsense.py](ros2_ws/src/yolo_container/object_detection/object_detection/realsense.py) | `ImgNode`의 색상·깊이·CameraInfo 콜백을 따라간다. |
| 여러 프레임에서 대상 찾기 | [object_detection/yolo.py](ros2_ws/src/yolo_container/object_detection/object_detection/yolo.py) | `get_frames` → `get_best_detection` → `_aggregate_detections` 순으로 본다. |
| 검출 결과를 3차원 점으로 변환 | [object_detection/detection.py](ros2_ws/src/yolo_container/object_detection/object_detection/detection.py) · [od_msg 서비스 정의](ros2_ws/src/yolo_container/od_msg/srv/SrvDepthPosition.srv) | `handle_get_depth`부터 `_get_depth`와 `_pixel_to_camera_coords`까지 확인한다. |
| 키보드로 물체 지정 | [pick_and_place_text/robot_move.py](ros2_ws/src/pick_and_place_text/pick_and_place_text/robot_move.py) | `robot_control`에서 번호나 이름을 받아 좌표 서비스를 호출한다. `pick_and_place_target`은 들어 올린 자리에서 놓는다. |
| 호출어와 요청 해석 | [voice_processing/get_keyword.py](ros2_ws/src/voice_processing/voice_processing/get_keyword.py) · [wakeup_word.py](ros2_ws/src/voice_processing/voice_processing/wakeup_word.py) · [stt.py](ros2_ws/src/voice_processing/voice_processing/stt.py) | `GetKeyword.get_keyword`가 호출어 감지, 녹음, 전사, 대상과 목적지 추출을 연결한다. |
| 좌표 변환과 지정 위치 이송 | [robot_control.py](ros2_ws/src/robot_control/robot_control/robot_control.py) · [onrobot.py](ros2_ws/src/robot_control/robot_control/onrobot.py) | `get_target_pos`, `transform_to_base`, `pick_and_place_target`, `RG.get_status`를 함께 읽는다. |
| 음성 통합 예제 | [pick_and_place_voice/setup.py](voice_ws/src/pick_and_place_voice/setup.py) | 검출·음성·제어 실행점 세 개를 한 패키지로 제공한다. 각 모듈이 통합 패키지의 리소스를 조회한다. |
| 자세 확인과 조그 | [rokey_cobot2/basic](ros2_ws/src/rokey_cobot2/rokey_cobot2/basic/) | `get_current_pos.py`도 로봇 모드 변경을 요청한다. `jog_complete.py`의 증감 버튼은 즉시 이동하며 그립 버튼은 디지털 출력을 사용한다. |

## 2. 실제로 어떤 데이터가 오가는가

예를 들어 “망치를 첫 번째 위치에 놓아 줘”라는 요청이 들어오면 아래 흐름으로 처리한다. 서비스 이름은 루트 네임스페이스 기준이다.

1. **음성 입력** — 제어부가 `/get_keyword`를 호출한다. `std_srvs/srv/Trigger` 요청 본문은 비어 있다. 서버는 호출어 모델로 입력을 확인하고 16 kHz 모노 음성을 5초간 녹음한다. 예제는 `whisper-1`으로 전사하고 `gpt-4o`로 도구와 위치를 추출한다. 성공하면 `success=true`, `message="hammer / pos1"`을 반환한다. 텍스트 예제는 이 단계를 건너뛴다.
2. **물체 지정** — 제어부가 `/get_3d_position`에 `target="hammer"`를 보낸다. [클래스 표](ros2_ws/src/yolo_container/object_detection/resource/class_name_tool.json)의 망치 ID는 1이다. 텍스트 메뉴에서 망치를 고르는 번호는 2다. 서비스에는 이름을 보낸다.
3. **검출** — 모델이 약 1초 동안 받은 색상 프레임을 시각별로 모은다. 신뢰도 0.5 이상인 같은 클래스의 상자를 기준 상자와의 IoU 0.5 이상일 때 묶는다. 상자 좌표와 신뢰도를 평균한 뒤 요청 클래스에서 평균 점수가 가장 높은 묶음을 고른다. 이 수치는 강의 예제의 설정이다.
4. **깊이와 좌표** — 상자 중심 주변 최대 11×11 픽셀에서 양수 깊이의 중앙값을 Z로 쓴다. 카메라 좌표는 `X = (u - ppx) × Z / fx`, `Y = (v - ppy) × Z / fy`다. 응답은 `float64[] depth_position`이고 좌표 단위는 입력 깊이의 단위를 따른다.
5. **이송** — 손목 카메라 예제는 로봇의 현재 자세를 ZYZ 오일러각과 이동량으로 변환한다. 동차 좌표에 `T_base_tool × T_tool_camera × p_camera`를 적용한다. 음성 제어부는 대상과 위치를 순서대로 짝짓고 `PLACE_POSITIONS`에서 목적지를 찾는다. `/ui/current_task`에는 `std_msgs/msg/String`으로 `{"target":"hammer","pos":"pos1"}`을 보내며 목록 처리 후 `{}`를 보낸다. 빈 객체만으로 성공 여부는 알 수 없다.

| 카메라 토픽 | 메시지 | 용도 |
| --- | --- | --- |
| `/camera/color/image_raw` | Image | BGR8 색상 영상과 촬영 시각 |
| `/camera/aligned_depth_to_color/image_raw` | Image | 색상 픽셀에 대응하도록 정렬한 깊이 |
| `/camera/color/camera_info` | CameraInfo | K 행렬의 fx, fy, ppx, ppy |
| `/camera/depth/image_rect_raw` | Image | 구독 실습용 원본 깊이. 색상 영상의 픽셀과 바로 짝지을 수 없다. |

[팀 bringup](../src/m0609_rg2_bringup/launch/bringup.launch.py)은 카메라 사용 시 깊이 정렬을 켠다. 영상이 들어오지 않으면 네임스페이스와 QoS도 확인한다. 이미지 표시 예제는 BEST_EFFORT를 명시하고 검출 노드는 큐 깊이 10만 넘긴다.

## 3. 학습 비서에 적용할 때

| 장면 | 가져올 아이디어 | 새로 구현하거나 확인할 점 |
| --- | --- | --- |
| 수학책 찾기 | 여러 프레임에서 같은 물체를 묶는 방식 | 공구 가중치로 교재를 식별할 수 없다. 책등의 과목명과 후보 칸을 연결하고 같은 과목 교재가 여러 권이면 HMI에서 선택받는다. 정리할 원래 칸도 기록한다. |
| 샤프·지우개 배치 | 깊이 중앙값과 카메라 좌표 변환 | 얇은 샤프의 상자 중앙에 책상 깊이가 섞일 수 있다. 물체 영역 안의 깊이, 긴 축 방향, 양쪽 손끝 여유를 함께 확인한다. |
| 문제 풀이 판서 | 호출어 처리와 사용자 선택 화면 | 기존 프롬프트는 공구 세 종류와 목적지만 다룬다. 문항 영역 선택, 식 판독·검산, 아크릴판 좌표계, 펜 끝 보정, 획 생성은 새 기능이다. 해설을 바로 모션 명령으로 넘기지 않는다. |
| 종료와 정리 | 대상별 목적지 조회와 작업 표시 | 책상과 보관대를 다시 촬영한다. 완료·누락·확인 필요를 품목별로 구분한다. 원래 칸이 차 있거나 대상이 보이지 않으면 이동을 보류한다. |

**그대로 이식하면 생기는 문제**

- 검출 프레임이 없으면 `get_best_detection`은 단일 `None`을 반환해 두 값을 받는 호출부에서 예외가 날 수 있다. 깊이 영상 전체가 0이면 대기 루프를 벗어나지 못한다. 부분 깊이 결측과 미검출은 모두 영벡터로 돌아올 수 있다. 새 인터페이스에는 좌표와 별도로 실패 이유를 둔다.
- 색상·깊이·로봇 자세의 시각을 맞추는 절차가 없다. 정렬된 깊이와 시간 동기화는 별개다. 프레임 이름, 단위, 촬영 시각, 대상 ID를 함께 전달하고 물건을 옮긴 뒤에는 다시 관측한다.
- `hammer wrench / pos1`처럼 목적지 수가 모자라면 두 번째 물체의 목적지가 비게 된다. 예제는 목적지를 모를 때 들어 올린 자리에서 그리퍼를 연다. 새 프로젝트는 파지 전에 모든 대상과 목적지를 확인하고 모호하면 재질문한다.
- 예제의 고정 Z 보정, 준비 자세, 위치와 속도를 실제 작업대에 복사하지 않는다. `RG`는 직접 Modbus 연결을 먼저 시도하고 실패 시 ROS 서비스 연결을 시도한다. 미연결 시에도 상태가 0으로 나올 수 있어 동작 중 비트가 꺼졌다는 사실만으로 파지 성공을 판정할 수 없다.
- 음성 예제는 외부 API로 녹음과 전사문을 전송하며 임시 WAV를 자동 삭제하지 않는다. 실제 사용 전 동의, 전송 범위, 임시 파일 삭제, 로그 처리 방식을 정한다.

## 4. 프로젝트와 분리해 빌드하기

기존 `src/cobot2/`의 패키지 이름과 내부 소스는 유지했다. `ros2_ws`에는 개별 패키지와 텍스트 예제가 있고 `voice_ws`에는 음성 통합 예제가 있다. 두 워크스페이스의 `robot_control`, `voice_processing`, `object_detection` Python 이름이 겹친다. **한 터미널에는 예제 한 종류만 올린다.** `voice_ws/src/od_msg`는 개별 예제의 서비스 정의를 가리키는 상대 링크다.

팀 워크스페이스 빌드를 마친 뒤 새 Bash 터미널에서 팀 저장소 루트를 기준으로 실행한다. 두 예제를 각각 서브셸에서 빌드하므로 개발 터미널에 예제 경로가 남지 않는다.

```bash
source /opt/ros/jazzy/setup.bash
source install/setup.bash
(
  cd references/ros2_ws &&
  colcon build --symlink-install &&
  source install/local_setup.bash &&
  ros2 pkg prefix object_detection &&
  ros2 interface show od_msg/srv/SrvDepthPosition
)
(
  cd references/voice_ws &&
  colcon build --symlink-install &&
  source install/local_setup.bash &&
  ros2 pkg executables pick_and_place_voice
)
```

**경로와 실행 조건**

- 리소스는 `get_package_share_directory(패키지명)` 아래의 `resource/`를 조회한다. 소스나 리소스를 추가하면 해당 예제 폴더에서 다시 빌드한다. 절대 경로나 `sys.path` 수정은 필요 없다.
- 공구 모델 `yolov8n_tools_0122.pt`는 Git에서 제외한다. 이 PC에서는 텍스트 예제와 개별 검출 예제의 모델이 동일하며, 음성 통합 예제는 개별 검출 모델을 상대 링크로 읽는다. 새 PC에는 모델을 별도로 준비해야 한다. 음성 통합 예제의 리소스 폴더에서 아래와 같이 링크를 만들 수 있다.

```bash
# 팀 저장소 루트에서 모델을 준비한 뒤 링크가 없는 PC에서만 실행한다.
(
  cd references/voice_ws/src/pick_and_place_voice/resource || exit 1
  model=../../../../ros2_ws/src/yolo_container/object_detection/resource/yolov8n_tools_0122.pt
  test -f "$model" && ln -s "$model" yolov8n_tools_0122.pt
)
```

- 텍스트 예제와 개별 제어 패키지의 `T_gripper2camera.npy`는 동일한 강의용 행렬이다. **음성 통합 예제에는 원래 이 파일이 없다.** 현재 카메라 장착 방식과 활성 TCP에 맞는 행렬을 검증하기 전에는 제어 노드를 실행하지 않는다. 경로는 `voice_ws/src/pick_and_place_voice/resource/T_gripper2camera.npy`다.
- 로컬 `.env`와 모델·빌드 결과는 Git에 넣지 않는다. 음성 모듈은 `OPENAI_API_KEY`를 읽으며 `VOICE_MIC_DEVICE`로 입력 장치를 지정할 수 있다. 원본 설치 스크립트는 `.env`도 설치 경로에 포함할 수 있어 설치 폴더를 통째로 공유하지 않는다.
- ROS 빌드만으로 Python 실행 의존성이 설치되지는 않는다. 검출에는 Ultralytics, NumPy, cv_bridge가 필요하다. 음성에는 sounddevice, openwakeword, SciPy, python-dotenv, OpenAI SDK와 LangChain 연동 패키지가 필요하다. 제어 예제는 두산 드라이버와 pymodbus를 사용한다.
