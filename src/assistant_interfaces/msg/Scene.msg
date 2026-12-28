# 한 번의 관측 결과. Observe 결과와 /assistant/ai/scene에서 사용한다.
std_msgs/Header header
string task_id
string step_id
string observation_id
string zone_id
string occupancy
string book_state
string board_state
string page
assistant_interfaces/ObjectCandidate[] objects
assistant_interfaces/ProblemCandidate[] problems
string verification
string code
string detail
