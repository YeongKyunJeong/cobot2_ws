"""관리자 앱이 사용할 HTTP·WebSocket 창구를 제공한다.

입력은 관리자 앱의 요청, 출력은 작업 이력과 장비 상태다. 로봇 조작의 규칙은 manual.py가 정한다.
"""
import asyncio
import secrets
from typing import Annotated

from fastapi import Depends, Header, HTTPException, Response, WebSocket

from . import accounts
from .operator_view import guide
from .replies import checked, stream
from .schemas import Hold, Method, Release, Switch


def add_operator_routes(app, store, operator_key, forget_student):
    """관리자용 창구를 app에 추가한다. forget_student는 학생의 로그인을 모두 끊는 함수다."""
    def service():
        """서버가 켜질 때 만든 학습 서비스를 반환한다."""
        return app.state.service

    def is_operator(authorization):
        """관리자 앱의 접속 키가 맞는지 반환한다."""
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
            event['guide'] = guide({**event, 'intent': task['intent']})
        return task

    @app.get('/api/operator/camera', **operator_only)
    async def operator_camera():
        """카메라의 최신 컬러 영상을 JPEG로 반환한다. 계속 요청하는 동안에만 카메라를 구독한다."""
        manager = service().manager
        if manager.can_choose_scenario:
            raise HTTPException(409, '모의 환경에는 카메라가 없습니다. 백엔드를 --manager로 켜면 보입니다.')
        frame = manager.camera()
        if frame is None:
            raise HTTPException(503, '카메라 영상이 오지 않습니다. 카메라 노드가 켜져 있는지 확인하세요.')
        return Response(frame, media_type='image/jpeg')

    @app.post('/api/operator/tasks/{task_id}/cancel', status_code=202, **operator_only)
    async def operator_cancel(task_id: str):
        """현장 관리자의 취소를 접수한다. 비상정지가 아니며 완료는 상태로 확인한다."""
        checked(await service().manager.cancel(task_id))
        return {'accepted': True}

    @app.post('/api/operator/tasks/{task_id}/recover', status_code=202, **operator_only)
    async def operator_recover(task_id: str):
        """현장을 확인한 관리자의 복구 요청을 접수한다. 완료는 상태로 확인한다."""
        checked(await service().manager.recover(task_id))
        return {'accepted': True}

    @app.post('/api/operator/robot/stop', **operator_only)
    async def robot_stop():
        """모드와 관계없이 로봇을 멈추고 잠근다. 물리 비상정지 버튼을 대신하지 않는다."""
        service().manual.stop_now()
        return {'ok': True}

    @app.post('/api/operator/robot/manual', **operator_only)
    async def robot_manual(body: Switch):
        """수동 모드를 켜거나 끈다."""
        service().manual.switch(body.on)
        return {'ok': True}

    @app.post('/api/operator/robot/method', **operator_only)
    async def robot_method(body: Method):
        """버튼 조작과 직접교시를 바꾼다. 로봇은 움직이지 않는다."""
        service().manual.choose(body.method)
        return {'ok': True}

    @app.post('/api/operator/robot/hold', **operator_only)
    async def robot_hold(body: Hold):
        """누르고 있는 동안 계속 보내야 하는 신호다. 끊기면 로봇이 멈춘다."""
        return service().manual.hold(body.motion_id, body.axis, body.direction, body.speed)

    @app.post('/api/operator/robot/release', **operator_only)
    async def robot_release(body: Release):
        """손을 뗀 조작을 멈춘다."""
        service().manual.release(body.motion_id)
        return {'ok': True}

    @app.post('/api/operator/robot/unlock', **operator_only)
    async def robot_unlock():
        """현장을 확인한 뒤 정지를 해제한다. 로봇은 움직이지 않는다."""
        service().manual.unlock()
        return {'ok': True}

    @app.post('/api/operator/robot/gripper', **operator_only)
    async def robot_gripper(body: Switch):
        """그리퍼를 열거나(on) 닫는다."""
        service().manual.grip(body.on)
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
        desk = service()
        screen = desk.connect_operator()
        try:
            await stream(socket, screen)
        finally:
            desk.operator_screens.discard(screen)
