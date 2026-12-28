# Source from each terminal to use this project instead of the old seat overlay.
cd "$HOME/cobot2_ws" || return 1
source /opt/ros/jazzy/setup.bash || return 1
source install/setup.bash || return 1
export ROS_DOMAIN_ID=50 ROS_HOME="$HOME/.ros_cobot_real"
export RMW_IMPLEMENTATION=rmw_cyclonedds_cpp
if [[ -d "$PWD/.venv-rg2" ]]; then
    export PYTHONPATH="$PWD/.venv-rg2:${PYTHONPATH:-}"
fi
