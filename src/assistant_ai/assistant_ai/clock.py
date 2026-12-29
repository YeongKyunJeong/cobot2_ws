"""시간을 묻는 말에 할 대답을 만든다. ROS, 인터넷, 외부 API를 사용하지 않는다."""
from datetime import datetime, timedelta, timezone

from .intent import match_sentence
from .reading import read_integer

HOURS = ('열두', '한', '두', '세', '네', '다섯', '여섯', '일곱', '여덟', '아홉', '열', '열한')
MONTHS = {6: '유', 10: '시'}  # 육월, 십월이 아니라 유월, 시월로 읽는다


def read_time(moment):
    """datetime을 연월일시분을 읽는 문장으로 바꾼다. 음성 합성이 숫자를 잘못 읽지 않게 한글로만 쓴다."""
    date = (f'{read_integer(moment.year)}년 {MONTHS.get(moment.month) or read_integer(moment.month)}월 '
            f'{read_integer(moment.day)}일')
    time = f'{"오전" if moment.hour < 12 else "오후"} {HOURS[moment.hour % 12]} 시'
    minute = f' {read_integer(moment.minute)} 분이에요.' if moment.minute else '예요.'
    return f'지금은 {date} {time}{minute}'


def answer_time(text, sentences, utc_offset_hours):
    """시간을 묻는 문장이면 지금 시각을 읽는 문장을, 아니면 None을 반환한다.

    utc_offset_hours는 세계 표준시와의 차이다. 도커의 시간대 설정과 상관없이 한국 시각을 말하게 한다.
    """
    if not match_sentence(text, sentences)[0]:
        return None
    return read_time(datetime.now(timezone(timedelta(hours=utc_offset_hours))))
