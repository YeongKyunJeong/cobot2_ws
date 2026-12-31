"""assistant_manager 패키지의 설치 파일 목록과 실행 진입점을 정의한다."""
from setuptools import setup

name = 'assistant_manager'
setup(name=name, version='0.1.0', packages=[name], extras_require={'test': ['pytest']},
      data_files=[
          ('share/ament_index/resource_index/packages', ['resource/' + name]),
          ('share/' + name, ['package.xml', 'README.md']),
          ('share/' + name + '/config', ['config/manager.yaml', 'config/book_test.yaml']),
          ('share/' + name + '/launch', ['launch/manager.launch.py',
                                         'launch/robot_system.launch.py',
                                         'launch/student_web.launch.py',
                                         'launch/voice_robot.launch.py'])],
      entry_points={'console_scripts': [
          'task_manager = assistant_manager.manager_node:main',
          'book_test = assistant_manager.book_test_node:main']})
