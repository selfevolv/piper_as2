#!/bin/bash
# Local Unitree simulation only. Install the same CMU stream binary as the replay.
set -euo pipefail
stream=${1:?path to CMU Terrain/Sim/live}
pcl=${2:?directory of its PCL runtime libraries}
dest="$HOME/.local/share/as2-cmu"
mkdir -p "$dest/lib"
install -m 755 "$stream" "$dest/live"
for name in filters common sample_consensus search kdtree octree; do
    install -m 644 "$pcl/libpcl_$name.so.1.14" "$dest/lib/"
done
export LD_LIBRARY_PATH="$dest/lib:$HOME/.local/share/as2-ros/lyrical/current/ros/lib"
"$dest/live" </dev/null
sha256sum "$dest/live" "$dest"/lib/*.so.* > "$dest/SHA256SUMS"
