"""NVIDIA GPU가 없는 노트북에서 음성 노드를 켠다. 마이크로 듣고 스피커로 말하며, 로봇을 직접 움직이지 않는다.

팀의 assistant_ai/voice_node.py를 고치지 않고 그대로 쓰되 세 가지만 바꾼다.
1. 받아쓰기를 CPU로 한다. 큰 모델은 한 마디에 7.7초가 걸려 small(약 2.3초)을 쓴다(2026-12-30 실측).
2. 유료 LLM(GPT-4o)은 키가 있어도 절대 부르지 않는다. 정해진 명령만 알아듣는다.
3. 문장을 새로 읽을 때 합성 품질을 낮춰 빨리 말한다.
실행은 bash scripts/hmi.bash voice로 한다. 처음 한 번 설치하는 방법은 hseok.txt에 있다.
"""
import os

THREADS = 4  # 로봇 드라이버가 느려지지 않게 쓰는 CPU 수를 제한한다.
MODEL = 'small'


def load_model(_):
    """설정에 적힌 GPU용 모델 대신 작은 모델을 CPU로 연다. 인터넷은 쓰지 않는다."""
    from faster_whisper import WhisperModel
    return WhisperModel(MODEL, device='cpu', compute_type='int8', cpu_threads=THREADS, local_files_only=True)


def prepare():
    """음성 노드에서 바꿀 것을 바꾸고 그 모듈을 반환한다."""
    os.environ.pop('OPENAI_API_KEY', None)
    os.environ['HF_HUB_OFFLINE'] = '1'
    from assistant_ai import voice_node
    voice = voice_node.Voice
    voice_node.load_model = load_model
    voice_node.Voice = lambda config: voice({**config, 'quality_steps': 5})
    voice_node.VoiceNode.open_guesser = lambda self: None
    return voice_node


if __name__ == '__main__':
    prepare().main()
