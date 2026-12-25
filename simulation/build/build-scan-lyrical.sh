#!/usr/bin/env bash
# Jetson / Ubuntu 20.04. Source lyrical-env.sh before running this script.
# Pass a SCAN archive, matching scan_transport.py, new directory and cv_bridge package.
set -eo pipefail
p=${AS2_NAV_PREFIX:?source lyrical-env.sh first}
here=$(dirname "$(realpath "$0")")
archive=$(realpath "${1:?SCAN tar archive}")
adapter=$(realpath "${2:?matching scan_transport.py}")
bridge=$(realpath "${4:?Lyrical linux-aarch64 cv_bridge .conda package}")
mkdir "${3:?new workspace}"
cd "$3"
s=$PWD
export CMAKE_PREFIX_PATH="$p" ROS_DISTRO=lyrical
# Keep the C++ dependency release-local and leave the shared ROS prefix intact.
echo "87d3ebce689b3eae371e29ebc169d2cd740d6600c71795f4f392861a1c2d8156  $bridge" | sha256sum -c -
"$p/bin/python" - "$bridge" <<'PY'
import sys, tarfile, zipfile
with zipfile.ZipFile(sys.argv[1]) as package:
    payload = next(n for n in package.namelist() if n.startswith('pkg-'))
    with package.open(payload) as f, tarfile.open(fileobj=f, mode='r|zst') as archive:
        for entry in archive:
            if entry.name.startswith('include/cv_bridge/') or entry.name == 'lib/libcv_bridge.so':
                archive.extract(entry, 'cv', filter='data')
PY
tar -xmf "$archive"
mkdir -p include/pcl_conversions
cp "$here/../include/pcl_conversions/pcl_conversions.h" include/pcl_conversions/
# The onboard prefix ships the interface generators individually.
sed -i '/^find_package(rosidl_default_generators REQUIRED)/c find_package(rosidl_cmake REQUIRED)\nfind_package(rosidl_generator_c REQUIRED)\nfind_package(rosidl_generator_cpp REQUIRED)\nfind_package(rosidl_typesupport_introspection_cpp REQUIRED)\nfind_package(rosidl_typesupport_cpp REQUIRED)' src/planner/scan_planner_msgs/CMakeLists.txt
"$p/bin/python" "$adapter"
cmake -S src/planner/scan_planner_msgs -B messages -DCMAKE_INSTALL_PREFIX="$s/install" \
    -DBUILD_TESTING=OFF -DPython3_EXECUTABLE="$p/bin/python" -DCMAKE_POLICY_VERSION_MINIMUM=3.8
cmake --build messages --target install -j2
cd src/planner
sed -Ei 's@(<(cv_bridge|message_filters|tf2_ros)/[^>]+)\.h>@\1.hpp>@g' plan_env/include/plan_env/grid_map.h
sed -i '
s/rmw_qos_profile_sensor_data);/rclcpp::SensorDataQoS());/
s/qos.get_rmw_qos_profile()/qos/g
' plan_env/src/grid_map.cpp
inc=(-I"$s/cv/include/cv_bridge" -I"$s/include" -I/usr/include/pcl-1.10 -I"$p/include/eigen3" -I"$p/include/opencv5" -I"$p/include" -I"$s/install/include/scan_planner_msgs")
for d in */include "$p"/include/*; do
    if [[ "$d" == */include || -d "$d/${d##*/}" ]]; then inc+=(-I"$d"); fi
done
compile() {
    local f=$1 o=$s/$(basename "$1" .cpp).o
    echo "$f"
    g++ -std=c++2a -O1 -DNDEBUG "${inc[@]}" -c "$f" -o "$o"
}
files=(plan_env/src/*.cpp traj_utils/src/*.cpp path_searching/src/*.cpp bspline_opt/src/*.cpp plan_manage/src/{planner_manager,scan_replan_fsm,scan_planner_node,closed_loop_controller}.cpp)
for ((i=0;i<${#files[@]};i+=2)); do
    compile "${files[i]}" & job=$!
    if ((i+1<${#files[@]})); then compile "${files[i+1]}"; fi
    wait "$job"
done
common=()
for f in "${files[@]}"; do
    o=$s/$(basename "$f" .cpp).o
    case "$f" in
      *scan_planner_node.cpp|*closed_loop_controller.cpp)
        g++ -pthread "${common[@]}" "$o" -L"$s/install/lib" -lscan_planner_msgs__rosidl_typesupport_cpp -L"$p/lib" -lpcl_common \
          -lrclcpp -lrcl -lrmw -lrosidl_runtime_c -llibstatistics_collector -ltracetools -lrcutils -lrcpputils -ltf2_ros -ltf2 -L"$s/cv/lib" -lcv_bridge -lopencv_core -lmessage_filters \
          -l{statistics_msgs,geometry_msgs,nav_msgs,sensor_msgs,std_msgs,tf2_msgs,visualization_msgs}__rosidl_typesupport_cpp \
          -Wl,-rpath-link,"$s/install/lib:$p/lib" -Wl,-rpath,'$ORIGIN' -o "${o%.o}" ;;
      *) common+=("$o");;
    esac
done
mkdir "$s/artifacts"
cp "$s"/{scan_planner_node,closed_loop_controller,cv/lib/libcv_bridge.so} \
    "$s"/install/lib/libscan_planner_msgs__rosidl_{typesupport_cpp,typesupport_introspection_cpp,generator_c}.so "$s/artifacts/"
