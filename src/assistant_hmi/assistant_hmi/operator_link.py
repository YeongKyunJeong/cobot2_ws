"""관리자 앱과 백엔드 사이의 통신을 맡는다.

상태는 WebSocket으로 받고, 목록 조회와 취소는 HTTP로 보낸다.
"""
import json

from PyQt5.QtCore import QObject, QThread, QUrl, pyqtSignal
from PyQt5.QtNetwork import (QNetworkAccessManager, QNetworkProxy, QNetworkReply,
                             QNetworkRequest)
from websockets.exceptions import WebSocketException
from websockets.sync.client import connect


class StatusLink(QThread):
    """화면이 멈추지 않도록 별도 흐름에서 상태를 받고, 끊기면 다시 연결한다."""

    received = pyqtSignal(dict)
    lost = pyqtSignal()

    def __init__(self, server, token, retry_seconds):
        """백엔드 주소, 접속 키, 재연결 간격(초)을 보관한다."""
        super().__init__()
        self.server, self.token, self.retry_seconds = server, token, retry_seconds
        self.socket = None

    def run(self):
        """앱이 끝날 때까지 상태를 받아 received로, 끊김은 lost로 알린다."""
        while not self.isInterruptionRequested():
            try:
                with connect(f'ws://{self.server}/ws/operator', proxy=None,
                             additional_headers={'Authorization': f'Bearer {self.token}'}) as link:
                    self.socket = link
                    for message in link:
                        self.received.emit(json.loads(message))
            except (OSError, WebSocketException):
                pass
            self.socket = None
            if not self.isInterruptionRequested():
                self.lost.emit()
                self.msleep(int(self.retry_seconds * 1000))

    def stop(self):
        """앱을 닫을 때 연결을 끊고 흐름이 끝나기를 기다린다."""
        self.requestInterruption()
        if self.socket:
            self.socket.close()
        self.wait()


class Api(QObject):
    """목록 조회와 취소를 보내고, 끝나면 결과를 받은 함수에 전달한다."""

    def __init__(self, server, token):
        """백엔드 주소와 접속 키를 보관한다."""
        super().__init__()
        self.server, self.token = server, token
        self.waiting = set()
        self.network = QNetworkAccessManager(self)
        self.network.setProxy(QNetworkProxy(QNetworkProxy.NoProxy))

    def _request(self, path):
        """접속 키를 담은 요청을 만들어 반환한다."""
        request = QNetworkRequest(QUrl(f'http://{self.server}/api/operator/{path}'))
        request.setRawHeader(b'Authorization', f'Bearer {self.token}'.encode())
        request.setHeader(QNetworkRequest.ContentTypeHeader, 'application/json')
        return request

    def get(self, path, done):
        """조회가 끝나면 done(결과, 오류 문장)을 호출한다."""
        self._finish(self.network.get(self._request(path)), done)

    def post(self, path, done, body=None):
        """body를 JSON으로 보낸다. 요청이 처리되면 done(결과, 오류 문장)을 호출한다."""
        self._finish(self.network.post(self._request(path), json.dumps(body or {}).encode()), done)

    def picture(self, path, done):
        """그림 파일을 받아 done(바이트, 오류 문장)을 호출한다."""
        self._finish(self.network.get(self._request(path)), done, raw=True)

    def _finish(self, reply, done, raw=False):
        """응답이 도착했을 때 JSON과 오류를 구분해 done에 전달한다."""
        # 보관하지 않으면 Python이 응답 객체를 도중에 정리해 답이 오지 않을 수 있다.
        self.waiting.add(reply)

        def finished():
            """응답을 읽어 전달하고 정리한다."""
            try:
                data = bytes(reply.readAll())
                body = data if raw and reply.error() == QNetworkReply.NoError else json.loads(data)
            except ValueError:
                body = None
            error = ''
            if reply.error() != QNetworkReply.NoError:
                detail = body.get('detail') if isinstance(body, dict) else None
                error = detail.get('message') if isinstance(detail, dict) else detail
                error = error or '백엔드에 연결할 수 없습니다'
            self.waiting.discard(reply)
            reply.deleteLater()
            done(None if error else body, error)
        reply.finished.connect(finished)


class Latest:
    """같은 종류의 요청을 되풀이할 때 앞의 답이 오기 전에는 새로 보내지 않는다. 밀리면 가장 최근 것만 보낸다."""

    def __init__(self, send, done):
        """send는 Api.get이나 Api.picture, done은 (경로, 결과, 오류 문장)을 받을 함수다."""
        self.send, self.done, self.waiting, self.next = send, done, False, None

    def ask(self, path):
        """path를 요청한다."""
        if self.waiting:
            self.next = path
            return
        self.waiting, self.next = True, None

        def got(result, error):
            """답을 전달하고, 그사이 밀린 요청이 있으면 보낸다."""
            self.waiting = False
            if self.next is None or self.next == path:
                self.done(path, result, error)
            if self.next is not None:
                self.ask(self.next)
        self.send(path, got)
