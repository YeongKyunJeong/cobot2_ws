"""호출어 대화의 순서를 정한다. 글자와 시각만 받으며 마이크·스피커·ROS를 사용하지 않는다."""
import re

from .intent import find_number, find_page


class Dialog:
    """알아들은 말마다 재생할 안내 음성과 실행할 명령을 정하는 객체.

    안내 음성은 sounds/sounds.yaml의 phrases에 있는 이름이거나, 없으면 그대로 읽을 문장이다.
    """

    def __init__(self, wake_word, listen_seconds, is_command, guess=lambda text: None,
                 agree=lambda text: None, phantoms=(), ask_more=lambda text: None,
                 reply=lambda text: None, find_tidy=lambda text: ''):
        """is_command는 문장이 아는 명령인지 True/False로 답하는 함수다.

        guess는 모르는 문장의 (확인 질문, 명령 문장)이나 None을 준다. 명령 문장에 N번이 있으면
        번호를 묻는 질문이다. agree는 대답이 긍정이면 True,
        부정이면 False, 알 수 없으면 None을 주는 함수다. phantoms는 말끝에서 지울 정규식 목록이다.
        ask_more는 할 말이 빠진 명령의 (안내 음성 이름, 빠진 자리를 표시한 명령 문장)이나 None을 준다. 채점할 쪽의
        자리는 PAGE, 정리할 물건의 자리는 ITEMS다. find_tidy는 대답에서 ITEMS 자리에 넣을 말이나 빈 문자열을 준다.
        reply는 시간을 묻는 말처럼 로봇 없이 바로 답할 수 있는 말의 대답이나 None을 준다.
        """
        self.wake = re.compile(rf'\s*{re.escape(wake_word)}(?:[\s,.!?~]+|$)')
        self.tail = re.compile(
            rf'(?:[\s,.!?~]*(?:^|(?<=[\s,.!?~]))(?:{"|".join([re.escape(wake_word), *phantoms])})[\s,.!?~]*)+$')
        self.listen_seconds = listen_seconds
        self.is_command, self.guess, self.agree = is_command, guess, agree
        self.ask_more, self.reply, self.find_tidy = ask_more, reply, find_tidy
        self.pending = None  # 확인 질문을 하고 긍정을 기다리는 명령 문장
        self.deadline = None  # 명령을 기다리는 마감 시각. None이면 호출어 대기 중
        self.retried = False
        self.asked = None  # 이미 한 번 되물은 질문 ID

    def split_wake(self, text):
        """문장을 받을 때마다 호출한다. (호출어로 시작했는지, 호출어를 뺀 문장)을 반환한다.

        Whisper가 말끝에 지어낸 말과 호출어도 뺀다.
        """
        called = False
        while match := self.wake.match(text):
            called, text = True, text[match.end():]
        return called, self.tail.sub('', text).strip()

    def hear(self, text, busy=False):
        """한 마디를 알아들을 때마다 호출한다. (안내 음성 이름, 명령 문장)을 반환한다.

        없는 쪽은 None이다. busy는 작업 관리자가 다른 작업을 실행 중인지다.
        """
        called, text = self.split_wake(text)
        listening = self.deadline is not None
        if not (called or listening) or not (called or text):
            return None, None
        if said := self.reply(text):
            self.deadline = self.pending = None
            return said, None
        command = self.is_command(text)
        pending, self.pending = self.pending, None
        if busy:
            self.deadline = None
            return ('busy' if command or not text else None), None
        if command:
            return self.order(text)
        if not text:
            self.retried = False
            return self.wait('called')
        if pending and 'N번' in pending:
            return self.take_number(text, pending)
        if pending and 'PAGE' in pending:
            return self.take_blank(text, pending, 'PAGE', find_page(text), 'page')
        if pending and 'ITEMS' in pending:
            return self.take_blank(text, pending, 'ITEMS', self.find_tidy(text), 'tidy_items')
        agreed = self.agree(text) if pending else None
        if agreed:
            return self.order(pending)
        guessed = self.guess(text) if agreed is None else None
        if guessed:
            question, self.pending = guessed
            self.retried = self.retried and listening
            return self.wait(question)
        if not listening:
            return None, None  # "선생님" 뒤에 명령이 아닌 말이 이어지면 무시한다
        if self.retried:
            self.deadline = None
            return 'standby', None
        self.retried = True
        return self.wait('retry')

    def order(self, command):
        """명령이 정해지면 hear에서 호출한다. 채점할 쪽이나 정리할 물건이 빠졌으면 먼저 묻고, 아니면 명령을 낸다."""
        question = self.ask_more(command)
        if question:
            self.retried = False
            sound, self.pending = question
            return self.wait(sound)
        self.deadline = None
        return None, command

    def take_blank(self, text, pending, mark, found, sound):
        """쪽이나 물건을 물은 뒤 명령이 아닌 말을 들으면 hear에서 호출한다. hear와 같은 값을 반환한다.

        found는 대답에서 찾은 말이고 명령 문장의 mark 자리에 넣는다. 못 찾았으면 sound로 한 번 더 묻고,
        또 못 찾거나 거절하면 대기로 돌아간다.
        """
        if found:
            self.deadline = None
            return None, pending.replace(mark, found)
        if self.retried or self.agree(text) is False:
            self.deadline = None
            return 'standby', None
        self.retried, self.pending = True, pending
        return self.wait(sound)

    def take_number(self, text, pending):
        """번호를 물은 뒤 명령이 아닌 말을 들으면 hear에서 호출한다. hear와 같은 값을 반환한다.

        글자로 적힌 번호는 맞는지 확인한다. 번호가 없으면 한 번 더 묻고, 거절하면 대기로 돌아간다.
        """
        number, sure = find_number(text)
        if number:
            command = pending.replace('N', number)
            if sure:
                self.deadline = None
                return None, command
            self.pending = command
            return self.wait(f'{number}번 맞나요?')
        if self.retried or self.agree(text) is False:
            self.deadline = None
            return 'standby', None
        self.retried, self.pending = True, pending
        return self.wait('number')

    def answer(self, text, prompt_id, choose):
        """작업 관리자의 질문을 받은 동안 hear 대신 호출한다. (안내 음성 이름, 선택지 ID)를 반환한다.

        호출어 없이도 답할 수 있다. choose는 문장에 맞는 선택지 ID나 None을 주는 함수다.
        알 수 없는 말은 질문마다 한 번만 되묻는다.
        """
        self.deadline = self.pending = None
        called, text = self.split_wake(text)
        choice = choose(text)
        if choice:
            return None, choice
        if called:
            return self.reply(text) or ('called' if not text else 'busy' if self.is_command(text) else None), None
        if not text or self.asked == prompt_id:
            return None, None
        self.asked = prompt_id
        return 'retry', None

    def wait(self, sound):
        """hear에서 호출한다. 명령을 기다리는 상태로 바꾸고 (안내 음성, None)을 반환한다."""
        self.deadline = float('inf')  # 안내 음성이 끝난 뒤 start_timer가 정한다
        return sound, None

    def hint(self, call_hint, listen_hint):
        """받아쓰기 직전에 호출한다. 지금 기다리는 말에 맞는 힌트를, 네/아니요나 쪽, 번호를 기다리면 None을 반환한다."""
        if self.deadline is None:
            return call_hint
        return None if self.pending and 'ITEMS' not in self.pending else listen_hint

    def start_timer(self, now):
        """안내 음성 재생이 끝나면 호출한다. 기다리는 중이면 마감 시각(초)을 정한다."""
        if self.deadline is not None:
            self.deadline = now + self.listen_seconds

    def check_timeout(self, now, speaking):
        """주기적으로 호출한다. 말없이 마감을 넘기면 대기로 돌아가고 'standby'를 반환한다."""
        if self.deadline is None or speaking or now < self.deadline:
            return None
        self.deadline = self.pending = None
        return 'standby'
