#!/usr/bin/env bash
set -eo pipefail
source /opt/ros/noetic/setup.bash
cmake -S sophus -B sophus/build -DCMAKE_INSTALL_PREFIX="$PWD/deps" -DCMAKE_BUILD_TYPE=Release
cmake --build sophus/build --target install -j2
export CMAKE_PREFIX_PATH="$PWD/deps:$CMAKE_PREFIX_PATH"
# Only message headers are needed. No device driver or Livox SDK.
msg=driver/livox_ros_driver/msg
out=src/fast_livo/include/livox_ros_driver
mkdir -p "$out"
for f in "$msg"/*.msg; do
  python3 /opt/ros/noetic/lib/gencpp/gen_cpp.py "$f" -p livox_ros_driver -o "$out" \
    -Ilivox_ros_driver:"$msg" -Istd_msgs:/opt/ros/noetic/share/std_msgs/msg -e /opt/ros/noetic/share/gencpp
done
# JetPack also ships a different OpenCV under /usr/local. Match Noetic cv_bridge.
options=()
if [[ -f /usr/lib/aarch64-linux-gnu/cmake/opencv4/OpenCVConfig.cmake ]]; then
  options+=(-DOpenCV_DIR=/usr/lib/aarch64-linux-gnu/cmake/opencv4)
fi
catkin_make -j${JOBS:-3} "${options[@]}" -DCMAKE_LIBRARY_PATH="$PWD/deps/lib" -DCMAKE_EXE_LINKER_FLAGS="-L$PWD/deps/lib" -DCMAKE_SHARED_LINKER_FLAGS="-L$PWD/deps/lib"
