"""호출어 대화의 순서를 정한다. 글자와 시각만 받으며 마이크·스피커·ROS를 사용하지 않는다."""
import re


class Dialog:
    """알아들은 말마다 재생할 안내 음성과 실행할 명령을 정하는 객체.

    안내 음성 이름은 sounds/sounds.yaml의 phrases와 같다.
    """

    def __init__(self, wake_word, listen_seconds, is_command):
        """is_command는 문장이 아는 명령인지 True/False로 답하는 함수다."""
        self.wake = re.compile(rf'\s*{re.escape(wake_word)}(?:[\s,.!?~]+|$)')
        self.listen_seconds = listen_seconds
        self.is_command = is_command
        self.deadline = None  # 명령을 기다리는 마감 시각. None이면 호출어 대기 중
        self.retried = False
        self.asked = None  # 이미 한 번 되물은 질문 ID

    def split_wake(self, text):
        """문장을 받을 때마다 호출한다. (호출어로 시작했는지, 호출어를 뺀 문장)을 반환한다."""
        called = False
        while match := self.wake.match(text):
            called, text = True, text[match.end():]
        return called, text.strip()

    def hear(self, text, busy=False):
        """한 마디를 알아들을 때마다 호출한다. (안내 음성 이름, 명령 문장)을 반환한다.

        없는 쪽은 None이다. busy는 작업 관리자가 다른 작업을 실행 중인지다.
        """
        called, text = self.split_wake(text)
        listening = self.deadline is not None
        if not (called or listening) or not (called or text):
            return None, None
        command = self.is_command(text)
        if busy:
            self.deadline = None
            return ('busy' if command or not text else None), None
        if command:
            self.deadline = None
            return None, text
        if not text:
            self.retried = False
            return self.wait('called')
        if not listening:
            return None, None  # "선생님" 뒤에 모르는 말이 이어지면 무시한다
        if self.retried:
            self.deadline = None
            return 'standby', None
        self.retried = True
        return self.wait('retry')

    def answer(self, text, prompt_id, choose):
        """작업 관리자의 질문을 받은 동안 hear 대신 호출한다. (안내 음성 이름, 선택지 ID)를 반환한다.

        호출어 없이도 답할 수 있다. choose는 문장에 맞는 선택지 ID나 None을 주는 함수다.
        알 수 없는 말은 질문마다 한 번만 되묻는다.
        """
        self.deadline = None
        called, text = self.split_wake(text)
        choice = choose(text)
        if choice:
            return None, choice
        if called:
            return ('called' if not text else 'busy' if self.is_command(text) else None), None
        if not text or self.asked == prompt_id:
            return None, None
        self.asked = prompt_id
        return 'retry', None

    def wait(self, sound):
        """hear에서 호출한다. 명령을 기다리는 상태로 바꾸고 (안내 음성, None)을 반환한다."""
        self.deadline = float('inf')  # 안내 음성이 끝난 뒤 start_timer가 정한다
        return sound, None

    def start_timer(self, now):
        """안내 음성 재생이 끝나면 호출한다. 기다리는 중이면 마감 시각(초)을 정한다."""
        if self.deadline is not None:
            self.deadline = now + self.listen_seconds

    def check_timeout(self, now, speaking):
        """주기적으로 호출한다. 말없이 마감을 넘기면 대기로 돌아가고 'standby'를 반환한다."""
        if self.deadline is None or speaking or now < self.deadline:
            return None
        self.deadline = None
        return 'standby'
