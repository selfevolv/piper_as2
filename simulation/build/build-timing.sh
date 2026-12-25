#!/usr/bin/env bash
# Build a local pluginlib overlay without touching the pinned ROS distribution.
set -euo pipefail
src="$(cd "$(dirname "$0")" && pwd)"
prefix="$(readlink -e "$HOME/.local/share/as2-ros/lyrical/current/ros")"
lab="$src/../../.cache/ros-lab/lyrical"
mkdir -p "$lab"
out="$(mktemp -d "$lab/timing-XXXXXXXX")"
index="$out/share/ament_index/resource_index"
mkdir -p "$out/lib" "$index/nav2_core__pluginlib__plugin" "$index/packages" "$out/share/as2_timing"
includes=(-I"$prefix/include")
for d in "$prefix"/include/*; do
    if [[ -d "$d/${d##*/}" ]]; then includes+=(-I"$d"); fi
done
"${CXX:-g++}" "$@" -std=c++20 -DNDEBUG -O1 -fPIC -shared "${includes[@]}" \
    "$src/../bench/timed_mppi.cpp" -L"$prefix/lib" -lclass_loader -lament_index_cpp \
    -lrclcpp -lrcutils -lrcpputils -ltinyxml2 -lconsole_bridge -Wl,-z,defs -o "$out/lib/libas2_timed_mppi.so"
echo 'share/as2_timing/controller.xml' > "$index/nav2_core__pluginlib__plugin/as2_timing"
touch "$index/packages/as2_timing"
cat >"$out/share/as2_timing/package.xml" <<'XML'
<package format="3">
  <name>as2_timing</name>
  <version>0.1.0</version>
  <description>Offline controller duration measurements</description>
  <maintainer email="maintainer@example.invalid">AS2 local development</maintainer>
  <license>LicenseRef-Undeclared</license>
</package>
XML
cat >"$out/share/as2_timing/controller.xml" <<'XML'
<library path="as2_timed_mppi">
  <class type="as2_sim::TimedMPPI" base_class_type="nav2_core::Controller"/>
</library>
XML
printf '%s\n' "$prefix" > "$out/ros-prefix"
sha256sum "$src/../bench/timed_mppi.cpp" "$src/lyrical-linux-64.lock" "$out/lib/libas2_timed_mppi.so" | cut -d' ' -f1 > "$out/sha256"
basename "$out" > "$out/active"
mv "$out/active" "$lab/timing-active"
echo "$out"
