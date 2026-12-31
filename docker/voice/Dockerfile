# 음성 전용 ROS 2 Jazzy 이미지. 장치 연결과 모델 다운로드는 실행 시 별도로 한다.
FROM ros:jazzy-ros-base-noble
SHELL ["/bin/bash", "-eo", "pipefail", "-c"]
WORKDIR /ws

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential cmake python3-colcon-common-extensions python3-pip python3-yaml \
    libportaudio2 libasound2-plugins libsndfile1 libgomp1 ros-jazzy-rmw-cyclonedds-cpp \
    ros-jazzy-rosidl-default-generators ros-jazzy-sensor-msgs ros-jazzy-geometry-msgs \
    && rm -rf /var/lib/apt/lists/*
COPY src/assistant_ai/requirements-voice.txt /tmp/requirements-voice.txt
RUN python3 -m pip install --no-cache-dir --target /opt/voice -r /tmp/requirements-voice.txt

COPY src/assistant_interfaces src/assistant_interfaces
RUN source /opt/ros/jazzy/setup.bash && colcon build --packages-select assistant_interfaces

# AI 전체 패키지는 비전 가중치도 설치한다. 음성에 필요한 리소스만 ament에 등록한다.
COPY src/assistant_ai src/assistant_ai
RUN mkdir -p /ws/voice/share/ament_index/resource_index/packages && \
    cp src/assistant_ai/resource/assistant_ai /ws/voice/share/ament_index/resource_index/packages/ && \
    ln -s /ws/src/assistant_ai /ws/voice/share/assistant_ai
COPY docker/voice/entrypoint.sh /ws/entrypoint.sh
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
RUN bash /ws/entrypoint.sh check
ENTRYPOINT ["bash", "/ws/entrypoint.sh"]
CMD ["check"]
