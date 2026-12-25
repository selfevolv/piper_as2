#!/usr/bin/env bash
# Only use the isolated Lyrical transport build, never the deployed planner.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
s=$(realpath "${1:?AS2_SCAN_TRANSPORT=1 build directory}")
params=$(realpath "${2:?nav_scan.profile YAML}")
p=$(readlink -e "$HOME/.local/share/as2-ros/lyrical/current/ros")
pcl=${PCL_ROOT:-/usr}
out=$(mktemp -d)
echo "Replay binaries: $out"
cd "$s/src/planner"
inc=(-I"$out" -I"$here/../../include" -I"$pcl/include/pcl-1.14" -I"$pcl/include/eigen3"
     -I"$pcl/include" -I"$p/include/opencv5" -I"$p/include")
for d in */include "$p"/include/*; do
  if [[ "$d" == */include || -d "$d/${d##*/}" ]]; then inc+=(-I"$d"); fi
done
mkdir "$out/plan_env"
sed '/^class GridMap {$/a\  friend struct RayReplay;' plan_env/include/plan_env/grid_map.h > "$out/plan_env/grid_map.h"
cp plan_env/src/grid_map.cpp "$out/"
python3 - "$out/grid_map.cpp" <<'PY'
from pathlib import Path
import sys
path = Path(sys.argv[1])
source = path.read_text()
old = """if (md_.flag_traverse_[vox_idx] == md_.raycast_num_)
        {
          break;"""
if source.count(old) != 1:
    raise ValueError("Unexpected SCAN ray traversal")
path.write_text(source.replace(old, old.replace("break;", "if (!continue_ray) break;")))
PY
export LD_LIBRARY_PATH="$s/install/lib:$p/lib"
"${CXX:-g++}" -std=c++20 -O2 -DNDEBUG "${inc[@]}" "$here/ray-replay.cpp" "$s/raycast.o" \
    -L"$pcl/lib/x86_64-linux-gnu" -lpcl_common -L"$p/lib" -lrclcpp -lrcl -lrmw -lrosidl_runtime_c \
    -llibstatistics_collector -ltracetools -lrcutils -lrcpputils -ltf2_ros -ltf2 -lcv_bridge -lopencv_core -lmessage_filters \
    -l{statistics_msgs,geometry_msgs,nav_msgs,sensor_msgs,std_msgs,tf2_msgs,visualization_msgs}__rosidl_typesupport_cpp \
    -Wl,-rpath-link,"$p/lib" -Wl,--no-as-needed -lpng16 -ltiff -ljpeg -o "$out/replay"
export RMW_IMPLEMENTATION=rmw_cyclonedds_cpp AMENT_PREFIX_PATH="$p"
export CYCLONEDDS_URI=$(python3 "$here/../../src/as2_localization/as2_localization/loopback.py" rays)
"$p/bin/python" "$here/rays.py" "$out" "$params"
