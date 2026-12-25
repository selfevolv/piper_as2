#!/bin/bash
# Compile the standalone SCAN adapter in the native Nav2 prefix.
set -eu
p=${AS2_NAV_PREFIX:?source lyrical-env.sh first}
out=${1:?output directory}
rpp=${2:-$p}
inc=()
for d in "$p"/include/*/; do
    if test -d "$d/$(basename "$d")"; then inc+=("-I$d"); fi
done
nice -n 15 g++ -std=c++2a -O1 -fPIC -shared -I"$p/include" -I"$p/include/eigen3" \
    -I"$rpp/include/nav2_regulated_pure_pursuit_controller" "${inc[@]}" \
    "$(dirname "$0")/as2_scan.cpp" -o "$out/libas2_scan.so" \
    -L"$rpp/lib" -L"$p/lib" -Wl,-rpath,'$ORIGIN' -lnav2_costmap_2d_core -lnav2_regulated_pure_pursuit_controller \
    -lrclcpp -lnav_msgs__rosidl_typesupport_cpp -lstd_msgs__rosidl_typesupport_cpp \
    -lgeometry_msgs__rosidl_typesupport_cpp -lclass_loader -ltf2 -ltf2_ros
if [[ "$rpp" != "$p" ]]; then
    cp -L "$rpp/lib/libnav2_regulated_pure_pursuit_controller.so" "$out/"
fi
