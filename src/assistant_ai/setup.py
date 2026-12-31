"""assistant_ai 패키지의 설치 파일 목록과 실행 진입점을 정의한다."""
from glob import glob

from setuptools import setup

name = 'assistant_ai'
setup(name=name, version='0.1.0', packages=[name],
      data_files=[
          ('share/ament_index/resource_index/packages', ['resource/' + name]),
          ('share/' + name, ['package.xml', 'README.md']),
          ('share/' + name + '/config', ['config/ai.yaml']),
          ('share/' + name + '/sounds', ['sounds/sounds.yaml', *sorted(glob('sounds/*.wav'))]),
          ('share/' + name + '/models', ['models/study_items.pt']),
          ('share/' + name + '/vision', ['vision/live.yaml', 'vision/cloud.yaml', 'vision/problems.yaml']),
          ('share/' + name + '/launch', ['launch/ai.launch.py'])],
      entry_points={'console_scripts': ['ai_node = assistant_ai.ai_node:main',
                                        'voice_node = assistant_ai.voice_node:main',
                                        'vision_node = assistant_ai.vision_node:main',
                                        'grade_node = assistant_ai.grade_node:main']})
