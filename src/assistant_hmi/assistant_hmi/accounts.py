"""학생 계정을 만들고 확인한다. 계정은 Neo4j에 저장한다.

입력은 이름·아이디·비밀번호, 출력은 계정 정보다. 비밀번호는 scrypt 해시로 저장한다.
"""
import base64
import hashlib
import secrets
import unicodedata
from datetime import datetime, timezone
from uuid import uuid4

from neo4j.exceptions import ConstraintError

# scrypt 설정. 해시에 함께 적어 나중에 바꿔도 예전 비밀번호를 확인할 수 있다.
COST, BLOCK, PARALLEL = 2 ** 15, 8, 3
# 손으로 옮겨 적는 임시 비밀번호에서 0과 O, 1과 l처럼 헷갈리는 글자를 뺀다.
EASY_LETTERS = 'abcdefghjkmnpqrstuvwxyz23456789'


class DuplicateId(ValueError):
    """이미 사용 중인 아이디로 계정을 만들 때 낸다."""


def clean_id(login_id):
    """대소문자나 전각 문자만 다른 아이디를 같은 것으로 보도록 다듬어 반환한다."""
    return unicodedata.normalize('NFKC', login_id).casefold()


def _scrypt(password, salt, cost, block, parallel):
    """비밀번호의 해시 바이트를 반환한다."""
    return hashlib.scrypt(unicodedata.normalize('NFC', password).encode(), salt=salt, n=cost,
                          r=block, p=parallel, maxmem=256 * cost * block)


def hash_password(password):
    """비밀번호를 저장할 해시 문자열로 바꾼다."""
    salt = secrets.token_bytes(16)
    parts = [base64.b64encode(value).decode()
             for value in (salt, _scrypt(password, salt, COST, BLOCK, PARALLEL))]
    return '$'.join(['scrypt', str(COST), str(BLOCK), str(PARALLEL), *parts])


def matches(password, stored):
    """입력한 비밀번호가 저장된 해시와 맞는지 반환한다."""
    _, cost, block, parallel, salt, expected = stored.split('$')
    found = _scrypt(password, base64.b64decode(salt), int(cost), int(block), int(parallel))
    return secrets.compare_digest(found, base64.b64decode(expected))


def is_available(store, login_id):
    """아직 아무도 쓰지 않는 아이디인지 반환한다."""
    return not store._read('MATCH (u:Student {login_id: $id}) RETURN 1 AS found',
                           id=clean_id(login_id))


def create_account(store, name, login_id, password):
    """계정을 만들어 반환한다. 동시에 가입해도 DB 규칙이 같은 아이디를 하나만 허용한다."""
    account = {'student_id': f'student-{uuid4().hex}', 'name': name, 'login_id': clean_id(login_id)}
    values = {**account, 'password_hash': hash_password(password),
              'created_at': datetime.now(timezone.utc)}
    try:
        store._write(lambda tx: tx.run('CREATE (u:Student) SET u = $values',
                                       values=values).consume())
    except ConstraintError as error:
        raise DuplicateId(login_id) from error
    return account


def _find(store, key, value):
    """로그인 아이디나 학생 번호로 해시가 포함된 계정을 찾는다. 없으면 None이다."""
    rows = store._read(f'MATCH (u:Student {{{key}: $value}}) WHERE u.password_hash IS NOT NULL '
                       'RETURN u.student_id AS student_id, u.name AS name, '
                       'u.login_id AS login_id, u.password_hash AS hash', value=value)
    return rows[0] if rows else None


def log_in(store, login_id, password):
    """아이디와 비밀번호가 맞으면 로그인 시각을 남기고 계정을, 아니면 None을 반환한다."""
    account = _find(store, 'login_id', clean_id(login_id))
    if not account or not matches(password, account.pop('hash')):
        return None
    store._write(lambda tx: tx.run('MATCH (u:Student {student_id: $id}) SET u.last_login_at = $at',
                                   id=account['student_id'],
                                   at=datetime.now(timezone.utc)).consume())
    return account


def check_password(store, student_id, password):
    """비밀번호를 바꾸기 전에 현재 비밀번호가 맞는지 반환한다."""
    account = _find(store, 'student_id', student_id)
    return bool(account) and matches(password, account['hash'])


def set_password(store, student_id, password):
    """새 비밀번호의 해시로 바꾼다. 계정이 있었으면 True를 반환한다."""
    hashed = hash_password(password)
    return bool(store._write(lambda tx: tx.run(
        'MATCH (u:Student {student_id: $id}) WHERE u.password_hash IS NOT NULL '
        'SET u.password_hash = $hash RETURN u.student_id AS id',
        id=student_id, hash=hashed).single()))


def set_name(store, student_id, name):
    """학생의 이름을 바꾼다. 아이디와 학습 기록은 그대로다."""
    store._write(lambda tx: tx.run('MATCH (u:Student {student_id: $id}) SET u.name = $name',
                                   id=student_id, name=name).consume())


def temporary_password():
    """관리자가 학생에게 알려 줄 임시 비밀번호를 만들어 반환한다."""
    return ''.join(secrets.choice(EASY_LETTERS) for _ in range(10))


def list_accounts(store):
    """관리자 앱에 보여 줄 계정 목록을 이름순으로 반환한다."""
    return store._read('MATCH (u:Student) WHERE u.password_hash IS NOT NULL '
                       'RETURN u.student_id AS student_id, u.name AS name, '
                       'u.login_id AS login_id, u.created_at AS created_at, '
                       'u.last_login_at AS last_login_at ORDER BY u.name, u.login_id')
