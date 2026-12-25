#!/usr/bin/env bash
# Offline build for the local Lyrical benchmark only. Sources stay in the cache.
set -euo pipefail
ws="$(cd "$(dirname "$0")" && pwd)"
src="${SAM_SRC:-$ws/../../.cache/sam-upstream}"
out="$ws/../../.cache/ros-lab/lyrical/sam"
d="$(mktemp -d)"
trap 'rm -rf -- "$d"' EXIT
extract() {
    local repo=$1 rev=$2 target=$3
    shift 3
    mkdir -p "$d/$target"
    git -C "$repo" archive "$rev" "$@" | tar -C "$d/$target" -xf -
}
extract "$src" 8b58b118e00c7a5a22448741f8d956d638a44ae2 . cpp/kiss_matcher/core ros
extract "$src/sg" a8f2a42d4e022d5afd0b815ee2e2acb7dd479519 sg include
extract "$src/robin" 5623f02f62c63711052bbb8d6096a410ddca0ee4 robin src include
extract "$src/pmc" 4bbd40ababd8e925c4e1845c509173afe766b443 pmc
extract "$src/xenium" 1c449ae953ce2a440b0d16c5ed1181d2754860ab xenium xenium
cd "$d"
# Humble headers -> Lyrical. The replay driver calls the original callbacks
# directly using already paired inputs. Disable its ROS subscriptions, TF
# output and file saving, preserving the pose update in visualizeCurrentData.
sed -i -E '/#include .(tf2|message_filters)/s/\.h([">])/.hpp\1/;s/^ private:/ public:/' ros/include/slam/*
sed -e '100,110d;152,168d;593,$d' -e '/tf_broadcaster_->sendTransform/d' \
    -e '/vis_loop_edges_.emplace_back(query_idx/i\    auto rel = pose_from.between(pose_to); std::cerr << "EDGE " << query_idx << " " << match_idx << " " << rel.x() << " " << rel.y() << " " << rel.rotation().yaw() << std::endl;' \
    ros/src/slam/pose_graph_manager.cpp > manager.cpp
ros=$(readlink -e "$HOME/.local/share/as2-ros/lyrical/current/ros")
rt="${RTAB_ROOT:?Extracted Noble/Jazzy dependencies required}"
pcl="${PCL_ROOT:-/usr}"
arch=x86_64-linux-gnu
j="$rt/opt/ros/jazzy"
export LD_LIBRARY_PATH="${LD_LIBRARY_PATH:-}:$rt/usr/lib/$arch:$j/lib/$arch:$ros/lib"
cxx=${CXX:-g++}
flags=("$@" -std=c++17 -fopenmp -DNDEBUG -Icpp/kiss_matcher/core -Irobin/include -Ipmc/include -Ixenium -Isg/include
       -Iros/include -I"$ws/../include" -I"$pcl/include/pcl-1.14" -I"$pcl/include/eigen3" -I"$pcl/include"
       -I"$j/include" -I"$rt/usr/include" -I"$ros/include")
for dir in "$ros"/include/*; do
    if [[ -d "$dir/${dir##*/}" ]]; then flags+=(-I"$dir"); fi
done
for f in cpp/kiss_matcher/core/kiss_matcher/*.cpp robin/src/*.cpp pmc/pmc*.cpp; do
    if [[ $f != pmc/pmc_driver.cpp ]]; then "$cxx" "${flags[@]}" -O2 -c "$f"; fi
done
"$cxx" "${flags[@]}" -O1 -c ros/src/slam/{loop_detector,loop_closure}.cpp "$ws/../experiments/sam/replay.cpp"
"$cxx" "${flags[@]}" -O1 manager.cpp ./*.o -L"$rt/usr/lib/$arch" -L"$j/lib/$arch" -L"$ros/lib" \
        -lgtsam -ltbb -llz4 -l:libboost_serialization.so.1.83.0 -l:libboost_timer.so.1.83.0 \
        -l:libpcl_{common,filters,search,kdtree,registration,sample_consensus}.so.1.14 \
        -lrclcpp -lrcl -lrmw -lrosidl_runtime_c -llibstatistics_collector -ltracetools -lrcutils -lrcpputils \
        -ltf2_ros -ltf2 -lmessage_filters -l{statistics_msgs,geometry_msgs,nav_msgs,sensor_msgs,visualization_msgs,std_msgs,tf2_msgs}__rosidl_typesupport_cpp \
        -Wl,-rpath-link,"$ros/lib:$rt/usr/lib/$arch:$j/lib/$arch:/usr/lib/$arch" -o manager
mkdir -p "$out"
install -m755 manager "$out/"
install -m644 ros/config/slam_config.yaml "$out/"
printf '%s\n' "$rt/usr/lib/$arch:$j/lib/$arch" > "$out/libs"
