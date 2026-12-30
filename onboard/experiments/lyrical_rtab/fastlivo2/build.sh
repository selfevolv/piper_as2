#!/bin/bash
# Native Orin build with the same isolated Lyrical prefix as build-lyrical-lio.sh.
set -eo pipefail
cd "$(dirname "$(readlink -f "$0")")"
source "$HOME/as2_platform/config/navigation.env"
prefix=$AS2_NAV_PREFIX
mkdir -p build
inc=(-I. -Iinclude -Ivikit_common/include -I/usr/include/pcl-1.10 -I/usr/include/eigen3 -I/usr/include/opencv4 -idirafter "$prefix/include")
for d in "$prefix"/include/*; do
    if [[ -d "$d/${d##*/}" ]]; then inc+=(-I"$d"); fi
done
flags=(-std=c++17 -O3 -DNDEBUG -mcpu=native -mtune=native -ffast-math -pthread -fopenmp
       -DAS2_LYRICAL -DARM_ARCH -DMP_EN -DMP_PROC_NUM=4 -DBOOST_BIND_GLOBAL_PLACEHOLDERS
       -DSOPHUS_USE_BASIC_LOGGING -DSOPHUS_DISABLE_ENSURES -DROOT_DIR='"./"' -fmax-errors=4)
objects=()
for file in src/{IMU_Processing,voxel_map,vio,frame,visual_point,utils}.cpp \
            vikit_common/src/{pinhole_camera,vision,robust_cost,performance_monitor}.cpp \
            src/{preprocess,LIVMapper,main}.cpp; do
    obj=build/$(basename "$file").o
    objects+=("$obj")
    echo "Building $file"
    g++ "${flags[@]}" "${inc[@]}" -c "$file" -o "$obj"
done
g++ -fopenmp -pthread "${objects[@]}" -L"$prefix/lib" -lpcl_io -lpcl_filters -lpcl_common \
    /usr/lib/aarch64-linux-gnu/libopencv_{calib3d,imgcodecs,imgproc,core}.so -llz4 -lz -lsqlite3 \
    -lrclcpp -lrcl -lrmw -lrosidl_runtime_c -llibstatistics_collector -ltracetools -lrcutils -lrcpputils -ltf2_ros -ltf2 \
    -l{statistics_msgs,geometry_msgs,nav_msgs,sensor_msgs,visualization_msgs,tf2_msgs}__rosidl_typesupport_cpp \
    -Wl,-rpath-link,"$prefix/lib" -o build/fastlivo_mapping
export LD_LIBRARY_PATH="$prefix/lib"
ldd -r build/fastlivo_mapping >build/dependencies.log 2>&1
if grep -E 'not found|undefined symbol|/opt/ros/(foxy|noetic)/' build/dependencies.log; then exit 1; fi
mv build/fastlivo_mapping ./fastlivo_mapping
sha256sum fastlivo_mapping
