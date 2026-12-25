#!/usr/bin/env bash
# Build only the ROS 2 planner and closed-loop controller. No Go2 simulator.
set -eu
ws="$(cd "$(dirname "$0")" && pwd)"
repo="$ws/../../.cache/scan-planner"
rev=d0b921c9b05a6d291d144d60882b2e0e88d2c0e0
s=${AS2_SCAN_ROOT:-$HOME/.local/share/as2-scan}
p=$(readlink -e "$HOME/.local/share/as2-ros/lyrical/current/ros")
pcl=${PCL_ROOT:-/usr}
export ROS_DISTRO=lyrical PATH=$p/bin:$PATH AMENT_PREFIX_PATH=$p CMAKE_PREFIX_PATH=$p
mkdir -p "$s"
git -C "$repo" archive "$rev" src/planner NOTICE LICENSE | tar -xC "$s"
cd "$s/src/planner"
cp plan_manage/config/{controllers,planner}.yaml "$s"
# At 0.5 m/s, renew the local spline after 1 s of travel with a 3 s
# lookahead. The optimizer declines segments shorter than 0.2 m. Let
# the existing controller finish them without spawning failed replans.
sed -i '
  s/planning_horizon: 7\.5/planning_horizon: 1.5/
  s/fsm\.thresh_replan: 1\.0/fsm.thresh_replan: 0.5/
  s/fsm\.thresh_no_replan: 0\.1/fsm.thresh_no_replan: 0.2/
' "$s/planner.yaml"
cmake -G Ninja -S scan_planner_msgs -B "$s/messages" -DCMAKE_INSTALL_PREFIX="$s/install" -DCMAKE_BUILD_WITH_INSTALL_RPATH=ON -DBUILD_TESTING=OFF -DPython3_EXECUTABLE="$p/bin/python" "$@"
cmake --build "$s/messages" --target install -j2
sed -Ei 's@(<(cv_bridge|message_filters|tf2_ros)/[^>]+)\.h>@\1.hpp>@g' plan_env/include/plan_env/grid_map.h
sed -i 's/rmw_qos_profile_sensor_data/rclcpp::SensorDataQoS()/g' plan_env/src/grid_map.cpp
# In REFERENCE_PATH mode the upstream refresh discards all intermediate
# waypoints. Keep the guide, and advance its cursor even on the last leg so
# a subsequent replan cannot turn back towards a stale progress sample.
# Use one extra footprint diameter of the guide when its near section is
# occupied. Keep SCAN's own target, spline and collision checks in force.
if [[ ${AS2_SCAN_TRANSPORT:-0} == 1 ]]; then
    # Exercise the on-board adapter in an isolated Lyrical build.
    (cd "$s" && python3 "$ws/scan_transport.py")
else
    sed -i 's/\r$//' plan_manage/src/scan_replan_fsm.cpp
    patch -p1 --batch --fuzz=0 < "$ws/../experiments/scan/scan-reference.patch"
fi
inc=(-I"$ws/../include" -I"$pcl/include/pcl-1.14" -I"$pcl/include/eigen3" -I"$pcl/include" -I"$p/include/opencv5" -I"$p/include" -I"$s/install/include/scan_planner_msgs")
for d in */include "$p"/include/*; do
    if [[ "$d" == */include || -d "$d/${d##*/}" ]]; then inc+=(-I"$d"); fi
done
lib="$pcl/lib/x86_64-linux-gnu"
cp -L "$lib/libpcl_common.so.1.14" "$s/install/lib/"
common=()
for f in plan_env/src/*.cpp traj_utils/src/*.cpp path_searching/src/*.cpp bspline_opt/src/*.cpp plan_manage/src/{planner_manager,scan_replan_fsm,scan_planner_node,closed_loop_controller}.cpp; do
    o=$s/$(basename "$f" .cpp).o
    echo "$f"
    "${CXX:-g++}" ${CXXFLAGS:-} -std=c++20 -O2 -DNDEBUG "${inc[@]}" -c "$f" -o "$o"
    case "$f" in
      *scan_planner_node.cpp|*closed_loop_controller.cpp)
        "${CXX:-g++}" ${CXXFLAGS:-} "${common[@]}" "$o" -L"$lib" -lpcl_common -L"$s/install/lib" -lscan_planner_msgs__rosidl_typesupport_cpp -L"$p/lib" \
          -lrclcpp -lrcl -lrmw -lrosidl_runtime_c -llibstatistics_collector -ltracetools -lrcutils -lrcpputils -ltf2_ros -ltf2 -lcv_bridge -lopencv_core -lmessage_filters \
          -l{statistics_msgs,geometry_msgs,nav_msgs,sensor_msgs,std_msgs,tf2_msgs,visualization_msgs}__rosidl_typesupport_cpp \
          -Wl,-rpath-link,"$s/install/lib:$p/lib" -Wl,--no-as-needed -lpng16 -ltiff -ljpeg -Wl,-rpath,"$s/install/lib:$lib" -o "${o%.o}" ;;
      *) common+=("$o");;
    esac
done
