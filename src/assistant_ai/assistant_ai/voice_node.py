"""음성 입력과 출력을 ROS에 연결하는 노드. 마이크, 스피커, GPU를 사용하며 로봇을 움직이지 않는다.

입력: 마이크, task/state, ai/speak 목표. 출력: task/submit·task/answer 요청, input/state, ai/state/voice, 스피커.
음성을 저장하거나 외부로 보내지 않는다. 호출어 뒤에 한 말을 규칙이 모를 때만 받아쓴 글자를 LLM에 보낸다.
로그에는 제출한 명령과 대답만 남긴다. 시험할 때 log_heard를 켜면 들은 말을 모두 글자로 남긴다.
"""
import queue
import threading
import time
import uuid
from pathlib import Path

import numpy as np
import rclpy
import yaml
from ament_index_python.packages import get_package_share_directory
from assistant_interfaces.action import Speak
from assistant_interfaces.msg import InputState, TaskState
from assistant_interfaces.srv import AnswerPrompt, SubmitTask
from rclpy.action import ActionServer, CancelResponse
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import ExternalShutdownException, MultiThreadedExecutor
from rclpy.node import Node

from .clock import answer_time
from .intent import KEYWORDS, ask_number, ask_page, ask_tidy, choose, find_tidy, interpret
from .llm import Guesser
from .reading import to_speech
from .speaker import Ahead, Voice, play, read_sound
from .speech import load_model, loudness, split_speech, transcribe
from .status import LATCHED, Status
from .tone import soften
from .voice import Dialog


class Utterance:
    """ai/speak로 들어온 읽을 문장 하나. 재생을 마치면 code에 결과를 담고 done을 켠다."""

    def __init__(self, goal):
        """액션 목표를 받아 재생을 기다리는 상태로 만든다."""
        self.goal = goal
        self.code, self.detail = '', ''
        self.done = threading.Event()


class VoiceNode(Node):
    """듣기와 말하기를 번갈아 하며 작업 관리자와 주고받는 노드.

    마이크와 스피커는 run을 실행하는 스레드만 다룬다. ROS 콜백은 jobs에 할 말을 넣는다.
    """

    def __init__(self):
        """설정과 모델을 읽고 통신을 연다. 누락된 설정이 있으면 예외가 난다."""
        super().__init__('input_adapter', automatically_declare_parameters_from_overrides=True)
        self.status = Status(self, 'voice')
        self.config = {name: self.get_parameter(name).value for name in (
            'sample_rate', 'block_seconds', 'end_silence_seconds', 'speech_threshold',
            'speech_pad_seconds', 'max_seconds', 'microphone', 'wake_word', 'idle_phases',
            'yes_words', 'no_words', 'call_hint', 'listen_hint',
            'phantoms', 'quiet_db', 'quiet_logprob', 'log_heard', 'time_sentences',
            'utc_offset_hours')}
        self.keywords = {key: self.get_parameter(key.lower() + '_keywords').value
                         for key in KEYWORDS}
        self.dialog = Dialog(self.config['wake_word'], self.get_parameter('listen_seconds').value,
                             lambda text: interpret(text, self.keywords)[0] != 'UNKNOWN',
                             self.guess, self.agree, self.config['phantoms'],
                             lambda text: ask_page(text, self.keywords) or ask_tidy(text, self.keywords),
                             lambda text: answer_time(text, self.config['time_sentences'],
                                                      self.config['utc_offset_hours']),
                             lambda text: find_tidy(text, self.keywords))
        self.guesser = self.open_guesser()
        self.sounds = Path(get_package_share_directory('assistant_ai')) / 'sounds'
        config = yaml.safe_load((self.sounds / 'sounds.yaml').read_text())
        self.phrases = config['phrases']
        self.voice = Voice(config)
        self.ahead = Ahead(lambda text: self.voice.tell(to_speech(soften(text))))  # 다른 노드가 보낸 '~습니다'도 부드럽게 말한다
        self.model = load_model(self.get_parameter('whisper_model').value)
        transcribe(self.model, np.zeros(self.config['sample_rate'], np.float32), None)

        self.jobs = queue.Queue()  # 말할 것: 안내 음성 이름, 확인 질문, Utterance
        self.audio = np.zeros(0, np.float32)
        self.task = TaskState()
        self.answered = None  # 이미 답을 보낸 질문 ID
        self.state = InputState(state='IDLE', code='OK')

        def name(key):
            """설정에 적힌 토픽·서비스·액션 이름을 반환한다."""
            return self.get_parameter(key).value
        self.state_pub = self.create_publisher(InputState, name('input_state_topic'), LATCHED)
        self.create_timer(name('state_period_seconds'), self.publish_state)
        self.create_subscription(TaskState, name('task_state_topic'), self.on_task, LATCHED)
        self.submit_client = self.create_client(SubmitTask, name('submit_service'))
        self.answer_client = self.create_client(AnswerPrompt, name('answer_service'))
        self.speak_server = ActionServer(
            self, Speak, name('speak_action'), self.on_speak,
            callback_group=ReentrantCallbackGroup(),
            cancel_callback=lambda goal: CancelResponse.ACCEPT)

    # 규칙이 모르는 말 --------------------------------------------------------

    def open_guesser(self):
        """생성자에서 호출한다. LLM 연결을 반환하며, 끄거나 쓸 수 없으면 None을 반환한다."""
        model = self.get_parameter('llm_model').value
        try:
            return Guesser(model, self.get_parameter('llm_timeout_seconds').value) if model else None
        except Exception as error:  # LLM 없이도 정해진 명령은 처리한다
            self.get_logger().warning(f'LLM을 쓰지 않습니다: {type(error).__name__}')
            return None

    def guess(self, text):
        """Dialog가 모르는 말을 들으면 호출한다. (확인 질문, 명령 문장)이나 None을 반환한다."""
        try:
            asked = ask_number(text, self.keywords)
            if asked or not self.guesser:
                return asked
            guessed = self.guesser.guess(text)
            self.detail(f'LLM | "{text}" → {guessed}')
            return guessed
        except Exception as error:  # 인터넷이 끊겨도 음성 입력은 계속한다
            self.get_logger().warning(f'LLM 응답 실패: {type(error).__name__}')
            return None

    def agree(self, text):
        """확인 질문의 대답이 긍정이면 True, 부정이면 False, 알 수 없으면 None을 반환한다."""
        return choose(text, [(True, '맞아요'), (False, '아니에요')],
                      self.config['yes_words'], self.config['no_words'])

    # ROS 콜백 --------------------------------------------------------------

    def on_task(self, message):
        """task/state 콜백. 최신 작업 상태를 보관하고, 풀이가 오면 음성을 미리 만들고, 질문을 입력 상태에 반영한다."""
        self.task = message
        self.ahead.prepare(message.explanation)
        if self.state.state in ('IDLE', 'LISTENING'):
            self.rest()

    def on_speak(self, goal):
        """ai/speak 목표 콜백. 재생이 끝나거나 취소될 때까지 기다렸다가 결과를 반환한다."""
        utterance = Utterance(goal)
        if goal.request.text.strip():
            self.jobs.put(utterance)
            while rclpy.ok() and not utterance.done.wait(0.1):
                pass
        else:
            utterance.code, utterance.detail = 'EMPTY_TEXT', '읽을 문장이 없습니다.'
        if utterance.code == 'OK':
            goal.succeed()
        elif utterance.code == 'CANCELED':
            goal.canceled()
        else:
            goal.abort()
        return Speak.Result(completed=utterance.code == 'OK', code=utterance.code,
                            detail=utterance.detail)

    def publish_state(self):
        """상태가 바뀔 때와 주기적으로 호출한다. 현재 입력 상태를 발행한다."""
        self.state.stamp = self.get_clock().now().to_msg()
        self.state_pub.publish(self.state)

    # 작업 관리자에게 보내기 ------------------------------------------------

    def send(self, client, request, request_id, on_reject, on_accept=lambda: None):
        """명령이나 대답을 확정했을 때 호출한다. 결과를 기다리지 않고 보낸다.

        접수되면 on_accept()를, 작업 관리자가 없거나 거절하면 입력 상태에 사유를 싣고
        on_reject(code)를 부른다.
        """
        def fail(code, detail):
            """보내지 못했거나 거절됐을 때 호출한다. 사유를 상태와 로그에 남긴다."""
            self.get_logger().warning(f'전달 실패 {code} {detail}')
            self.set_state('ERROR', request_id, code, detail)
            on_reject(code)

        def finish(future):
            """응답이 오면 호출한다. 접수되면 대기 상태로 돌아간다."""
            response = future.result()
            if response.accepted:
                self.rest()
                on_accept()
            else:
                fail(response.code, response.detail)

        self.set_state('SUBMITTING', request_id)
        if client.service_is_ready():
            client.call_async(request).add_done_callback(finish)
        else:
            fail('NO_TASK_MANAGER', '작업 관리자가 실행 중이 아닙니다.')

    def submit(self, text):
        """명령을 알아들었을 때 호출한다. 새 요청 ID를 붙여 task/submit으로 보낸다."""
        self.get_logger().info(f'명령: {text}')
        request = SubmitTask.Request(request_id=str(uuid.uuid4()), source='VOICE', text=text)
        sound = {'FETCH': 'fetch', 'RETURN': 'tidy', 'CLEANUP': 'tidy'}.get(
            interpret(text, self.keywords)[0])
        self.send(self.submit_client, request, request.request_id,
                  lambda code: self.jobs.put('busy') if code == 'BUSY' else None,
                  lambda: self.jobs.put(sound) if sound else None)

    def answer(self, task, choice):
        """질문의 답을 알아들었을 때 호출한다. 고른 선택지를 task/answer로 보낸다."""
        self.get_logger().info(f'대답: {choice}')
        self.answered = task.prompt_id

        def reopen(code):
            """답이 거절되면 호출한다. 같은 질문에 다시 답할 수 있게 한다."""
            self.answered = None
        self.send(self.answer_client, AnswerPrompt.Request(
            task_id=task.task_id, prompt_id=task.prompt_id, choice_id=choice), '', reopen)

    # 상태 ------------------------------------------------------------------

    def set_state(self, state, request_id='', code='OK', detail=''):
        """입력 상태를 바꾸고 바로 발행한다."""
        self.state = InputState(state=state, request_id=request_id, code=code, detail=detail)
        self.publish_state()

    def rest(self):
        """한 가지 처리를 마칠 때마다 호출한다. 명령이나 대답을 기다리면 LISTENING, 아니면 IDLE이다."""
        waiting = self.dialog.deadline is not None or self.is_asked(self.task)
        self.set_state('LISTENING' if waiting else 'IDLE')

    def is_asked(self, task):
        """작업 상태에 아직 답하지 않은 질문이 있는지 반환한다."""
        return (task.phase == 'WAITING_USER' and bool(task.prompt_id)
                and task.prompt_id != self.answered)

    # 듣기와 말하기 ----------------------------------------------------------

    def hear(self, text):
        """한 마디를 받아쓸 때마다 호출한다. 명령이나 대답이면 보내고, 할 말이 있으면 jobs에 넣는다.

        무엇을 했는지 로그에 적을 짧은 글로 반환한다.
        """
        task = self.task
        command = choice = None
        if self.is_asked(task):
            choices = [(item.choice_id, item.label) for item in task.choices]
            sound, choice = self.dialog.answer(text, task.prompt_id, lambda answer: choose(
                answer, choices, self.config['yes_words'], self.config['no_words']))
        else:
            sound, command = self.dialog.hear(
                text, task.phase not in self.config['idle_phases'])
        if sound:
            self.jobs.put(sound)
        if choice:
            self.answer(task, choice)
        elif command:
            self.submit(command)
        else:
            self.rest()
        return (f'대답 {choice}' if choice else f'명령 "{command}"' if command
                else f'안내 {sound}' if sound else '무시')

    def detail(self, text):
        """인식 과정을 남길 때 호출한다. log_heard를 켰을 때만 로그에 적는다."""
        if self.config['log_heard']:
            self.get_logger().info(f'자세히 | {text}')

    def listen(self, stream):
        """말할 것이 없을 때 run에서 반복 호출한다. 마이크를 한 조각 읽고 말이 끝났으면 받아쓴다."""
        rate = self.config['sample_rate']
        block = stream.read(stream.blocksize)[0][:, 0]
        speech, self.audio = split_speech(np.concatenate([self.audio, block]), self.config)
        if speech is not None:
            hint = None if self.is_asked(self.task) else self.dialog.hint(
                self.config['call_hint'], self.config['listen_hint'])
            self.set_state('TRANSCRIBING')
            waiting = ('질문의 답' if self.is_asked(self.task) else '호출어' if self.dialog.deadline is None
                       else '확인 답' if self.dialog.pending else '명령')
            raw = []
            text = transcribe(self.model, speech, hint, self.config, lambda *heard: raw.append(heard))
            result = self.hear(text)
            self.detail(f'{waiting} 대기 | {len(speech) / rate:.1f}초 {loudness(speech):.0f}dB '
                        f'확신 {raw[-1][1]:.2f} | 받아쓴 글 "{raw[-1][0]}" | 쓴 글 "{text}" → {result}')
        elif sound := self.dialog.check_timeout(time.monotonic(), len(self.audio) > rate // 2):
            self.detail(f'말이 없어 대기로 돌아감 → 안내 {sound}')
            self.jobs.put(sound)
            self.rest()

    def speak(self, job):
        """jobs에서 꺼낸 안내 음성, 확인 질문, ai/speak 문장을 재생한다. 마이크를 멈춘 상태에서 호출한다."""
        if isinstance(job, str):
            with self.status.doing('SPEAKING'):
                if (sound := self.sounds / f'{job}.wav').exists():
                    play(*read_sound(sound))
                else:  # 다시 빌드하지 않아 새 음성 파일이 없으면 그 자리에서 만든다
                    play(self.voice.say(self.phrases.get(job, job)), self.voice.rate)
            return
        goal = job.goal
        self.status.show(state='SPEAKING', task_id=goal.request.task_id, step_id=goal.request.step_id)
        try:
            goal.publish_feedback(Speak.Feedback(stage='SYNTHESIZING'))
            audio = self.ahead.get(goal.request.text)
            goal.publish_feedback(Speak.Feedback(stage='PLAYING'))
            finished = play(audio, self.voice.rate, lambda: goal.is_cancel_requested)
            job.code = 'OK' if finished else 'CANCELED'
            self.status.show()
        except Exception as error:  # 한 문장을 못 읽어도 음성 입력은 계속한다
            job.code, job.detail = 'AUDIO_ERROR', str(error)
            self.status.show(state='ERROR', code=job.code, detail=job.detail)  # 다음 말하기가 될 때까지 알린다
            self.get_logger().error(f'음성 재생 실패: {error}')
        finally:
            job.done.set()

    def run(self):
        """종료 신호까지 듣기와 말하기를 반복한다. 말하는 동안에는 마이크를 멈춘다."""
        import sounddevice as sd
        rate = self.config['sample_rate']
        with sd.InputStream(samplerate=rate, channels=1, dtype='float32',
                            blocksize=int(rate * self.config['block_seconds']),
                            device=self.config['microphone'] or None) as stream:
            self.status.ready()
            self.get_logger().info(f'"{self.config["wake_word"]}"을 기다립니다.')
            while rclpy.ok():
                if self.jobs.empty():
                    self.listen(stream)
                    continue
                stream.stop()
                self.speak(self.jobs.get())
                self.audio = self.audio[:0]
                self.dialog.start_timer(time.monotonic())
                stream.start()


def spin(executor):
    """별도 스레드에서 종료 신호까지 ROS 콜백을 처리한다."""
    try:
        executor.spin()
    except ExternalShutdownException:
        pass


def main():
    """voice_node 실행 진입점. 콜백은 별도 스레드에서, 소리는 이 스레드에서 처리한다."""
    rclpy.init()
    try:
        node = VoiceNode()
        executor = MultiThreadedExecutor()
        executor.add_node(node)
        threading.Thread(target=spin, args=(executor,), daemon=True).start()
        node.run()
    except KeyboardInterrupt:
        pass
    finally:
        rclpy.try_shutdown()
