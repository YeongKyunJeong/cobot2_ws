#!/usr/bin/env python3
"""음성 노드 시험용 가짜 작업 관리자. 실제 작업 관리자 대신 명령을 받고 말로 답한다.

풀이 명령에는 확인 질문을 하고, 나머지 명령에는 받은 문장을 읽어 준다.
로봇을 움직이거나 API를 호출하지 않는다. 실제 작업 관리자와 함께 실행하지 않는다.
"""
import uuid

import rclpy
from assistant_interfaces.action import Speak
from assistant_interfaces.msg import Choice, InputState, TaskState
from assistant_interfaces.srv import AnswerPrompt, SubmitTask
from rclpy.action import ActionClient
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile

LATCHED = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL)


class FakeTaskManager(Node):
    """명령을 접수해 상태를 발행하고 ai/speak로 답을 읽게 하는 노드."""

    def __init__(self):
        """서비스와 토픽을 열고 대기 상태를 발행한다."""
        super().__init__('task_manager', namespace='assistant')
        self.state = TaskState(phase='IDLE')
        self.input = ''
        self.pub = self.create_publisher(TaskState, 'task/state', LATCHED)
        self.speaker = ActionClient(self, Speak, 'ai/speak')
        self.create_service(SubmitTask, 'task/submit', self.on_submit)
        self.create_service(AnswerPrompt, 'task/answer', self.on_answer)
        self.create_subscription(InputState, 'input/state', self.on_input, LATCHED)
        self.pub.publish(self.state)

    def publish(self, **fields):
        """작업 상태의 필드를 바꿔 발행하고 화면에 표시한다."""
        self.state = TaskState(**fields)
        self.pub.publish(self.state)
        print(f'[작업] {self.state.phase} {self.state.question}', flush=True)

    def say(self, text, **after):
        """문장을 읽게 하고, 다 읽으면 after 상태로 바꾼다. after가 없으면 상태를 유지한다."""
        def on_result(future):
            """재생 결과를 표시하고 다음 상태를 발행한다."""
            result = future.result().result
            print(f'[재생] {result.code} {text}', flush=True)
            if after:
                self.publish(**after)
        self.speaker.wait_for_server()
        self.speaker.send_goal_async(Speak.Goal(task_id=self.state.task_id, text=text)
                                     ).add_done_callback(
            lambda future: future.result().get_result_async().add_done_callback(on_result))

    def on_submit(self, request, response):
        """task/submit 콜백. 풀이면 확인 질문을 하고, 아니면 받은 명령을 읽어 준다."""
        print(f'[명령] {request.source} {request.text}', flush=True)
        if self.state.phase not in ('IDLE', 'SUCCEEDED'):
            response.code = 'BUSY'
            return response
        task_id = str(uuid.uuid4())
        if '풀이' in request.text or '풀어' in request.text:
            question = '3번, 이 엑스 더하기 3은 11, 맞나요?'
            self.publish(task_id=task_id, phase='WAITING_USER', prompt_id=str(uuid.uuid4()),
                         question=question,
                         choices=[Choice(choice_id='confirm', label='맞아요'),
                                  Choice(choice_id='retry', label='아니에요')])
            self.say(question)
        else:
            self.publish(task_id=task_id, phase='EXECUTING')
            self.say(f'{request.text}. 요청을 받았습니다.', task_id=task_id, phase='SUCCEEDED')
        response.accepted, response.task_id, response.code = True, task_id, 'OK'
        return response

    def on_answer(self, request, response):
        """task/answer 콜백. 현재 질문의 답이면 읽어 주고 작업을 끝낸다."""
        print(f'[대답] {request.choice_id}', flush=True)
        if request.prompt_id != self.state.prompt_id:
            response.code = 'STALE_PROMPT'
            return response
        task_id = self.state.task_id
        self.publish(task_id=task_id, phase='SOLVING')
        self.say('풀이를 시작할게요.' if request.choice_id == 'confirm' else '다시 확인할게요.',
                 task_id=task_id, phase='SUCCEEDED')
        response.accepted, response.code = True, 'OK'
        return response

    def on_input(self, message):
        """input/state 콜백. 음성 입력 상태가 바뀌면 화면에 표시한다."""
        text = f'{message.state} {message.code}'
        if text != self.input:
            self.input = text
            print(f'[입력] {text}', flush=True)


def main():
    """명령행 진입점. Ctrl+C까지 요청을 처리한다."""
    rclpy.init()
    try:
        rclpy.spin(FakeTaskManager())
    except KeyboardInterrupt:
        pass
    finally:
        rclpy.try_shutdown()


if __name__ == '__main__':
    main()
