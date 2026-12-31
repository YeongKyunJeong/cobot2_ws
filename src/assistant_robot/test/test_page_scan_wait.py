"""신호를 받아 한쪽만 훑게 하는 프로그램(scripts/page_scan_wait.py)의 시험. 로봇 대신 가짜 page_scan을 돌린다."""
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]/'scripts'))
pytest.importorskip('std_msgs')
import page_scan_wait as wait  # noqa: E402

FAKE = """import sys, time
print('실행', *sys.argv[1:])
time.sleep(.5)
if 'right' in sys.argv:
    print('12-31 16:00:00 중단: 펼친 책이 안 보임')
    print('HOME 도착')
    raise SystemExit(1)
"""


@pytest.fixture
def waiter(tmp_path, monkeypatch):
    (tmp_path/'fake.py').write_text(FAKE)
    monkeypatch.setattr(wait, 'SCAN', tmp_path/'fake.py')
    sent = []
    node = SimpleNamespace(create_publisher=lambda *_: SimpleNamespace(publish=lambda m: sent.append(json.loads(m.data))),
                           create_subscription=lambda *_: None)
    one = wait.Waiter(node, 'scan')
    return one, sent, lambda text: one.receive(SimpleNamespace(data=text))


def test_only_the_asked_page_is_scanned(waiter, capfd):
    one, sent, ask = waiter
    ask(' Left\n')
    one.work.join()
    assert '실행 scan --page left --auto --go-home' in capfd.readouterr().out
    assert sent == [dict(page='left', ok=True, message='다 훑음')]


def test_failure_reason_is_sent_back(waiter):
    one, sent, ask = waiter
    ask('right')
    one.work.join()
    assert sent == [dict(page='right', ok=False, message='중단: 펼친 책이 안 보임')]


def test_second_request_is_refused_while_scanning(waiter):
    one, sent, ask = waiter
    ask('left')
    ask('right')
    assert sent == [dict(page='right', ok=False, message='이미 훑는 중')]
    one.work.join()
    assert [s['page'] for s in sent] == ['right', 'left']


def test_unknown_word_does_not_move_the_robot(waiter):
    one, sent, ask = waiter
    ask('왼쪽 다 풀었어')
    assert one.work is None and not sent[0]['ok']
