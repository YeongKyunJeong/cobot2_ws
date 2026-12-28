cmake_minimum_required(VERSION 3.16)
project(assistant_interfaces)
find_package(ament_cmake REQUIRED)
find_package(rosidl_default_generators REQUIRED)
find_package(builtin_interfaces REQUIRED)
find_package(sensor_msgs REQUIRED)
rosidl_generate_interfaces(${PROJECT_NAME}
  "srv/PenCommand.srv"
  "msg/RobotState.msg"
  "msg/Choice.msg"
  "msg/ProblemCandidate.msg"
  "action/InterpretRequest.action"
  "action/SolveProblem.action"
  DEPENDENCIES builtin_interfaces sensor_msgs)
ament_export_dependencies(rosidl_default_runtime)
ament_package()
