from setuptools import setup

name = 'assistant_robot'
setup(name=name, version='0.1.0', packages=[name],
      data_files=[
          ('share/assistant_robot/launch', ['launch/pen_bringup.launch.py',
                                             'launch/robot_server.launch.py']),
          ('share/ament_index/resource_index/packages', ['resource/' + name]),
          ('share/' + name, ['package.xml', 'README.md']),
          ('share/' + name + '/config', ['config/teaching_points.yaml', 'config/pick_plan.yaml',
                                         'config/robot_server.yaml'])],
      entry_points={'console_scripts': [
          'pen_real = assistant_robot.pen_real:main',
          'pen_server = assistant_robot.pen_server:main',
          'robot_server = assistant_robot.robot_server:main',
          'writing_test = assistant_robot.writing_test:main',
          'board_preview = assistant_robot.writing_planner:main']})
