"""팀의 작업 관리자(assistant_manager)와 ROS 2로 통신한다.

입력은 요청·답변·취소, 출력은 task/state를 바꾼 dict다. 작업 관리자가 예전에 채점한 문제를 물으면 DB에서 찾아 준다. MockTaskManager와 같은 방법으로 쓴다.
로봇에 직접 명령하지 않는다. 통신 범위는 ros_node.py가 정한다. 작업을 스스로 다시 보내지 않는다.
"""
import asyncio
import logging
import threading
import time
from datetime import datetime, timezone

from .records import FINAL_PHASES
from .recovery import HOMING, OPENING, conditions
from .ros_node import latest_only, open_node
from .sensors import Sensors
from .textbook import find_saved_text

HISTORY = 20    # 잠깐 바빠도 짧게 지나간 상태를 놓치지 않게 받아 두는 수
# 상태를 받지 못할 때 관리자 화면에 보일 값. 정상처럼 보이지 않게 모두 모름으로 둔다.
NO_ROBOT = {'state': 'UNKNOWN', 'safety_state': 'UNKNOWN', 'gripper_state': 'UNKNOWN',
            'held_object_id': '', 'driver_connected': False, 'gripper_connected': False,
            'can_execute': False, 'motion_inhibited': False}
NO_AI = {'state': 'UNKNOWN', 'camera_ready': None, 'parts': {}}


def to_dict(message):
    """ROS 메시지를 dict로 바꾸고 stamp는 시간대가 있는 시각으로 바꾼다."""
    from rosidl_runtime_py import message_to_ordereddict
    values = dict(message_to_ordereddict(message))
    stamp = values.pop('stamp')
    values['stamp'] = datetime.fromtimestamp(stamp['sec'] + stamp['nanosec'] / 1e9, timezone.utc)
    return values


def is_same(first, second):
    """발행 시각만 다른 같은 상태인지 반환한다. 작업 관리자는 같은 상태를 1초마다 다시 보낸다."""
    return first is not None and {**first, 'stamp': None} == {**second, 'stamp': None}


def is_open(state):
    """끝나지 않은 작업의 상태인지 반환한다."""
    return bool(state and state['task_id']) and state['phase'] not in FINAL_PHASES


class RosTaskManager:
    """작업 관리자의 서비스를 부르고 상태 토픽을 받는다. start를 부른 뒤 사용한다."""

    can_choose_scenario = False    # 모의 상황은 mock_manager.py에서만 고를 수 있다.

    def __init__(self, config):
        """read_config가 읽은 설정으로 노드를 연다. 팀 인터페이스를 빌드하지 않았으면 안내하고 끝낸다."""
        settings = config['manager']
        self.mode = settings['record_mode']
        self.lost, self.wait = settings['lost_seconds'], settings['reply_seconds']
        self.node = open_node('assistant_hmi_manager', config)
        try:
            from assistant_interfaces.msg import AiState, InputState, RobotState, TaskState
            from assistant_interfaces.srv import AnswerPrompt, CancelTask, SubmitTask
        except ImportError as error:
            raise SystemExit('팀 인터페이스를 찾을 수 없습니다. 저장소 루트에서 colcon build '
                             '--symlink-install --packages-up-to assistant_manager를 실행하세요.') from error
        self.services = {name: self.node.create_client(kind, settings[name + '_service'])
                         for name, kind in (('submit', SubmitTask), ('answer', AnswerPrompt),
                                            ('cancel', CancelTask))}
        try:
            from assistant_interfaces.srv import RecoverTask
            self.services['recover'] = self.node.create_client(RecoverTask, settings['recover_service'])
        except ImportError:
            pass    # 팀 인터페이스가 옛 빌드다. 화면에는 복구 서비스 미연결로 표시한다.
        try:
            from assistant_interfaces.srv import FindProblem
            self.node.create_service(FindProblem, settings['find_service'], self._on_find)
        except ImportError:
            logging.warning('팀 인터페이스가 옛 빌드라 예전에 채점한 문제를 찾아 줄 수 없습니다. 다시 빌드하세요.')
        for kind, topic, receive in (
                (TaskState, 'state_topic', self._on_task),
                (RobotState, 'robot_topic', lambda state: self._on_equipment('robot', state)),
                (InputState, 'input_topic', self._on_voice)):
            self.node.create_subscription(
                kind, settings[topic], lambda message, receive=receive: self._pass(receive, message),
                latest_only(HISTORY))
        self.ai_parts = [f'ai/{part}' for part in settings['ai_parts']]
        for part in settings['ai_parts']:
            self.node.create_subscription(
                AiState, f"{settings['ai_topic']}/{part}", lambda message, name=f'ai/{part}': self._pass(
                    lambda state: self._on_equipment(name, state), message), latest_only(HISTORY))
        from action_msgs.msg import GoalStatusArray
        self.node.create_subscription(GoalStatusArray, settings['speak_topic'],
                                      lambda message: self._pass(self._on_speak, message, convert=False), latest_only())
        self.speaking = False       # 음성 노드가 말하는 중인지. 이때는 마이크가 꺼져 있다.
        self.state = None           # 마지막으로 받은 작업 상태
        self.heard = {}             # 'task', 'robot', 'ai/기능', 'voice'를 마지막으로 받은 시각
        self.latest = {}            # 'robot', 'ai/기능', 'voice'의 마지막 상태
        self.robot_at = None        # 로봇 상태를 마지막으로 받은 시각
        self.recovering = False     # 접수된 복구의 결과를 기다리는 중인지
        self.sensors = Sensors(self.node, settings)    # 카메라와 로봇이 보내는 값
        self.requests = {}          # 접수된 요청. {요청 번호: (내용, 응답)}
        self.service = self.loop = self.thread = self.watcher = self.executor = None
        self.resuming = None        # 실행 중에 사라지지 않게 잡아 둔 이어받기 작업

    async def start(self, service):
        """백엔드가 켜질 때 부른다. 받은 상태를 전달할 LearningService를 연결한다."""
        from rclpy.executors import SingleThreadedExecutor
        self.service, self.loop = service, asyncio.get_running_loop()
        self.executor = SingleThreadedExecutor(context=self.node.context)
        self.executor.add_node(self.node)
        self.thread = threading.Thread(target=self._spin, daemon=True)
        self.thread.start()
        self.watcher = asyncio.create_task(self._watch())

    def _spin(self):
        """닫을 때까지 ROS 통신을 처리한다. 웹 서버가 멈추지 않게 별도 흐름에서 실행한다."""
        from rclpy.executors import ExternalShutdownException, ShutdownException
        try:
            self.executor.spin()
        except (ExternalShutdownException, ShutdownException):
            pass

    async def close(self):
        """통신만 끝낸다. 작업 관리자가 하고 있는 작업은 취소하지 않는다."""
        if self.watcher:
            self.watcher.cancel()
            await asyncio.gather(self.watcher, return_exceptions=True)
            await asyncio.to_thread(self.executor.shutdown)
            await asyncio.to_thread(self.thread.join, 5)
        self.node.destroy_node()
        self.node.context.try_shutdown()

    # 현재 상태 --------------------------------------------------------------

    def _fresh(self, name):
        """이 상태를 최근에 받았는지 반환한다."""
        return name in self.heard and time.monotonic() - self.heard[name] < self.lost

    @property
    def connected(self):
        """작업 관리자가 켜져 있는지 반환한다."""
        return self._fresh('task')

    @property
    def active(self):
        """끝나지 않은 작업이 있는지 반환한다. 보류(BLOCKED)도 진행 중으로 본다."""
        return is_open(self.state)

    @property
    def can_cancel(self):
        """지금 취소를 요청할 수 있는지 반환한다. 보류는 현장 확인이 필요해 취소로 풀리지 않는다."""
        return self.connected and self.active and self.state['phase'] not in ('CANCELING', 'BLOCKED')

    @property
    def recovery_ready(self):
        """작업 관리자의 복구 서비스가 켜져 있는지 반환한다."""
        return 'recover' in self.services and self.services['recover'].service_is_ready()

    @property
    def equipment(self):
        """로봇과 AI의 상태를 반환한다. 최근에 받지 못했으면 모름으로 표시한다."""
        return {'robot': self.latest['robot'] if self._fresh('robot') else NO_ROBOT,
                'ai': self._ai()}

    def _ai(self):
        """AI 기능마다의 상태와, 카메라가 준비됐는지를 반환한다. 최근에 오지 않은 기능은 OFFLINE이다."""
        parts = {name.removeprefix('ai/'): {key: self.latest[name][key] for key in ('state', 'code', 'detail')}
                 if self._fresh(name) else {'state': 'OFFLINE', 'code': '', 'detail': ''} for name in self.ai_parts}
        if all(part['state'] == 'OFFLINE' for part in parts.values()):
            return NO_AI
        return {'state': '', 'parts': parts,
                'camera_ready': self.latest['ai/camera']['camera_ready'] if self._fresh('ai/camera') else None}

    @property
    def voice(self):
        """음성 입력의 {state, code}를 반환한다. 최근에 받지 못했으면 None이다. 말하는 중이면 SPEAKING이다."""
        if not self._fresh('voice'):
            return None
        now = self.latest['voice']
        return {'state': 'SPEAKING', 'code': 'OK'} if self.speaking and now['state'] in ('IDLE', 'LISTENING') else now

    # 요청 ------------------------------------------------------------------

    async def submit(self, request_id, source, text, student_id):
        """요청을 보내고 접수 결과를 반환한다. 작업 관리자는 학생을 모르므로 번호를 보내지 않는다."""
        content = (source, text, student_id)
        if request_id in self.requests:
            old, reply = self.requests[request_id]
            return {**reply, 'repeated': True} if old == content else {
                'accepted': False, 'code': 'ID_CONFLICT'}
        reply = await self._call('submit', request_id=request_id, source=source, text=text)
        if reply['accepted']:
            self.requests[request_id] = content, reply
        return {**reply, 'repeated': False}

    async def answer(self, task_id, prompt_id, choice_id):
        """현재 질문의 답을 보내고 반영됐는지 반환한다."""
        return await self._call('answer', task_id=task_id, prompt_id=prompt_id, choice_id=choice_id)

    async def cancel(self, task_id):
        """취소를 요청한다. 실제로 멈췄는지는 CANCELED 상태로 확인한다."""
        reply = await self._call('cancel', task_id=task_id)
        # 취소에서 BUSY는 다른 작업이 있다는 뜻이 아니라 현장 확인이 필요하다는 뜻이다.
        return {**reply, 'code': 'NEEDS_CHECK'} if reply['code'] == 'BUSY' else reply

    async def recover(self, task_id):
        """보류한 작업의 복구를 한 번 요청한다. 끝났는지는 이후 상태로 확인한다."""
        if not is_open(self.state) or task_id != self.state['task_id'] \
                or self.state['phase'] != 'BLOCKED':
            return {'accepted': False, 'code': 'NOT_BLOCKED'}
        if self.recovering:
            return {'accepted': False, 'code': 'RECOVERING'}
        if failed := [row for row in conditions(self) if not row['ok']]:
            return {'accepted': False, 'code': 'NOT_READY',
                    'detail': f"{failed[0]['name']}: {failed[0]['value']}"}
        self.recovering = True
        self.service.notify_operators()
        reply = await self._call('recover', task_id=task_id)
        if not reply['accepted']:
            self.recovering = False
            self.service.notify_operators()
        return reply

    async def _call(self, name, **fields):
        """서비스를 한 번 부르고 응답을 dict로 반환한다. 답이 늦어도 다시 보내지 않는다."""
        client = self.services[name]
        if not self.connected or not client.service_is_ready():
            return {'accepted': False, 'code': 'MANAGER_OFFLINE'}
        reply = self.loop.create_future()

        def finish(done):
            """응답이 오면 웹 서버 쪽에서 기다리는 요청을 깨운다."""
            if not reply.done():
                reply.set_result(done.result())
        waiting = client.call_async(client.srv_type.Request(**fields))
        waiting.add_done_callback(lambda done: self._pass(finish, done, convert=False))
        try:
            response = await asyncio.wait_for(reply, self.wait)
        except TimeoutError:
            client.remove_pending_request(waiting)
            return {'accepted': False, 'code': 'MANAGER_TIMEOUT'}
        return {key: getattr(response, key) for key in response.get_fields_and_field_types()}

    # 예전 문제 찾기 ----------------------------------------------------------

    async def _on_find(self, request, response):
        """작업 관리자의 물음에 답한다. 답을 기다리는 동안에도 다른 상태를 계속 받는다."""
        from rclpy.task import Future
        found = Future(executor=self.executor)
        try:
            asyncio.run_coroutine_threadsafe(self._find(request.page.strip(), request.problem_number.strip()),
                                             self.loop).add_done_callback(lambda done: found.set_result(
                                                 ('', 'BACKEND_ERROR') if done.cancelled() else done.result()))
        except RuntimeError:
            found.set_result(('', 'BACKEND_ERROR'))    # 백엔드가 꺼지는 중이다.
        response.problem_text, response.code = await found
        response.found = bool(response.problem_text)
        return response

    async def _find(self, page, number):
        """지금 로그인한 학생의 문제를 (글, 결과 코드)로 반환한다. DB가 꺼졌거나 늦어도 예외를 내지 않는다."""
        student = self.service.desk_student
        if not (page and number):
            return '', 'INVALID_REQUEST'
        if not student:
            return '', 'NO_STUDENT'
        try:
            return await asyncio.wait_for(asyncio.to_thread(
                find_saved_text, self.service.store, student, self.mode, page, number), self.wait)
        except Exception:
            logging.exception('예전에 채점한 문제를 찾지 못했습니다: %s쪽 %s번', page, number)
            return '', 'DB_ERROR'

    # 수신 ------------------------------------------------------------------

    def _pass(self, receive, value, convert=True):
        """ROS 흐름에서 받은 값을 웹 서버의 흐름으로 넘긴다. 이 밖에서는 상태를 바꾸지 않는다."""
        try:
            self.loop.call_soon_threadsafe(receive, to_dict(value) if convert else value)
        except RuntimeError:
            pass    # 백엔드가 꺼지는 중이다.

    def _on_equipment(self, name, state):
        """로봇이나 AI의 상태를 기억하고 바뀌었을 때만 관리자 화면을 갱신한다."""
        changed = not self._fresh(name) or not is_same(self.latest.get(name), state)
        self.heard[name], self.latest[name] = time.monotonic(), state
        if name == 'robot':
            self.robot_at = datetime.now(timezone.utc)
        if changed:
            self.service.notify_operators()

    def _on_voice(self, state):
        """음성 입력의 상태를 기억하고 바뀌었을 때만 화면을 갱신한다. 같은 상태는 1초마다 다시 온다."""
        before = self.voice
        if before is None and 'voice' in self.heard:
            self.speaking = False    # 음성 노드가 꺼졌다 켜졌으면 말하던 것도 끝난 것이다.
        self.heard['voice'], self.latest['voice'] = time.monotonic(), {key: state[key] for key in ('state', 'code')}
        if self.voice != before:
            self.service.notify()

    def _on_speak(self, message):
        """말하기 요청들의 진행 상태를 받는다. 접수됐거나 실행 중인 것이 있으면 말하는 중이다."""
        speaking = any(goal.status in (1, 2, 3) for goal in message.status_list)    # 접수, 실행, 취소하는 중
        if speaking != self.speaking:
            self.speaking = speaking
            self.service.notify()

    def _on_task(self, state):
        """작업 상태를 학습 서비스에 전달한다. 같은 상태가 반복되면 연결 확인에만 쓴다."""
        back = not self.connected
        self.heard['task'] = time.monotonic()
        if is_same(self.state, state):
            if back:
                self.service.notify()
            return
        before, self.state = self.state, state
        # 작업이 끝났거나 복구가 중단됐으면 풀린다. 다른 곳에서 요청한 복구도 진행 중으로 본다.
        self.recovering = state['phase'] == 'BLOCKED' and state['stage'] in (OPENING, HOMING)
        if is_open(before) and state['task_id'] != before['task_id']:
            # 작업 관리자는 작업을 저장하지 않으므로 다시 켜지면 하던 작업의 결과를 알 수 없다.
            self.service.on_state({
                **before, 'phase': 'FAILED', 'code': 'MANAGER_LOST', 'prompt_id': '', 'question': '',
                'choices': [], 'detail': '작업 관리자가 다시 시작돼 결과를 알 수 없음',
                'stamp': max(before['stamp'], state['stamp'])})
        if not state['task_id']:
            self.service.notify()
        elif before is None:
            # 백엔드보다 먼저 시작된 작업이다. 새 요청으로 잘못 기록하지 않게 주인부터 찾는다.
            self.resuming = asyncio.create_task(self.service.resume(state))
        else:
            self.service.on_state(state)

    async def _watch(self):
        """상태가 끊기거나 다시 오면 화면을 갱신한다."""
        shown = None
        while True:
            now = [self._fresh(name) for name in ('task', 'robot', 'voice', *self.ai_parts)]
            if now != shown:
                shown = now
                self.service.notify()
            self.sensors.rest()
            await asyncio.sleep(self.lost / 6)
