"""계정 만들기, 아이디 중복, 로그인, 비밀번호 바꾸기를 실제 Neo4j로 시험한다."""
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest

from assistant_hmi import accounts
from helpers import OPERATOR, PASSWORD, login


@pytest.fixture
def new_id(store):
    """시험용 새 아이디를 제공하고, 끝나면 그 아이디로 만든 계정을 지운다."""
    login_id = f'test-{uuid4()}'
    yield login_id
    store._write(lambda tx: tx.run('MATCH (u:Student {login_id: $id}) DETACH DELETE u',
                                        id=login_id).consume())


def sign_up(client, login_id, name='김학생', password='비밀 번호 1'):
    """계정을 만들고 HTTP 응답을 반환한다."""
    return client.post('/api/accounts', json={
        'name': name, 'login_id': login_id, 'password': password})


def test_sign_up_logs_in_and_hides_password(env, new_id):
    """가입하면 바로 로그인되고, 비밀번호는 해시로만 저장되며 응답에도 나오지 않는다."""
    client, store, _ = env
    assert client.post('/api/accounts/check', json={'login_id': new_id}).json()['available']
    reply = sign_up(client, new_id)
    assert reply.status_code == 201 and set(reply.json()) == {'student_id', 'name', 'login_id'}
    assert client.get('/api/me').json() == reply.json()
    row = store._read('MATCH (u:Student {login_id: $id}) RETURN properties(u) AS u', id=new_id)
    assert '비밀 번호 1' not in str(row) and row[0]['u']['password_hash'].startswith('scrypt$')
    client.post('/api/logout')
    assert client.get('/api/me').status_code == 401
    assert client.post('/api/login', json={
        'login_id': new_id.upper(), 'password': '비밀 번호 1'}).status_code == 200


def test_duplicate_id_is_refused(env, new_id):
    """대소문자만 다른 아이디도 겹친 것으로 막고, 이름이 같은 것은 허용한다."""
    client, _, prefix = env
    assert sign_up(client, new_id).status_code == 201
    for same in (new_id, new_id.upper(), f' {new_id} '):
        assert not client.post('/api/accounts/check', json={'login_id': same}).json()['available']
        assert sign_up(client, same, '다른 학생').status_code == 409
    assert sign_up(client, new_id + ' x').status_code == 422
    assert sign_up(client, new_id, name='  ').status_code == 422
    assert sign_up(client, new_id + 'b', password='세글자').status_code == 422
    login(client, prefix + 'a')
    assert client.get('/api/me').json()['name'] == 'A'


def test_simultaneous_sign_up_makes_one(store, new_id):
    """두 사람이 같은 순간에 같은 아이디로 가입해도 하나만 만들어진다."""
    def create(_):
        """계정을 만들고 성공 여부를 반환한다."""
        try:
            return bool(accounts.create_account(store, '학생', new_id, 'pw'))
        except accounts.DuplicateId:
            return False
    with ThreadPoolExecutor(4) as pool:
        assert sorted(pool.map(create, range(4))) == [False, False, False, True]


def test_wrong_login_tells_nothing(env):
    """없는 아이디와 틀린 비밀번호를 같은 문장으로 거절한다."""
    client, _, prefix = env
    wrong = client.post('/api/login', json={'login_id': prefix + 'a', 'password': 'x'})
    unknown = client.post('/api/login', json={'login_id': prefix + 'none', 'password': 'x'})
    assert wrong.status_code == unknown.status_code == 403 and wrong.json() == unknown.json()
    assert client.get('/api/me').status_code == 401


def test_password_change_ends_other_logins(env):
    """현재 비밀번호를 알아야 바꿀 수 있고, 바꾸면 다른 브라우저만 로그아웃된다."""
    client, _, prefix = env
    login(client, prefix + 'a')
    old = client.cookies['study_token']
    client.cookies.clear()
    login(client, prefix + 'a')
    change = {'current': 'x', 'new': '새 비밀번호'}
    assert client.post('/api/password', json=change).status_code == 403
    assert client.post('/api/password', json={**change, 'current': PASSWORD}).status_code == 200
    assert client.get('/api/me').status_code == 200
    client.cookies.clear()
    assert client.get('/api/me', headers={'cookie': f'study_token={old}'}).status_code == 401
    assert client.post('/api/login', json={
        'login_id': prefix + 'a', 'password': PASSWORD}).status_code == 403


def test_name_change_reaches_every_login(env):
    """이름을 바꾸면 다른 브라우저와 다음 로그인에도 보이고, 빈 이름은 거절한다."""
    client, _, prefix = env
    assert client.post('/api/name', json={'name': '장원영'}).status_code == 401
    login(client, prefix + 'a')
    old = client.cookies['study_token']
    client.cookies.clear()
    login(client, prefix + 'a')
    assert client.post('/api/name', json={'name': '  '}).status_code == 422
    assert client.post('/api/name', json={'name': ' 장원영 '}).json() == {'name': '장원영'}
    client.cookies.clear()
    assert client.get('/api/me', headers={'cookie': f'study_token={old}'}).json()['name'] == '장원영'
    login(client, prefix + 'a')
    assert client.get('/api/me').json()['name'] == '장원영'
    client.cookies.clear()
    login(client, prefix + 'b')
    assert client.get('/api/me').json()['name'] == 'B'


def test_operator_can_only_reset(env):
    """관리자는 해시 없이 목록을 보고 임시 비밀번호를 만들며, 그 학생의 로그인은 끊긴다."""
    client, _, prefix = env
    login(client, prefix + 'a')
    assert client.get('/api/operator/accounts').status_code == 401
    url = f'/api/operator/accounts/{prefix}a/password'
    assert client.post(url).status_code == 401
    listed = client.get('/api/operator/accounts', headers=OPERATOR).json()
    assert prefix + 'a' in [row['login_id'] for row in listed] and 'scrypt' not in str(listed)
    password = client.post(url, headers=OPERATOR).json()['password']
    assert client.get('/api/me').status_code == 401
    assert client.post('/api/login', json={
        'login_id': prefix + 'a', 'password': password}).status_code == 200
    assert client.post(url.replace('a/', 'none/'), headers=OPERATOR).status_code == 404
