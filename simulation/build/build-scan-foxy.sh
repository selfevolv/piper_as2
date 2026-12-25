#!/usr/bin/env bash
# Build pristine SCAN-Planner algorithms in a new, non-active Foxy workspace.
# Usage: bash build-scan-foxy.sh /path/to/SCAN-Planner /new/workspace [nav]
set -e
here=$(dirname "$(realpath "$0")")
rev=d0b921c9b05a6d291d144d60882b2e0e88d2c0e0
repo=$(realpath "${1:?upstream repository}")
mkdir "${2:?new workspace}"
cd "$2"
set -o pipefail
git -C "$repo" archive "$rev" src/planner LICENSE NOTICE | tar -xm
source /opt/ros/foxy/setup.bash
# Humble uses newer tf2 header names. Foxy deduces the subscription message
# type from a by-value shared pointer and cannot infer it from const ref.
sed -i -e 's|tf2_geometry_msgs.hpp|tf2_geometry_msgs.h|g' \
       -e 's|tf2/utils.hpp|tf2/utils.h|g' src/planner/plan_manage/src/*.cpp
find src/planner \( -name '*.cpp' -o -name '*.h' \) -exec \
  sed -Ei 's/const ([a-zA-Z_:0-9]+::ConstSharedPtr) *\&/\1 /g' {} +
# Resolve the imported FLANN target in each PCL consumer on Ubuntu 20.04.
sed -i '/^find_package(ament_cmake REQUIRED)/a find_package(PCL REQUIRED COMPONENTS common io filters)' \
  src/planner/{path_searching,bspline_opt,traj_utils,plan_manage}/CMakeLists.txt
if [[ ${3:-} == nav ]]; then python3 "$here/scan_transport.py"; fi
export MAKEFLAGS=-j2 CMAKE_BUILD_PARALLEL_LEVEL=2
nice -n 16 colcon build --executor parallel --parallel-workers 2 --cmake-args \
  -DBUILD_TESTING=OFF -DCMAKE_BUILD_TYPE=Release '-DCMAKE_CXX_FLAGS_RELEASE=-O1 -DNDEBUG'
