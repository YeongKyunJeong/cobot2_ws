"""브라우저와 관리자 앱이 보내는 요청의 형식을 정한다. 맞지 않는 요청은 FastAPI가 422로 거절한다."""
from typing import Annotated, Literal

from pydantic import BaseModel, StringConstraints

from .manual import AXES, METHODS
from .mock_manager import SCENARIOS

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
LoginId = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r'^\S+$')]
Password = Annotated[str, StringConstraints(min_length=1)]
NewPassword = Annotated[str, StringConstraints(min_length=4)]


class IdCheck(BaseModel):
    """가입 전에 중복을 확인할 아이디. 공백은 쓸 수 없다."""

    login_id: LoginId


class Login(IdCheck):
    """로그인 요청."""

    password: Password


class Signup(Login):
    """계정 만들기 요청. 이름은 다른 학생과 같아도 된다."""

    name: Text
    password: NewPassword


class PasswordChange(BaseModel):
    """비밀번호 바꾸기 요청."""

    current: Password
    new: NewPassword


class NameChange(BaseModel):
    """이름 바꾸기 요청. 이름은 다른 학생과 같아도 된다."""

    name: Text


class TaskRequest(BaseModel):
    """작업 요청. request_id는 버튼을 한 번 누를 때 화면이 만드는 고유 번호다."""

    request_id: Text
    text: Text


class Hold(BaseModel):
    """누르고 있다는 신호. motion_id는 버튼을 한 번 누를 때 관리자 앱이 만드는 고유 번호다."""

    motion_id: Text
    axis: Literal[AXES]
    direction: Literal[-1, 1] = 1
    speed: Literal['SLOW', 'NORMAL', 'FAST']


class Release(BaseModel):
    """버튼에서 손을 뗀 조작의 번호."""

    motion_id: Text


class Switch(BaseModel):
    """수동 모드나 장비의 켜짐, 그리퍼의 열림."""

    on: bool


class Method(BaseModel):
    """수동 모드에서 로봇을 움직이는 방법. JOG는 버튼 조작, TEACH는 직접교시다."""

    method: Literal[METHODS]


class Voice(BaseModel):
    """음성으로 말했다고 가정할 요청 문장."""

    text: Text


class Answer(BaseModel):
    """재질문에 대한 답. 현재 질문 번호와 고른 선택지를 담는다."""

    prompt_id: Text
    choice_id: Text


class Attempt(BaseModel):
    """학생의 수학 답안. attempt_id는 제출 버튼을 누를 때 화면이 만드는 고유 번호다."""

    attempt_id: Text
    problem_id: Text
    answer: Text


class Scenario(BaseModel):
    """다음 작업에서 재현할 모의 상황."""

    name: Literal[SCENARIOS]
