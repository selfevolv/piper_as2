#!/usr/bin/env bash
set -euo pipefail
: "${RTAB_ROOT:?Path to extracted Noble packages}"
ws="$(cd "$(dirname "$0")" && pwd)"
out="$ws/../../.cache/ros-lab/lyrical/memory"
mkdir -p "$out/lib"
rt="$RTAB_ROOT/opt/ros/jazzy"
arch=x86_64-linux-gnu
lib="$RTAB_ROOT/usr/lib/$arch"
export LD_LIBRARY_PATH="$rt/lib/$arch:$rt/lib:$lib:$lib/blas:$lib/lapack:$RTAB_ROOT/usr/lib:${LD_LIBRARY_PATH:-}"
"${CXX:-g++}" "$@" -std=c++17 -O2 -DNDEBUG -I"$rt/include/rtabmap-0.23" -I"$RTAB_ROOT/usr/include/opencv4" \
    "$ws/../../shared/memory_worker.cpp" -L"$rt/lib/$arch" -L"$lib" -lrtabmap_core -lrtabmap_utilite -lopencv_core \
    -Wl,--disable-new-dtags,-rpath,'$ORIGIN/lib' -o "$out/worker.new"
ldd "$out/worker.new" | awk -v root="$RTAB_ROOT/" 'index($3,root)==1 {print $3}' | while read -r dep; do
    install -C -m 755 "$dep" "$out/lib/"
done
mv "$out/worker.new" "$out/worker"
env -u LD_LIBRARY_PATH "$out/worker" </dev/null || test "$?" = 2
