"""한 세션에서 학생과 Doorain이 주고받은 말과 진행 단계를 시간순으로 모은다.

입력은 요청, 답, 작업 상태이고 출력은 화면에 그릴 줄 목록이다. 학생에게는 대화만, 관리자에게는 단계와
코드까지 보낸다. 다시 볼 기록은 DB에 따로 남으므로 여기서는 저장하지 않는다.
"""
from .messages import student_message
from .records import EVENT_FIELDS, FINAL_PHASES

KEEP = 80    # 화면에 남길 줄 수


def spoken(state):
    """이 상태에서 Doorain이 학생에게 할 말을 반환한다. 진행 중이라 할 말이 없으면 빈 문자열이다."""
    phase, grades = state['phase'], state['grades']
    if state['prompt_id']:
        return state['question']
    if state['intent'] == 'HINT' and grades and phase not in FINAL_PHASES:
        return grades[0]['hint']
    if state['intent'] == 'GRADE' and phase == 'SUCCEEDED' and grades:
        right = sum(grade['grade_state'] == 'CORRECT' for grade in grades)
        return f'{len(grades)}문제 중 {right}문제를 맞혔어요'
    if phase in FINAL_PHASES or phase == 'BLOCKED' or state['stage'] == 'WAIT_ROBOT_READY':
        return student_message(state)
    return ''


class ChatLog:
    """현재 세션의 대화와 진행을 보관한다."""

    def __init__(self):
        """빈 기록으로 시작한다."""
        self.lines, self.count = [], 0

    def clear(self):
        """세션이 바뀌면 이전 학생의 대화를 지운다."""
        self.lines = []

    def add(self, who, at, task_id, text='', **values):
        """줄 하나를 더해 반환한다. who는 STUDENT, DOORAIN, STEP(진행 단계) 중 하나다."""
        self.count += 1
        line = {'id': self.count, 'who': who, 'at': at.isoformat(), 'task_id': task_id,
                'text': text, **values}
        self.lines = [*self.lines, line][-KEEP:]
        return line

    def remove(self, line):
        """접수되지 않은 말을 지운다."""
        self.lines = [one for one in self.lines if one is not line]

    def _last(self, *who):
        """who가 남긴 마지막 줄을 반환한다. 없으면 빈 dict다."""
        return next((line for line in reversed(self.lines) if line['who'] in who), {})

    def follow(self, state):
        """새 상태의 단계와 Doorain의 말을 더한다. 바로 앞과 같은 내용은 다시 넣지 않는다."""
        task, at = state['task_id'], state['stamp']
        step = {key: state[key] for key in EVENT_FIELDS}
        last = self._last('STEP')
        if last.get('task_id') != task or any(last[key] != step[key] for key in EVENT_FIELDS):
            self.add('STEP', at, task, **step)
        text, last = spoken(state), self._last('STUDENT', 'DOORAIN')
        if text and (last.get('who'), last.get('task_id'), last.get('text')) != ('DOORAIN', task, text):
            self.add('DOORAIN', at, task, text, hint=state['intent'] == 'HINT'
                     and state['phase'] not in FINAL_PHASES and not state['prompt_id'])

    def for_student(self):
        """대화만 반환한다. 단계와 코드는 넣지 않는다."""
        return [{key: line[key] for key in ('id', 'who', 'at', 'text')}
                for line in self.lines if line['who'] != 'STEP']

    def for_operator(self):
        """진행 단계까지 모두 반환한다. 힌트 내용은 학생만 보므로 말했다는 사실만 남긴다."""
        return [{**line, 'text': '(힌트를 알려 주었습니다)'} if line.get('hint') else line
                for line in self.lines]
