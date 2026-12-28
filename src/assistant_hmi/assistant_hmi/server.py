"""학생 웹이 사용할 HTTP·WebSocket 창구를 제공한다.

입력은 브라우저와 관리자 앱의 요청, 출력은 JSON이다. 이 PC의 8000번 포트를 열고 Neo4j에 기록한다.
현재는 가짜 작업 관리자를 사용하므로 로봇은 움직이지 않는다. --sim을 붙이면 Gazebo에 움직임을 그리고,
--ros를 붙이면 지금 로그인한 학생이 바뀔 때 이 PC 안의 ROS 2 노드에 알린다.
"""
import asyncio
import ipaddress
import secrets
import sys
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

import uvicorn
import yaml
from fastapi import (Cookie, Depends, FastAPI, Header, HTTPException, Response, WebSocket,
                     WebSocketDisconnect)
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from neo4j.exceptions import DriverError, Neo4jError
from pydantic import BaseModel, StringConstraints
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import accounts, operator_token
from .analysis import analyze
from .concept_graph import load_course
from .gazebo import Gazebo
from .grading import AnswerError, is_correct
from .manual import AXES, METHODS, ManualControl, ManualError
from .mock_manager import SCENARIOS, MockTaskManager
from .mock_robot import MockRobot
from .operator_view import GUIDES, operator_view
from .records import connect
from .service import LearningService, student_message
from .sim_robot import SimRobot
from .student_topic import StudentTopic

CONFIG_DIR = Path(__file__).parents[1] / 'config'
WEB_DIR = Path(__file__).parents[1] / 'web'
COOKIE = 'study_token'
# 학생 화면은 이 서버의 파일만 쓰고, 다른 사이트의 코드나 화면 안에 들어가지 않게 한다.
PAGE_POLICY = "default-src 'self'; frame-ancestors 'none'; base-uri 'none'"
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
REASONS = {
    'BUSY': '이미 진행 중인 작업이 있어요', 'ID_CONFLICT': '같은 번호로 다른 요청이 들어왔어요',
    'STALE_PROMPT': '이미 지나간 질문이에요', 'INVALID_CHOICE': '선택지에 없는 답이에요',
    'NOT_ACTIVE': '진행 중인 작업이 아니에요',
    'MANUAL': '장비 점검 중이에요. 끝난 뒤 다시 요청해 주세요',
    'ROBOT_LOCKED': '로봇이 멈춰 있어요. 관리자를 불러 주세요'}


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


class TaskRequest(BaseModel):
    """작업 요청. request_id는 버튼을 한 번 누를 때 화면이 만드는 고유 번호다."""

    request_id: Text
    text: Text


class Hold(BaseModel):
    """누르고 있다는 신호. motion_id는 버튼을 한 번 누를 때 관리자 앱이 만드는 고유 번호다."""

    motion_id: Text
    axis: Literal[AXES]
    direction: Literal[-1, 1] = 1
    speed: Literal['SLOW', 'NORMAL']


class Release(BaseModel):
    """버튼에서 손을 뗀 조작의 번호."""

    motion_id: Text


class Switch(BaseModel):
    """수동 모드의 켜짐이나 그리퍼의 열림."""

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


def load_yaml(name):
    """config 폴더의 YAML 파일을 읽어 dict로 반환한다."""
    return yaml.safe_load((CONFIG_DIR / name).read_text(encoding='utf-8'))


def _checked(reply):
    """작업 관리자의 응답을 반환한다. 거절이면 화면에 사유를 담은 409 오류를 보낸다."""
    if not reply['accepted']:
        raise HTTPException(409, {'code': reply['code'], 'message': REASONS[reply['code']]})
    return reply


async def _stream(socket, screen):
    """대기열의 상태를 화면에 차례로 보낸다. 한쪽이 연결을 끝내면 반환한다."""
    async def send():
        """상태를 보내고, None을 받으면 연결을 닫는다."""
        while (view := await screen.get()) is not None:
            await socket.send_json(view)
        await socket.close(1008)

    async def receive():
        """상대가 연결을 끊을 때까지 기다린다. 받은 내용은 사용하지 않는다."""
        while True:
            await socket.receive_text()

    jobs = [asyncio.create_task(send()), asyncio.create_task(receive())]
    try:
        await asyncio.wait(jobs, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for job in jobs:
            job.cancel()
        # gather는 서버가 보낸 취소를 다른 취소로 바꾸므로 wait로 기다린다.
        await asyncio.wait(jobs)
        for job in jobs:
            error = None if job.cancelled() else job.exception()
            if error and not isinstance(error, (WebSocketDisconnect, RuntimeError)):
                raise error


def create_app(store, config, mock_config, operator_key, graph, problems, sim=None,
               student_topic=None):
    """기록 저장소와 설정을 연결한 백엔드 앱을 만들어 반환한다.

    operator_key는 관리자 열쇠, graph와 problems는 load_course가 읽은 개념과 등록 문제다.
    sim은 Gazebo 모의 환경의 설정이며, 없으면 로봇의 움직임을 만들지 않는다. student_topic은
    로그인한 학생을 알릴 발행기이며, 없으면 알리지 않는다.
    """
    tokens = {}   # 로그인 쿠키마다 {student_id, name, login_id}. 백엔드를 끄면 모두 로그아웃된다.
    limits = load_yaml('analysis.yaml')

    @asynccontextmanager
    async def lifespan(app):
        """서버가 켜질 때 서비스와 가짜 작업 관리자를 만들고, 꺼질 때 정리한다."""
        service = LearningService(store, config['save_retry_seconds'], graph['id'] + ':',
                                  limits['retry_days'])
        settings = load_yaml('manual.yaml')
        robot = SimRobot(settings, sim) if sim else MockRobot(settings)
        viewer = Gazebo(robot.drawing) if sim else None
        robot.on_change = service.notify_operators
        service.manager = MockTaskManager(mock_config, service.on_state, robot)
        service.manual = ManualControl(settings, robot, service.manager, service.notify)
        service.manager.gate = service.manual.gate
        service.operator_view = operator_view
        if student_topic:
            service.on_student = student_topic.send
        service.start()
        app.state.service = service
        yield
        await service.close()
        if viewer:
            await asyncio.to_thread(viewer.close)

    app = FastAPI(title='Doorain 백엔드 (모의)', lifespan=lifespan)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=config['allowed_hosts'])

    def current_student(study_token: Annotated[str | None, Cookie(include_in_schema=False)] = None):
        """쿠키로 확인한 학생 번호를 반환한다. 로그인하지 않았으면 401 오류를 보낸다."""
        if study_token not in tokens:
            raise HTTPException(401, '먼저 로그인해 주세요')
        return tokens[study_token]['student_id']

    Student = Annotated[str, Depends(current_student)]

    def forget(token):
        """이전 학생의 확인 정보를 지우고 실시간 연결을 끊는다."""
        if account := tokens.pop(token, None):
            student_id = account['student_id']
            # 같은 학생이 다른 브라우저에 로그인해 있으면 그대로 둔다.
            if app.state.service.desk_student == student_id and all(
                    other['student_id'] != student_id for other in tokens.values()):
                app.state.service.seat(None)
            app.state.service.disconnect_token(token)

    def forget_student(student_id, keep=None):
        """비밀번호가 바뀐 학생이 다른 브라우저에 남긴 로그인을 모두 끊는다."""
        for token, account in list(tokens.items()):
            if account['student_id'] == student_id and token != keep:
                forget(token)

    def welcome(account, response, old_token):
        """로그인한 브라우저에 새 확인용 쿠키를 주고 계정 정보를 반환한다."""
        token = secrets.token_urlsafe(32)
        tokens[token] = account
        app.state.service.seat(account['student_id'])
        forget(old_token)
        response.set_cookie(COOKIE, token, httponly=True, samesite='strict')
        return account

    def require_owner(student_id, task_id):
        """본인의 현재 작업이 아니면 404 오류를 보내 존재 여부도 알리지 않는다."""
        if not app.state.service.owns(student_id, task_id):
            raise HTTPException(404, '현재 작업을 찾을 수 없어요')

    @app.exception_handler(ManualError)
    async def manual_error(request, error):
        """지금 할 수 없는 수동 조작이면 이유와 409 오류를 반환한다."""
        return JSONResponse({'detail': str(error)}, 409)

    @app.exception_handler(DriverError)
    @app.exception_handler(Neo4jError)
    async def database_error(request, error):
        """조회 중 DB 오류가 나면 내부 정보를 숨기고 503 오류를 반환한다."""
        return JSONResponse({'detail': '지금은 기록을 불러올 수 없어요'}, 503)

    @app.middleware('http')
    async def no_store(request, call_next):
        """공용 PC의 브라우저에 이전 학생의 기록이 남지 않게 모든 응답의 보관을 막는다."""
        response = await call_next(request)
        response.headers['Cache-Control'] = 'no-store'
        return response

    app.mount('/static', StaticFiles(directory=WEB_DIR))

    @app.get('/', include_in_schema=False)
    async def index():
        """학생 웹의 첫 화면을 반환한다."""
        return FileResponse(WEB_DIR / 'index.html',
                            headers={'Content-Security-Policy': PAGE_POLICY})

    @app.post('/api/accounts/check', summary='1. 아이디 중복 확인')
    def check_id(body: IdCheck):
        """아직 쓰지 않는 아이디인지 반환한다."""
        return {'available': accounts.is_available(store, body.login_id)}

    # 비밀번호 계산은 일부러 느리므로 다른 요청이 멈추지 않게 별도 흐름에서 실행한다.
    @app.post('/api/accounts', status_code=201, summary='2. 계정 만들기')
    async def sign_up(body: Signup, response: Response,
                      study_token: Annotated[str | None, Cookie(include_in_schema=False)] = None):
        """계정을 만들고 바로 로그인한다. 이미 쓰는 아이디면 409 오류를 보낸다."""
        try:
            account = await asyncio.to_thread(accounts.create_account, store, body.name,
                                              body.login_id, body.password)
        except accounts.DuplicateId as error:
            raise HTTPException(409, '이미 사용 중인 아이디예요') from error
        return welcome(account, response, study_token)

    @app.post('/api/login', summary='3. 로그인')
    async def login(body: Login, response: Response,
                    study_token: Annotated[str | None, Cookie(include_in_schema=False)] = None):
        """아이디와 비밀번호가 맞으면 브라우저에 임의의 확인용 쿠키를 저장한다."""
        account = await asyncio.to_thread(accounts.log_in, store, body.login_id, body.password)
        if not account:
            raise HTTPException(403, '아이디나 비밀번호가 맞지 않아요')
        return welcome(account, response, study_token)

    @app.get('/api/me', summary='로그인한 학생')
    async def me(student: Student, study_token: Annotated[
            str | None, Cookie(include_in_schema=False)] = None):
        """새로고침한 화면이 사용할 계정 정보를 반환한다."""
        return tokens[study_token]

    @app.post('/api/password', summary='비밀번호 바꾸기')
    async def change_password(body: PasswordChange, student: Student, study_token: Annotated[
            str | None, Cookie(include_in_schema=False)] = None):
        """현재 비밀번호를 확인하고 바꾼다. 다른 브라우저의 로그인은 끊는다."""
        if not await asyncio.to_thread(accounts.check_password, store, student, body.current):
            raise HTTPException(403, '현재 비밀번호가 맞지 않아요')
        await asyncio.to_thread(accounts.set_password, store, student, body.new)
        forget_student(student, keep=study_token)
        return {'ok': True}

    @app.post('/api/logout', summary='로그아웃')
    async def logout(response: Response,
                     study_token: Annotated[str | None, Cookie(include_in_schema=False)] = None):
        """현재 브라우저를 로그아웃한다. 진행 중인 작업은 취소하지 않는다."""
        forget(study_token)
        response.delete_cookie(COOKIE)
        return {'ok': True}

    @app.post('/api/mock/scenario', summary='3. 재현할 상황 고르기 (시험용)')
    async def choose_scenario(body: Scenario, student: Student):
        """NORMAL 정상, ASK 번호 재질문, PAGE_UNREADABLE 촬영 실패, CHECK_FAILED 검산 실패,
        ROBOT_STOP 로봇 정지."""
        app.state.service.manager.scenario = body.name
        return {'scenario': body.name}

    @app.post('/api/mock/voice', status_code=202, summary='음성 요청 흉내 (시험용)')
    async def speak(body: Voice, student: Student):
        """음성 모듈처럼 학습 서비스를 거치지 않고 작업 관리자에게 바로 요청한다."""
        reply = _checked(app.state.service.manager.submit(
            f'voice-{secrets.token_hex(8)}', 'VOICE', body.text, student))
        return {'task_id': reply['task_id']}

    @app.post('/api/tasks', status_code=202, summary='4. 작업 요청')
    async def submit(body: TaskRequest, student: Student):
        """요청을 접수하고 작업 번호를 반환한다. 완료를 기다리지 않는다."""
        reply = _checked(app.state.service.submit(student, body.request_id, body.text))
        return {'task_id': reply['task_id']}

    @app.get('/api/current', summary='5. 현재 상태')
    async def current(student: Student):
        """새로고침한 화면을 복원할 현재 상태를 반환한다."""
        return app.state.service.view(student)

    @app.post('/api/tasks/{task_id}/answer', summary='6. 재질문에 답하기')
    async def answer(task_id: str, body: Answer, student: Student):
        """현재 질문의 선택지로 답한다."""
        require_owner(student, task_id)
        _checked(app.state.service.manager.answer(task_id, body.prompt_id, body.choice_id))
        return {'accepted': True}

    @app.post('/api/tasks/{task_id}/cancel', status_code=202, summary='7. 작업 취소')
    async def cancel(task_id: str, student: Student):
        """취소를 접수한다. 실제로 멈췄는지는 CANCELED 상태로 확인한다."""
        require_owner(student, task_id)
        _checked(app.state.service.manager.cancel(task_id))
        return {'accepted': True}

    @app.get('/api/history', summary='8. 내 기록')
    def history(student: Student):
        """본인의 풀이 기록을 최신순으로 반환한다."""
        return store.get_history(student)

    @app.get('/api/tasks/{task_id}', summary='9. 작업의 진행 과정')
    def task_detail(task_id: str, student: Student):
        """DB에 저장된 본인 작업의 결과와 시간순 진행 과정을 반환한다."""
        task = store.get_task(task_id, student)
        if task is None:
            raise HTTPException(404, '저장된 작업을 찾을 수 없어요')
        task['events'] = [{'at': event['at'], 'phase': event['phase'],
                           'message': student_message({**event, 'intent': task['intent']})}
                          for event in task['events']]
        return task

    def require_problem(problem_id):
        """등록된 문제를 반환한다. 없으면 404 오류를 보낸다."""
        if problem_id not in problems:
            raise HTTPException(404, '등록된 문제를 찾을 수 없어요')
        return problems[problem_id]

    @app.get('/api/problems', summary='10. 시험용 등록 문제')
    def list_problems(student: Student):
        """등록된 문제와 본인의 마지막 결과를 반환한다. 정답과 해설은 넣지 않는다."""
        last = {}
        for attempt in store.get_attempts(student):
            last.setdefault(attempt['problem_id'], attempt['correct'])
        return [{**{key: problem[key] for key in (
            'problem_id', 'unit', 'question', 'text', 'kind', 'choices')},
            'last_correct': last.get(problem['problem_id'])} for problem in problems.values()]

    @app.post('/api/attempts', summary='11. 시험용 문제에 답 제출')
    def submit_attempt(body: Attempt, student: Student):
        """답을 채점해 저장하고 결과를 반환한다. 읽을 수 없는 답은 저장하지 않는다."""
        problem = require_problem(body.problem_id)
        try:
            correct = is_correct(problem, body.answer)
        except AnswerError as error:
            raise HTTPException(422, str(error)) from error
        try:
            return store.save_attempt(
                body.attempt_id, student, body.problem_id, body.answer, correct,
                datetime.now(timezone.utc), limits['retry_days'],
                app.state.service.current_session(student))
        except ValueError as error:
            raise HTTPException(409, REASONS['ID_CONFLICT']) from error

    @app.post('/api/problems/{problem_id}/solution', summary='12. 시험용 문제의 해설 보기')
    def show_solution(problem_id: str, student: Student):
        """해설을 본 기록을 먼저 남긴 뒤 정답과 해설을 반환한다."""
        problem = require_problem(problem_id)
        store.save_solution_view(student, problem_id, datetime.now(timezone.utc))
        return {'answer': problem['answer'], 'solution': problem['solution']}

    @app.get('/api/attempts', summary='13. 내가 푼 문제와 채점 결과')
    def attempts(student: Student):
        """본인이 제출한 답과 채점 결과를 최신순으로 반환한다."""
        return store.get_attempts(student)

    @app.get('/api/weakness', summary='14. 취약한 개념')
    def weakness(student: Student):
        """본인의 단원별 오답률과 개념별 판정·근거를 반환한다. 정답과 해설은 넣지 않는다."""
        mode = app.state.service.manager.mode
        return analyze(graph, store.get_problem_results(student, mode), limits)

    @app.websocket('/ws')
    async def live(socket: WebSocket):
        """상태가 바뀔 때마다 본인 화면에 보낸다. 다른 사이트에서 온 연결은 거절한다."""
        token = socket.cookies.get(COOKIE)
        origin = socket.headers.get('origin')
        if token not in tokens or (
                origin and urlsplit(origin).netloc != socket.headers.get('host')):
            await socket.close(1008)
            return
        await socket.accept()
        service = app.state.service
        screen = service.connect_screen(token, tokens[token]['student_id'])
        try:
            await _stream(socket, screen)
        finally:
            service.screens.pop(screen, None)

    def is_operator(authorization):
        """요청에 담긴 열쇠가 이 PC의 관리자 열쇠와 같은지 반환한다."""
        return secrets.compare_digest((authorization or '').encode(),
                                      f'Bearer {operator_key}'.encode())

    def require_operator(authorization: Annotated[str | None, Header()] = None):
        """관리자 앱의 요청이 아니면 401 오류를 보낸다."""
        if not is_operator(authorization):
            raise HTTPException(401, '관리자 앱에서만 사용할 수 있어요')

    operator_only = {'dependencies': [Depends(require_operator)], 'include_in_schema': False}

    @app.get('/api/operator/tasks', **operator_only)
    def operator_tasks():
        """저장된 모든 작업의 요약을 최신순으로 반환한다."""
        return store.list_tasks()

    @app.get('/api/operator/tasks/{task_id}', **operator_only)
    def operator_task(task_id: str):
        """작업 하나의 진단 정보와 이력을 반환한다. 학생이 보는 해설과 답은 넣지 않는다."""
        task = store.get_task(task_id)
        if task is None:
            raise HTTPException(404, '저장된 작업을 찾을 수 없어요')
        for private in ('explanation', 'answer'):
            del task[private]
        for event in task['events']:
            event['guide'] = GUIDES.get(event['code'], '')
        return task

    @app.post('/api/operator/tasks/{task_id}/cancel', status_code=202, **operator_only)
    async def operator_cancel(task_id: str):
        """현장 관리자의 취소를 접수한다. 비상정지가 아니며 완료는 상태로 확인한다."""
        _checked(app.state.service.manager.cancel(task_id))
        return {'accepted': True}

    @app.post('/api/operator/robot/stop', **operator_only)
    async def robot_stop():
        """모드와 관계없이 로봇을 멈추고 잠근다. 물리 비상정지 버튼을 대신하지 않는다."""
        app.state.service.manual.stop_now()
        return {'ok': True}

    @app.post('/api/operator/robot/manual', **operator_only)
    async def robot_manual(body: Switch):
        """수동 모드를 켜거나 끈다."""
        app.state.service.manual.switch(body.on)
        return {'ok': True}

    @app.post('/api/operator/robot/method', **operator_only)
    async def robot_method(body: Method):
        """버튼 조작과 직접교시를 바꾼다. 로봇은 움직이지 않는다."""
        app.state.service.manual.choose(body.method)
        return {'ok': True}

    @app.post('/api/operator/robot/hold', **operator_only)
    async def robot_hold(body: Hold):
        """누르고 있는 동안 계속 보내야 하는 신호다. 끊기면 로봇이 멈춘다."""
        return app.state.service.manual.hold(body.motion_id, body.axis, body.direction, body.speed)

    @app.post('/api/operator/robot/release', **operator_only)
    async def robot_release(body: Release):
        """손을 뗀 조작을 멈춘다."""
        app.state.service.manual.release(body.motion_id)
        return {'ok': True}

    @app.post('/api/operator/robot/unlock', **operator_only)
    async def robot_unlock():
        """현장을 확인한 뒤 정지를 해제한다. 로봇은 움직이지 않는다."""
        app.state.service.manual.unlock()
        return {'ok': True}

    @app.post('/api/operator/robot/gripper', **operator_only)
    async def robot_gripper(body: Switch):
        """그리퍼를 열거나(on) 닫는다."""
        app.state.service.manual.grip(body.on)
        return {'ok': True}

    @app.get('/api/operator/accounts', **operator_only)
    def operator_accounts():
        """학생 계정의 이름, 아이디, 가입과 로그인 시각을 반환한다."""
        return accounts.list_accounts(store)

    @app.post('/api/operator/accounts/{student_id}/password', **operator_only)
    async def reset_password(student_id: str):
        """비밀번호를 잊은 학생의 임시 비밀번호를 만들어 한 번만 알려 준다."""
        password = accounts.temporary_password()
        if not await asyncio.to_thread(accounts.set_password, store, student_id, password):
            raise HTTPException(404, '계정을 찾을 수 없습니다')
        forget_student(student_id)
        return {'password': password}

    @app.websocket('/ws/operator')
    async def operator_live(socket: WebSocket):
        """장비와 작업 상태가 바뀔 때마다 관리자 앱에 보낸다."""
        if not is_operator(socket.headers.get('authorization')):
            await socket.close(1008)
            return
        await socket.accept()
        service = app.state.service
        screen = service.connect_operator()
        try:
            await _stream(socket, screen)
        finally:
            service.operator_screens.discard(screen)

    return app


def main():
    """설정을 읽고 이 PC에서만 접속할 수 있는 서버를 실행한다."""
    config = load_yaml('server.yaml')
    if not ipaddress.ip_address(config['host']).is_loopback:
        raise SystemExit('안전을 위해 127.0.0.1에서만 실행합니다. 네트워크에 열려면 '
                         '암호화 통신(HTTPS)부터 추가해야 합니다.')
    store, topic = connect(CONFIG_DIR / 'database.yaml'), None
    try:
        store.ensure_schema()
        graph, problems = load_course(store)
        if '--ros' in sys.argv:
            topic = StudentTopic(load_yaml('ros.yaml')['active_student_topic'])
        uvicorn.run(create_app(store, config, load_yaml('mock.yaml'),
                               operator_token.load_or_create(), graph, problems,
                               load_yaml('sim.yaml') if '--sim' in sys.argv else None, topic),
                    host=config['host'], port=config['port'])
    finally:
        if topic:
            topic.close()
        store.close()


if __name__ == '__main__':
    main()
