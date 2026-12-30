#!/usr/bin/env bash
# Run inside an isolated Noetic workspace with its own loopback network.
set -eo pipefail
source devel/setup.bash
export LD_LIBRARY_PATH="$PWD/deps/lib:${LD_LIBRARY_PATH:-}"
export ROS_HOSTNAME=localhost ROS_MASTER_URI=http://localhost:11311
input=$(realpath -e "$1")
shift
feed="$input/as2.bag"
if [[ ${1:-} == --live ]]; then
  feed=--live
  shift
elif [[ ${1:-} == --pipe ]]; then
  feed=--pipe
  shift
  export ROS_MASTER_URI=http://localhost:11312
fi
rgb=()
if [[ ${1:-} == --rgb ]]; then
  rgb=(--rgb)
  shift
fi
stream=()
if [[ ${1:-} == --stream && $# == 2 ]]; then
  [[ -p "$2" || ! -e "$2" ]] || { echo "Use a FIFO or a new stream file" >&2; exit 2; }
  stream=("$2")
elif (( $# )); then
  echo 'Usage: run.sh INPUT [--live|--pipe] [--rgb] [--stream FIFO_OR_NEW_FILE]' >&2
  exit 2
fi
mkdir "$input/result"
roscore -p "${ROS_MASTER_URI##*:}" >"$input/result/master.log" 2>&1 &
master=$!
trap 'kill "$master" 2>/dev/null || true; wait "$master" || true' EXIT
until rosparam list >/dev/null 2>&1; do
  kill -0 "$master"
  sleep .1
done
rosparam load src/fast_livo/config/avia.yaml
rosparam load "$input/as2.yaml"
rosparam set /common/lid_topic /lidar_points
rosparam set /common/imu_topic /lidar_imu
rosparam set /common/img_topic /front/image
devel/lib/fast_livo/fastlivo_mapping "$feed" "$input/result" "${rgb[@]}" "${stream[@]}"
touch "$input/result/complete"
