#!/usr/bin/env python3
"""YAML의 판서 줄을 ROS 2 문자열 한 건으로 발행한다. 장비 제어 API는 호출하지 않는다."""

import argparse
import json
import os
from pathlib import Path

import yaml


def main():
    """실행 시 토픽과 수식 목록을 확인하고, 미리보기 또는 단발 발행을 수행한다."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--topic", help="이번 실행에서 사용할 판서 수신 토픽")
    parser.add_argument("--dry-run", action="store_true", help="발행 없이 토픽과 수식만 출력")
    args = parser.parse_args()

    path = Path(__file__).resolve().with_name("board_lines.yaml")
    try:
        config = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        parser.error(str(exc))
    if not isinstance(config, dict):
        parser.error(f"{path}에 topic과 board_lines를 지정하세요.")
    topic = args.topic if args.topic is not None else config.get("topic")
    lines = config.get("board_lines")
    if not isinstance(topic, str) or not topic.strip() or topic.startswith("-"):
        parser.error("판서 수신 토픽이 올바르지 않습니다.")
    if not isinstance(lines, list) or not lines or not all(
        isinstance(line, str) and line.strip() and line.splitlines() == [line]
        for line in lines
    ):
        parser.error("board_lines에 한 줄씩 비어 있지 않은 문자열을 지정하세요.")

    data = "\n".join(lines)
    print(f"{topic}  [std_msgs/msg/String]\n{data}", flush=True)
    if args.dry_run:
        return

    # ROS 2 CLI의 --once는 호환되는 구독자가 연결될 때까지 기다린다.
    try:
        os.execvp("ros2", [
            "ros2", "topic", "pub", "--once",
            "--qos-reliability", "reliable", "--qos-durability", "volatile",
            topic, "std_msgs/msg/String", json.dumps({"data": data}, ensure_ascii=False),
        ])
    except FileNotFoundError:
        parser.error("ROS 2 환경을 먼저 불러오세요. source /opt/ros/jazzy/setup.bash")


if __name__ == "__main__":
    main()
