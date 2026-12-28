"""ROS 통신 시험이 함께 쓰는 격리된 도메인을 준비한다."""
import os

import pytest
import rclpy
from support import DOMAIN


@pytest.fixture(scope='session')
def context():
    """격리된 도메인의 ROS 문맥을 준비하고 끝나면 닫는다."""
    os.environ['ROS_DOMAIN_ID'] = str(DOMAIN)
    os.environ['ROS_AUTOMATIC_DISCOVERY_RANGE'] = 'LOCALHOST'
    context = rclpy.Context()
    context.init(domain_id=DOMAIN)
    yield context
    context.try_shutdown()
