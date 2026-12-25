#!/usr/bin/env bash
# Reuse the upstream PhysicsLoop, HG bridge and SDK2 in a separate executable.
set -euo pipefail
ws=$(cd "$(dirname "$0")" && pwd)
root="$ws/../../.cache"
out=${AS2_UNITREE_PREFIX:-/tmp/as2-unitree-cpp}
ros=$(readlink -e "$HOME/.local/share/as2-ros/lyrical/current/ros")
mj=$(dirname "$(find "$ros/lib" -name libmujoco.so.4.1.0 -print -quit)")
test -f "$mj/include/mujoco/mujoco.h"
rev=1eb6642e3f3fdfb7fb13a9794fd6a2dd93ea0e7d
sdk=b7fec6020eb93d4c059a6edf19905e12a75a8d3d
mkdir -p "$out/sdk"
git -C "$root/unitree-mujoco-official" archive "$rev" simulate/src unitree_robots/as2 | tar -C "$out" -xf -
git -C "$root/unitree-sdk2-cpp" archive "$sdk" include lib/x86_64 thirdparty | tar -C "$out/sdk" -xf -
cd "$out"
# No GUI, drag/drop or elastic band. Use Simulation time as clock and synchronize
# SDK2 before each physics tick instead of the asynchronous wall-clock thread.
sed -n '/^  void PhysicsLoop(/,/^} \/\/ namespace/p' simulate/src/main.cc |
  sed -e '/if (sim.droploadrequest.load())/,/\/\/ lock the sim mutex/c\      sim.beforeStep();\n      {' \
      -e '/\/\/ elastic band on base link/,/\/\/ call mj_step/d' \
      -e '/^} \/\/ namespace/d' > physics.inc
grep -q sim.beforeStep physics.inc
sdk_lib=$out/sdk/thirdparty/lib/x86_64
export LD_LIBRARY_PATH="${LD_LIBRARY_PATH:-}:$ros/lib"
"${CXX:-g++}" "$@" -O2 -std=c++17 -pthread -iquote . -Isimulate/src -Isdk/include -Isdk/thirdparty/include \
  -Isdk/thirdparty/include/ddscxx -I"$mj/include" -I"$ros/include" -I"$ros/include/eigen3" \
  "$ws/../bench/unitree_bench.cpp" simulate/src/joystick/joystick.cc -Lsdk/lib/x86_64 -L"$sdk_lib" -L"$ros/lib" \
  -lunitree_sdk2 -lddscxx -lddsc -lfmt -lyaml-cpp -lboost_program_options "$mj/libmujoco.so.4.1.0" \
  -Wl,-rpath,"$sdk_lib:$mj:$ros/lib" -o worker.new
mv worker.new unitree-as2
printf '%s %s\n' "$rev" "$sdk" > revisions.txt
