# 모든 실행 파일이 함께 쓰는 환경. 드라이버, 카메라, 촬영의 통신 설정을 같게 맞춘다.
# 이 PC 안에서만 통신한다. Cyclone DDS가 설치돼 있으면 그것을, 없으면 Fast DDS를 쓴다.
source /opt/ros/jazzy/setup.bash
DOOSAN="${DOOSAN:-$HOME/ws_cobot_pjt/ws_cobot_pjt/ws_dsr/install/setup.bash}"   # 두산과 RG2 드라이버
[ -f "$DOOSAN" ] && source "$DOOSAN"
unset ROS_DISCOVERY_SERVER ROS_SUPER_CLIENT ROS_STATIC_PEERS CYCLONEDDS_URI FASTRTPS_DEFAULT_PROFILES_FILE
export ROS_DOMAIN_ID=52 ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST
if [ -f /opt/ros/jazzy/lib/librmw_cyclonedds_cpp.so ]; then
    export RMW_IMPLEMENTATION=rmw_cyclonedds_cpp
else
    export RMW_IMPLEMENTATION=rmw_fastrtps_cpp
fi
echo "도메인 $ROS_DOMAIN_ID, $RMW_IMPLEMENTATION, 이 PC 안에서만 통신"
