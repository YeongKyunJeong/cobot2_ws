"""작업 관리자의 응답을 HTTP 응답으로 바꾸고, 바뀐 상태를 WebSocket으로 보낸다.

학생용 창구(server.py)와 관리자용 창구(operator_api.py)가 함께 쓴다.
"""
import asyncio

from fastapi import HTTPException, WebSocketDisconnect
from fastapi.encoders import jsonable_encoder

REASONS = {
    'BUSY': '이미 진행 중인 작업이 있어요', 'ID_CONFLICT': '같은 번호로 다른 요청이 들어왔어요',
    'STALE_PROMPT': '이미 지나간 질문이에요', 'INVALID_CHOICE': '선택지에 없는 답이에요',
    'NOT_ACTIVE': '진행 중인 작업이 아니에요',
    'MANUAL': '장비 점검 중이에요. 끝난 뒤 다시 요청해 주세요',
    'ROBOT_LOCKED': '로봇이 멈춰 있어요. 관리자를 불러 주세요',
    'ALREADY_FINISHED': '이미 끝난 작업이에요', 'NOT_FOUND': '진행 중인 작업이 아니에요',
    'NEEDS_CHECK': '현장 확인이 필요해서 취소할 수 없어요. 관리자를 불러 주세요',
    'NOT_BLOCKED': '이 작업은 보류 중이 아닙니다. 화면의 현재 작업을 확인하세요.',
    'RECOVERING': '이미 복구하고 있습니다.',
    'MANAGER_OFFLINE': '로봇 선생님과 연결되지 않았어요. 관리자를 불러 주세요',
    'MANAGER_TIMEOUT': '답이 늦어지고 있어요. 잠시 뒤 화면을 확인해 주세요'}
# 잘못된 요청이 아니라 작업 관리자가 답하지 않은 경우의 HTTP 상태 번호
NO_ANSWER = {'MANAGER_OFFLINE': 503, 'MANAGER_TIMEOUT': 504}


def checked(reply):
    """작업 관리자의 응답을 반환한다. 거절이면 화면에 사유를 담은 오류를 보낸다."""
    if not reply['accepted']:
        code = reply['code']
        raise HTTPException(NO_ANSWER.get(code, 409), {
            'code': code, 'message': REASONS.get(code) or reply.get('detail') or '요청을 처리하지 못했어요'})
    return reply


async def stream(socket, screen):
    """대기열의 상태를 화면에 차례로 보낸다. 한쪽이 연결을 끝내면 반환한다."""
    async def send():
        """상태를 보내고, None을 받으면 연결을 닫는다."""
        while (view := await screen.get()) is not None:
            await socket.send_json(jsonable_encoder(view))    # 로봇 상태에 든 시각을 글자로 바꾼다.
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
