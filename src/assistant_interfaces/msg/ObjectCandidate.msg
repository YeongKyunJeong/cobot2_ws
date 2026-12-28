# 인식한 물체 후보 하나. 파지 자세는 Scene의 좌표계와 촬영 시각을 따른다.
string object_id
string class_id
string zone_id
string label
float32 confidence
bool grasp_valid
geometry_msgs/Pose grasp_pose
