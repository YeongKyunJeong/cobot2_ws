# 고정좌표 백업

카메라를 쓰지 않고, 손으로 찍은 좌표로만 움직이는 코드입니다. 2026-12-29 커밋 3d9c2b9의 파일을 그대로 복사했습니다.
물건이 찍은 자리에 정확히 있어야 합니다. 비전 코드는 `scripts/desk_vision.py`, `scripts/eraser_vision.py`, `scripts/book_vision.py`입니다.

| 파일 | 하는 일 |
|---|---|
| `scripts/pen_pick.py cycle` / `return` | 연필꽂이의 펜 갖다주기 / 책상의 펜 돌려놓기 |
| `scripts/eraser_give.py cycle` / `scripts/eraser_return.py cycle` | 지우개 갖다주기 / 돌려놓기 |
| `scripts/board_erase.py cycle` | 보드 지우개로 지우고 제자리에 놓기 |
| `scripts/book_pick.py cycle` | 책 꺼내 놓기 |

실행 (로봇이 움직입니다. `cycle` 대신 `plan`을 넣으면 계산만 합니다):

    cd ~/cobot2_ws && source scripts/pen_env.bash
    python3 backup_fixed_pose/scripts/pen_pick.py cycle

- 찍은 좌표도 `src/assistant_robot/config`에 함께 복사했습니다. 원래 좌표를 다시 찍어도 백업은 바뀌지 않습니다.
- `build`와 `log`는 원래 폴더로 이어진 링크입니다. 원래 코드와 백업이 동시에 로봇을 움직이지 못하게 같은 잠금 파일을 씁니다.
