"""학생 웹이 사용할 HTTP·WebSocket 창구를 제공한다.

입력은 브라우저의 요청, 출력은 JSON이다. 8000번 포트를 열고 Neo4j에 기록한다.
기본은 실제 로봇을 쓰는 팀의 작업 관리자와 연결한다. --mock은 가짜 작업 관리자를, --test는 이 PC에서 모의로
켠 팀의 작업 관리자를 쓴다(ros_node.py의 choose_options). --sim을 붙이면 Gazebo에 움직임을 그리고, --ros를 붙이면 지금 로그인한 학생이 바뀔 때 ROS 2로 알린다.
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
from fastapi import Cookie, Depends, FastAPI, HTTPException, Response, WebSocket
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from neo4j.exceptions import DriverError, Neo4jError
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import accounts, operator_token
from .analysis import analyze
from .concept_graph import load_course
from .devices import DeviceError, Devices
from .gazebo import Gazebo
from .grading import AnswerError, is_correct
from .manual import ManualControl, ManualError, NoManualControl
from .mock_manager import MockTaskManager
from .mock_robot import MockRobot
from .operator_api import add_operator_routes
from .operator_view import operator_view
from .real_robot import RealControl, RealRobot
from .records import connect
from .replies import REASONS, checked, stream
from .ros_manager import RosTaskManager
from .ros_node import choose_options, read_config
from .schemas import (Answer, Attempt, IdCheck, Login, NameChange, PasswordChange, Scenario,
                      Signup, Switch, TaskRequest, Voice)
from .messages import student_message
from .service import LearningService
from .sim_robot import SimRobot
from .student_topic import StudentTopic

CONFIG_DIR = Path(__file__).parents[1] / 'config'
WEB_DIR = Path(__file__).parents[1] / 'web'
COOKIE = 'study_token'
PAGE_POLICY = "default-src 'self'; frame-ancestors 'none'; base-uri 'none'"
def load_yaml(name):
    """config 폴더의 YAML 파일을 읽어 dict로 반환한다."""
    return yaml.safe_load((CONFIG_DIR / name).read_text(encoding='utf-8'))


def create_app(store, config, mock_config, operator_key, graph, problems, sim=None,
               student_topic=None, ros_manager=None):
    """기록 저장소와 설정을 연결한 백엔드 앱을 만들어 반환한다.

    operator_key는 관리자 앱의 접속 키, graph와 problems는 load_course가 읽은 개념과 등록 문제다.
    sim은 Gazebo 모의 환경의 설정이며, 없으면 로봇의 움직임을 만들지 않는다. student_topic은
    로그인한 학생을 알릴 발행기이며, 없으면 알리지 않는다. ros_manager는 팀의 작업 관리자와의
    연결이며, 없으면 가짜 작업 관리자를 쓴다.
    """
    tokens = {}   # 로그인 쿠키마다 {student_id, name, login_id}. 백엔드를 끄면 모두 로그아웃된다.
    limits = load_yaml('analysis.yaml')

    async def robot_busy(then='꺼 주세요'):
        """로봇을 지금 끄거나 수동으로 움직이면 안 되는 이유를 반환한다. 괜찮으면 빈 문자열이다."""
        manager = app.state.service.manager
        if app.state.service.manual.on:
            return f'관리자가 로봇을 수동으로 조작하고 있어요. 끝난 뒤 {then}'
        if manager.active:
            return f'작업이 진행 중이에요. 작업이 끝난 뒤 {then}'
        if app.state.motion.is_running():
            return f'모드 2가 로봇을 쓰고 있어요. 끝난 뒤 {then}'
        before = manager.sensors.pose()
        for _ in range(8):
            await asyncio.sleep(0.1)
            now = manager.sensors.pose()
            if before and now and max(abs(a - b) for a, b in zip(before, now)) > 0.05:
                return f'로봇이 움직이고 있어요. 멈춘 뒤 {then}'
            before = before or now
        return ''

    async def start_service(service):
        """서비스에 작업 관리자와 로봇 조작을 연결하고 시작한다. Gazebo를 그리면 그 창구를 반환한다."""
        settings = load_yaml('manual.yaml')
        service.operator_view = operator_view
        if student_topic:
            service.on_student = student_topic.send
        if ros_manager:
            service.manager = ros_manager
            real = ros_manager.mode == 'REAL'
            service.manual = RealControl(
                settings, RealRobot(settings, ros_manager.node, ros_manager.sensors), ros_manager, service.notify,
                lambda: robot_busy('켜 주세요')) if real else NoManualControl(settings, ros_manager)
            service.start()
            await ros_manager.start(service)
            if real:
                service.manual.start()
            service.devices = Devices(ros_manager.sensors, robot_busy, service.notify)
            service.devices.start()
            return None
        robot = SimRobot(settings, sim) if sim else MockRobot(settings)
        viewer = Gazebo(robot.drawing) if sim else None
        robot.on_change = service.notify_operators
        service.manager = MockTaskManager(mock_config, service.on_state, robot)
        service.manual = ManualControl(settings, robot, service.manager, service.notify)
        service.manager.gate = service.manual.gate
        service.start()
        return viewer

    @asynccontextmanager
    async def lifespan(app):
        """서버가 켜질 때 서비스를 시작하고, 꺼질 때 남은 기록을 저장하고 정리한다."""
        service = LearningService(store, config['save_retry_seconds'], graph['id'] + ':',
                                  limits['retry_days'])
        viewer = await start_service(service)
        app.state.service = service
        yield
        await service.devices.close()
        await service.close()
        if viewer:
            await asyncio.to_thread(viewer.close)

    app = FastAPI(title='Doorain 백엔드', lifespan=lifespan)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=config['allowed_hosts'])

    def current_student(study_token: Annotated[str | None, Cookie(include_in_schema=False)] = None):
        """쿠키로 확인한 학생 번호를 반환한다. 로그인하지 않았으면 401 오류를 보낸다."""
        if study_token not in tokens:
            raise HTTPException(401, '먼저 로그인해 주세요')
        return tokens[study_token]['student_id']

    Student = Annotated[str, Depends(current_student)]

    def forget(token):
        """로그아웃한 학생의 로그인 정보를 지우고 실시간 연결을 끊는다."""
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
        """로그인한 브라우저에 쿠키를 주고 계정 정보를 반환한다."""
        student_id = account['student_id']
        # 같은 학생이 다른 브라우저에서 보고 있는 화면은 지우지 않는다.
        if all(other['student_id'] != student_id for one, other in tokens.items() if one != old_token):
            app.state.service.start_fresh(student_id)
        token = secrets.token_urlsafe(32)
        tokens[token] = account
        app.state.service.seat(account['student_id'])
        forget(old_token)
        response.set_cookie(COOKIE, token, httponly=True, samesite='strict')
        return account

    def require_owner(student_id, task_id):
        """본인의 현재 작업이 아니면 404 오류를 보낸다."""
        if not app.state.service.owns(student_id, task_id):
            raise HTTPException(404, '현재 작업을 찾을 수 없어요')

    @app.exception_handler(DeviceError)
    @app.exception_handler(ManualError)
    async def manual_error(request, error):
        """지금 할 수 없는 조작이면 이유와 409 오류를 반환한다."""
        return JSONResponse({'detail': str(error)}, 409)

    @app.exception_handler(DriverError)
    @app.exception_handler(Neo4jError)
    async def database_error(request, error):
        """조회 중 DB 오류가 나면 503 오류를 반환한다."""
        return JSONResponse({'detail': '지금은 기록을 불러올 수 없어요'}, 503)

    @app.middleware('http')
    async def no_store(request, call_next):
        """브라우저가 예전 화면이나 기록을 다시 쓰지 않고 항상 새로 받게 한다."""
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
        """아이디와 비밀번호가 맞으면 브라우저에 로그인 쿠키를 저장한다."""
        account = await asyncio.to_thread(accounts.log_in, store, body.login_id, body.password)
        if not account:
            raise HTTPException(403, '아이디나 비밀번호가 맞지 않아요')
        return welcome(account, response, study_token)

    @app.get('/api/me', summary='로그인한 학생')
    async def me(student: Student, study_token: Annotated[
            str | None, Cookie(include_in_schema=False)] = None):
        """새로고침한 화면이 사용할 계정 정보를 반환한다."""
        return tokens[study_token]

    @app.post('/api/name', summary='이름 바꾸기')
    async def change_name(body: NameChange, student: Student):
        """이름을 바꾸고 새 이름을 반환한다. 다른 브라우저의 로그인에도 반영한다."""
        await asyncio.to_thread(accounts.set_name, store, student, body.name)
        for account in tokens.values():
            if account['student_id'] == student:
                account['name'] = body.name
        return {'name': body.name}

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
        ROBOT_STOP 로봇 정지, RECOVER_FAIL 로봇 정지 뒤 복구도 실패, PATH_BLOCKED 지나갈 길이 막힘,
        GRASP_BLOCKED 집을 물건의 옆이 막힘."""
        if not app.state.service.manager.can_choose_scenario:
            raise HTTPException(409, '가짜 작업 관리자에서만 고를 수 있어요')
        app.state.service.manager.scenario = body.name
        return {'scenario': body.name}

    @app.post('/api/mock/voice', status_code=202, summary='음성 요청 흉내 (시험용)')
    async def speak(body: Voice, student: Student):
        """음성 모듈처럼 듣는 과정을 보여 준 뒤 작업 관리자에게 바로 요청한다."""
        reply = checked(await app.state.service.speak(student, body.text))
        return {'task_id': reply['task_id']}

    @app.post('/api/tasks', status_code=202, summary='4. 작업 요청')
    async def submit(body: TaskRequest, student: Student):
        """요청을 접수하고 작업 번호를 반환한다. 완료를 기다리지 않는다."""
        reply = checked(await app.state.service.submit(student, body.request_id, body.text))
        return {'task_id': reply['task_id']}

    @app.get('/api/current', summary='5. 현재 상태')
    async def current(student: Student):
        """새로고침한 화면을 복원할 현재 상태를 반환한다."""
        return app.state.service.view(student)

    @app.post('/api/tasks/{task_id}/answer', summary='6. 재질문에 답하기')
    async def answer(task_id: str, body: Answer, student: Student):
        """현재 질문의 선택지로 답한다."""
        require_owner(student, task_id)
        checked(await app.state.service.answer(task_id, body.prompt_id, body.choice_id))
        return {'accepted': True}

    @app.post('/api/tasks/{task_id}/cancel', status_code=202, summary='7. 작업 취소')
    async def cancel(task_id: str, student: Student):
        """취소를 접수한다. 실제로 멈췄는지는 CANCELED 상태로 확인한다."""
        require_owner(student, task_id)
        checked(await app.state.service.manager.cancel(task_id))
        return {'accepted': True}

    @app.get('/api/tasks/{task_id}/blocked.jpg', summary='길을 막은 물건의 사진')
    async def blocked_photo(task_id: str, student: Student):
        """로봇이 지나가지 못하게 막은 물건을 확대한 사진을 반환한다."""
        require_owner(student, task_id)
        block = app.state.service.block
        if not block or not block['photo']:
            raise HTTPException(404, '사진이 없어요')
        return Response(block['photo'], media_type='image/jpeg')

    @app.get('/api/history', summary='8. 내 기록')
    def history(student: Student):
        """본인의 풀이 기록을 최신순으로 반환한다."""
        return store.get_history(student, app.state.service.manager.mode)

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
        for attempt in store.get_attempts(student, 'MOCK'):    # 연습 문제의 답은 로봇 없이 낸 것이라 늘 보인다.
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
        return store.get_attempts(student, app.state.service.manager.mode)

    @app.get('/api/weakness', summary='14. 취약한 개념')
    def weakness(student: Student):
        """본인의 단원별 오답률과 개념별 판정·근거를 반환한다. 정답과 해설은 넣지 않는다."""
        mode = app.state.service.manager.mode
        return analyze(graph, store.get_problem_results(student, mode), limits)

    @app.post('/api/devices/{name}', status_code=202, summary='15. 로봇이나 카메라 켜고 끄기')
    async def switch_device(name: Literal['robot', 'camera'], body: Switch, student: Student):
        """연결을 켜거나 끈다. 로봇을 움직이지는 않는다. 다 켜졌는지는 상태로 확인한다."""
        await app.state.service.devices.switch(name, body.on)
        return {'accepted': True}

    @app.websocket('/ws')
    async def live(socket: WebSocket):
        """상태가 바뀔 때마다 본인 화면에 보낸다."""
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
            await stream(socket, screen)
        finally:
            service.screens.pop(screen, None)

    add_operator_routes(app, store, operator_key, forget_student)
    return app


def main():
    """설정을 읽고 서버를 실행한다."""
    config = load_yaml('server.yaml')
    if not ipaddress.ip_address(config['host']).is_loopback:
        raise SystemExit('config/server.yaml의 host는 127.0.0.1이어야 합니다.')
    use_team, options = choose_options(sys.argv[1:])
    ros = read_config(options)
    store, topic = connect(CONFIG_DIR / 'database.yaml'), None
    try:
        store.ensure_schema()
        graph, problems = load_course(store)
        if '--ros' in sys.argv:
            topic = StudentTopic(ros['active_student_topic'], ros)
        manager = RosTaskManager(ros) if use_team else None
        uvicorn.run(create_app(store, config, load_yaml('mock.yaml'),
                               operator_token.load_or_create(), graph, problems,
                               load_yaml('sim.yaml') if '--sim' in sys.argv else None, topic, manager),
                    host=config['host'], port=config['port'])
    finally:
        if topic:
            topic.close()
        store.close()


if __name__ == '__main__':
    main()
