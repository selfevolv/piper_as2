#!/usr/bin/env bash
# Run inside an isolated Noetic workspace with its own loopback network.
set -eo pipefail
source devel/setup.bash
export LD_LIBRARY_PATH="$PWD/deps/lib:${LD_LIBRARY_PATH:-}"
export ROS_HOSTNAME=localhost ROS_MASTER_URI=http://localhost:11311
input=$(realpath -e "$1")
mkdir "$input/result"
roscore >"$input/result/master.log" 2>&1 &
master=$!
trap 'kill "$master" 2>/dev/null || true; wait "$master" || true' EXIT
until rosparam list >/dev/null 2>&1; do
  kill -0 "$master"
  sleep .1
done
rosparam load src/fast_livo/config/avia.yaml
rosparam load "$input/as2.yaml"
devel/lib/fast_livo/fastlivo_mapping "$input/as2.bag" "$input/result"
touch "$input/result/complete"
