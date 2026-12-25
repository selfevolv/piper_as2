#!/usr/bin/env bash
# Build the unmodified Explore Lite frontier algorithm against the local Nav2 ABI.
set -euo pipefail
: "${EXPLORE_SRC:?m-explore-ros2/explore at 326cf8a0b487c34246bb8f3326afbcd69576dc60}"
src="$(cd "$(dirname "$0")" && pwd)"
prefix="$(readlink -e "$HOME/.local/share/as2-ros/lyrical/current/ros")"
out="$src/../../.cache/ros-lab/lyrical"
mkdir -p "$out"
(cd "$EXPLORE_SRC" && sha256sum -c - <<'HASH'
bfd1b6424451214d206263ca96fefdc4ff1be62463a9311acd2ab804d02b8e5d  include/explore/costmap_tools.h
87f71bacf5f8aa09d516ecc1363de0a27cc5910c7d99eb373cc033295e441b8b  include/explore/frontier_search.h
d3ad7f7842ad3914157c35348ef7731549b6097910af51d3c447892a723b2213  src/frontier_search.cpp
HASH
)
includes=(-I"$prefix/include" -I"$EXPLORE_SRC/include")
for d in "$prefix"/include/*; do
    if [[ -d "$d/${d##*/}" ]]; then includes+=(-I"$d"); fi
done
"${CXX:-g++}" "$@" -std=c++20 -DNDEBUG -O1 -fPIC -shared "${includes[@]}" \
    "$src/../experiments/frontiers/frontiers.cpp" "$EXPLORE_SRC/src/frontier_search.cpp" -L"$prefix/lib" \
    -lnav2_costmap_2d_core -lrclcpp -lrcutils -lrcpputils -Wl,-z,defs -o "$out/frontiers.new"
mv "$out/frontiers.new" "$out/frontiers.so"
