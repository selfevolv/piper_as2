#!/usr/bin/env bash
# Stage a clean Noetic workspace. Git checkouts and build products stay outside source.
set -eo pipefail
here=$(cd "$(dirname "$0")" && pwd)
cache="$here/../../.cache"
mkdir "$1"
cd "$1"
extract() {
  local repo="$cache/$1" rev=$2
  if [[ ! -d "$repo" ]]; then
    git clone --no-checkout "https://github.com/$3.git" "$repo"
  fi
  mkdir -p "$4"
  git -C "$repo" archive "$rev" | tar -xC "$4"
}
extract fast-livo2 0d2c0346107b75b59934975adec9a6eeeb913c64 hku-mars/FAST-LIVO2 src/fast_livo
extract livo-vikit 6c886c8e5d83997806e00294826d528cea3581dd xuankuzcr/rpg_vikit vikit
mv vikit/vikit_common vikit/vikit_ros src/
extract livo-sophus a621ff2e56c56c839a6c40418d42c3c254424b5c strasdat/Sophus sophus
extract livo-driver 3d240d5666129e1a3052e78ee8487a04b08fdda3 Livox-SDK/livox_ros_driver driver
sed -i 's/unit_complex_.real() = 1.;/unit_complex_.real(1.);/;s/unit_complex_.imag() = 0.;/unit_complex_.imag(0.);/' sophus/sophus/so2.cpp
# AS2 publishes float32 intensity, float64 seconds and uint16 ring.
sed -Ei '/namespace Pandar128_ros/,/namespace robosense_ros/s/(std::)?uint8_t/float/g' src/fast_livo/include/preprocess.h
sed -i 's@static_cast<float>(pl_orig.points\[i\].intensity) / 255.0f@pl_orig.points[i].intensity@' src/fast_livo/src/preprocess.cpp
sed -i '/find_package(catkin REQUIRED COMPONENTS/a  rosbag' src/fast_livo/CMakeLists.txt
# Match Noetic's distro PCL/Eigen allocation ABI across shared libraries.
sed -i 's/-march=native -mtune=native//g' src/fast_livo/CMakeLists.txt
cp "$here/replay.cpp" src/fast_livo/src/main.cpp
cp "$here"/{build,run}.sh .
