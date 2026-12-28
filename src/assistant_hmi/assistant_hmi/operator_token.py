"""백엔드와 관리자 앱이 함께 쓰는 접속 키를 run/operator.token 파일로 관리한다.
"""
import os
import secrets
from pathlib import Path

TOKEN_PATH = Path(__file__).parents[1] / 'run' / 'operator.token'


def load_or_create():
    """백엔드가 켜질 때 접속 키를 반환한다. 처음이면 만든다."""
    TOKEN_PATH.parent.mkdir(mode=0o700, exist_ok=True)
    try:
        descriptor = os.open(TOKEN_PATH, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return load()
    token = secrets.token_urlsafe(32)
    with os.fdopen(descriptor, 'w') as file:
        file.write(token)
    return token


def load():
    """저장된 접속 키를 반환한다. 비어 있으면 예외를 낸다."""
    token = TOKEN_PATH.read_text().strip()
    if not token:
        raise RuntimeError(f'{TOKEN_PATH}가 비어 있습니다. 지우고 백엔드를 다시 켜세요.')
    return token
