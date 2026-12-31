"""관리자 앱의 화면들이 함께 쓰는 표시 부품과 상태 문구를 모아 둔다.

입력은 상태 코드와 글자, 출력은 PyQt 부품이다. 통신이나 로봇에는 접근하지 않는다.
색은 확인하거나 조치할 것이 있을 때만 쓴다. 정상과 진행 중은 무채색으로 둔다.
"""
from datetime import datetime
from html import escape

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import (QButtonGroup, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QPushButton,
                             QTableWidget, QTableWidgetItem, QTextBrowser, QVBoxLayout)

from .messages import ITEM_NAMES
from .path_block import NO_PATH, is_blocked

UNKNOWN = ('확인 불가', 'warn')
FAR = 5.0      # 계획한 길에서 이만큼(mm) 벗어나면 알린다. 지난 실기에서는 2mm를 넘지 않았다.

# 상태 코드를 화면 문구와 색으로 바꾸는 표. 표에 없는 값은 코드를 그대로 보여 준다.
PHASES = {
    'INTERPRETING': ('요청 해석', 'info'), 'OBSERVING': ('관측', 'info'),
    'WAITING_USER': ('학생 응답 대기', 'info'), 'GRADING': ('채점 · 안내', 'info'),
    'SOLVING': ('풀이 · 검산', 'info'),
    'EXECUTING': ('로봇 동작', 'info'), 'VERIFYING': ('결과 확인', 'info'),
    'SUCCEEDED': ('완료', 'good'), 'PREVIEWED': ('미리보기 완료 · 실기 미실행', 'warn'),
    'CANCELING': ('취소 중', 'warn'), 'CANCELED': ('취소 완료', 'plain'),
    'FAILED': ('실패', 'bad'), 'BLOCKED': ('보류 · 현장 확인', 'bad')}
ROBOT = {'OFFLINE': ('연결 안 됨', 'bad'), 'INITIALIZING': ('준비 중', 'warn'),
         'READY': ('대기', 'good'), 'MOVING': ('이동 중', 'info'), 'HOLDING': ('물건 보유', 'info'),
         'WRITING': ('판서 중', 'info'), 'STOPPED': ('정지', 'warn'), 'ERROR': ('오류', 'bad'),
         'UNKNOWN': UNKNOWN}
# 운영 현황 맨 위에 크게 적을 말. 여기 없는 상태는 정상 진행 중이다.
VERDICTS = {'WAITING_USER': '학생의 답을 기다리는 중', 'SUCCEEDED': '작업을 마쳤습니다',
            'PREVIEWED': '미리보기만 마쳤습니다', 'CANCELING': '취소하는 중',
            'CANCELED': '작업을 취소했습니다', 'FAILED': '작업이 실패했습니다',
            'BLOCKED': '현장 확인이 필요합니다'}
SAFETY = {'NORMAL': ('정상', 'good'), 'PROTECTIVE_STOP': ('보호 정지', 'bad'),
          'EMERGENCY_STOP': ('비상정지', 'bad'), 'UNKNOWN': UNKNOWN}
GRIPPER = {'OPEN': ('열림', 'plain'), 'MOVING': ('움직이는 중', 'info'),
           'CLOSED': ('닫힘', 'plain'), 'HOLDING': ('파지 확인', 'info'),
           'UNKNOWN': ('파지 상태 확인 필요', 'warn'), 'ERROR': ('오류', 'bad')}
AI = {'OFFLINE': ('연결 안 됨', 'bad'), 'LOADING': ('준비 중', 'warn'), 'READY': ('대기', 'good'),
      'INTERPRETING': ('요청 해석 중', 'info'), 'DETECTING': ('물건 찾는 중', 'info'),
      'READING': ('교재 판독 중', 'info'), 'GRADING': ('채점 중', 'info'),
      'SPEAKING': ('음성 안내 중', 'info'), 'SOLVING': ('풀이 생성 중', 'info'),
      'CHECKING': ('결과 확인 중', 'info'), 'ERROR': ('오류', 'bad'), 'UNKNOWN': UNKNOWN}
AI_PARTS = {'interpret': '요청 이해', 'solve': '풀이', 'camera': '카메라', 'voice': '음성', 'vision': '물건 인식', 'grade': '채점'}
CHECKS = {'PASSED': ('통과', 'good'), 'FAILED': ('실패', 'bad'), 'UNKNOWN': ('확인 불가', 'warn'),
          '': ('아직 없음', 'plain')}
OBJECTS = {**ITEM_NAMES, 'board_marker': '마카'}
STAGES = {'WRITING': '판서', 'VIEWING': '촬영 자세로 이동', 'RETREATING': '물러나기',
          'INTERPRET': '요청 확인', 'READ_PAGE': '페이지 읽기', 'SELECT_INTENT': '도움 종류 묻기',
          'SELECT_PROBLEM': '문항 묻기', 'SELECT_PAGE': '쪽 묻기',
          'CONFIRM_GRADE': '채점할지 묻기', 'SPEAKING': '음성 안내', 'GRADE': '채점',
          'CONFIRM_PROBLEM': '문항 확인', 'SOLVE': '풀이 생성',
          'WRITE': '판서', 'VIEW': '관측 자세로 이동', 'LOCATE': '물건 찾기', 'INVENTORY': '자리 확인',
          'FETCH_ITEM': '가져오기 시작', 'RETURN_ITEM': '정리 시작', 'OBSERVING': '물건 보기', 'GRASPING': '집기',
          'MOVING': '옮기는 중', 'PLACING': '내려놓기', 'VERIFYING': '놓은 것 확인',
          'VERIFY': '놓인 위치 확인', 'TRANSFER': '옮기기', 'SELECT_ITEM': '물건 고르기 묻기',
          'RECOVER_OPEN': '복구 · 그리퍼 열기', 'RECOVER_HOME': '복구 · 홈 복귀', 'RECOVERED': '복구 완료',
          'CLOSE_BOOK': '책 닫기 안내', 'WAIT_ROBOT_READY': '안전 확인 대기'}
INTENTS = {'GRADE': '채점', 'HINT': '힌트', 'SOLVE': '풀이', 'PREPARE': '준비', 'FETCH': '가져오기',
           'RETURN': '일부 정리', 'CLEANUP': '정리'}
MODES = {'MOCK': '모의 환경', 'REAL': '실기 환경'}
STEP_MARKS = {'DONE': ('✓', 'good'), 'ACTIVE': ('●', 'warn'), 'WAITING': ('○', 'plain'),
              'STOPPED': ('■', 'bad'), 'SKIPPED': ('–', 'plain'), 'UNRESOLVED': ('!', 'warn')}
PROBLEM_PHASES = ('FAILED', 'BLOCKED', 'CANCELED')


def label(text='', name='', tone=''):
    """글자 표시를 만든다. 요청 문장이 서식으로 해석되지 않도록 일반 글자로만 표시한다."""
    result = QLabel(text)
    result.setTextFormat(Qt.PlainText)
    result.setObjectName(name)
    result.setProperty('tone', tone)
    return result


def show(target, value):
    """(문구, 색) 값을 글자 표시에 반영한다. 화면을 갱신할 때마다 사용한다."""
    text, tone = value
    target.setText(text)
    if target.property('tone') != tone:
        target.setProperty('tone', tone)
        target.style().unpolish(target)
        target.style().polish(target)


def card(*rows):
    """제목이나 내용을 세로로 담은 상자를 만들어 반환한다."""
    frame = QFrame(objectName='card')
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(20, 16, 20, 16)
    layout.setSpacing(12)
    for row in rows:
        layout.addLayout(row) if isinstance(row, (QHBoxLayout, QGridLayout)) \
            else layout.addWidget(row)
    return frame


def side_by_side(*items):
    """여러 요소를 한 줄에 놓은 배치를 반환한다. None 자리는 빈 공간으로 벌린다."""
    layout = QHBoxLayout()
    layout.setSpacing(14)
    for item in items:
        layout.addStretch() if item is None else layout.addWidget(item)
    return layout


def choices(*names):
    """하나만 고를 수 있는 버튼 묶음과 그 배치를 만든다."""
    group, layout = QButtonGroup(), QHBoxLayout()
    layout.setSpacing(0)
    for number, name in enumerate(names):
        button = QPushButton(name, objectName='choice', checkable=True)
        group.addButton(button, number)
        layout.addWidget(button)
    group.button(0).setChecked(True)
    return group, layout


def gap_text(gap, title=''):
    """계획한 길과의 차이를 (문구, 색)으로 반환한다. FAR를 넘으면 노란색이다."""
    return ('' if title else '-', '') if gap is None else (f'{title}{gap:.1f} mm', 'warn' if gap > FAR else '')


def clear(layout):
    """다시 그리기 전에 배치 안의 요소를 모두 없앤다."""
    while layout.count():
        widget = layout.takeAt(0).widget()
        if widget:
            widget.deleteLater()


def local_time(text, pattern='%H:%M:%S'):
    """백엔드의 시각 문자열을 이 PC의 시간대로 바꿔 반환한다. 없으면 '-'다."""
    return datetime.fromisoformat(text).astimezone().strftime(pattern) if text else '-'


def table(headers, stretch):
    """읽기 전용 표를 만들어 반환한다. stretch는 남는 너비를 차지할 열 번호다."""
    result = QTableWidget(0, len(headers))
    result.setHorizontalHeaderLabels(headers)
    result.setEditTriggers(QTableWidget.NoEditTriggers)
    result.setSelectionBehavior(QTableWidget.SelectRows)
    result.setSelectionMode(QTableWidget.SingleSelection)
    result.setShowGrid(False)
    result.setWordWrap(True)
    result.verticalHeader().hide()
    header = result.horizontalHeader()
    header.setHighlightSections(False)
    header.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    header.setSectionResizeMode(QHeaderView.ResizeToContents)
    header.setSectionResizeMode(stretch, QHeaderView.Stretch)
    return result


def fill(target, rows):
    """표의 내용을 바꾼다. 각 칸은 문자열 또는 (문구, 색)이다."""
    colors = {'warn': '#8a5200', 'bad': '#b3261e'}
    target.setRowCount(len(rows))
    for y, row in enumerate(rows):
        for x, value in enumerate(row):
            text, tone = value if isinstance(value, tuple) else (value, '')
            item = QTableWidgetItem(text)
            item.setToolTip(text)
            if tone in colors:
                item.setForeground(QColor(colors[tone]))
            target.setItem(y, x, item)
    target.resizeRowsToContents()


class ChatView(QTextBrowser):
    """학생의 말은 오른쪽, Doorain의 말은 왼쪽에 두고, 사이에 시각·단계·코드를 작게 적는다."""

    def __init__(self):
        """읽기 전용으로 시작한다."""
        super().__init__(objectName='chat')
        self.lines, self.following = None, True
        self.setMinimumHeight(260)
        self.verticalScrollBar().rangeChanged.connect(self._to_end)

    def _to_end(self, _, end):
        """글자 배치가 끝나 길이가 바뀌면 맨 아래로 내린다. 위쪽을 읽는 중이면 그대로 둔다."""
        if self.following:
            self.verticalScrollBar().setValue(end)

    def update_lines(self, lines):
        """대화가 바뀌었을 때만 다시 그린다. 맨 아래를 보고 있었으면 새 줄을 따라 내려간다."""
        if lines == self.lines:
            return
        bar = self.verticalScrollBar()
        place, self.following = bar.value(), bar.value() >= bar.maximum() - 4
        self.lines = lines
        self.setHtml(''.join(map(self._row, lines)) or '<p style="color:#4a5a78">아직 나눈 말이 없습니다</p>')
        bar.setValue(bar.maximum() if self.following else place)

    @staticmethod
    def _row(line):
        """줄 하나를 HTML로 바꾼다."""
        at = local_time(line['at'])
        if line['who'] == 'STEP':
            _, (phase, tone), note = event_row(line)
            code = '' if line['code'] in ('OK', '') else f" · <b>{escape(line['code'])}</b>"
            color = {'bad': '#b3261e', 'warn': '#8a5200'}.get(tone, '#4a5a78')
            return (f'<p style="margin:3px 0; color:{color}; font-size:13px">{at}&nbsp;&nbsp;{escape(phase)}'
                    f"{'' if note == '-' else ' · ' + escape(note)}{code}</p>")
        mine = line['who'] == 'STUDENT'
        name, back, empty = ('학생', '#dbe6fa', '<td width="22%"></td>') if mine else (
            'Doorain', '#eef1f6', '<td width="22%"></td>')
        said = (f'<td bgcolor="{back}" style="padding:9px 13px"><span style="color:#4a5a78; font-size:12px">'
                f"{name} · {at}</span><br>{escape(line['text'])}</td>")
        return ('<table width="100%" cellspacing="0" style="margin:7px 0"><tr>'
                + (empty + said if mine else said + empty) + '</tr></table>')


def event_row(event):
    """이력 한 건을 표의 (시각, 단계, 내용) 형식으로 바꾼다."""
    note = ' · '.join(part for part in (
        OBJECTS.get(event['current_object_id'], event['current_object_id']),
        STAGES.get(event['stage'], event['stage']), NO_PATH if is_blocked(event) else '', event['detail']) if part)
    return [local_time(event['at']), PHASES.get(event['phase'], (event['phase'], 'plain')),
            note or '-']
