#!/usr/bin/env bash
# Build in a staging directory on Orin, outside the active release.
set -eo pipefail
here=$(dirname "$(realpath "$0")")
source /opt/ros/foxy/setup.bash
hg="$HOME/as2_platform/hg-668d1ec5/install/unitree_hg"
nice -n 15 g++ -std=c++17 -O2 -Wall -Wextra "$here/joint_reader.cpp" \
    -I"$hg/include" -I/opt/ros/foxy/include -L"$hg/lib" -L/opt/ros/foxy/lib \
    -lunitree_hg__rosidl_typesupport_cpp -lrclcpp -lrcl -lrmw -lrcutils -lrosidl_runtime_c \
    -ltracetools -lrcpputils -llibstatistics_collector -lstatistics_msgs__rosidl_typesupport_cpp \
    -pthread -o "${1:?output path for joint_reader}"
