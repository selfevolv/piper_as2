#!/usr/bin/env bash
# Use a clean upstream checkout and an ARM64 C++20 compiler with static libraries.
set -euo pipefail
src=${1:?DUFOMap checkout required}
out=${2:?Output directory required}
test "$(git -C "$src" rev-parse HEAD)" = 11325364c886e68d5e63de5c6ebfe40eec26e74d
test ! -e "$out/dufo_worker"
mkdir -p "$out"
headers=$(mktemp -d)
trap 'rm -r -- "$headers"' EXIT
git -C "$src" archive HEAD include LICENSE | tar -xf - -C "$headers"
# The generic Morton implementation needs no x86 intrinsics on ARM.
sed -i '/^#include <immintrin.h>/d' "$headers"/include/ufo/map/{code,key,ray_caster/ray_caster}.hpp
compiler=${CXX:-aarch64-linux-gnu-g++}
[[ $("$compiler" -dumpmachine) == aarch64* ]]
"$compiler" -std=c++20 -O2 -DNDEBUG -static -s -I"$headers/include" \
    "$(dirname "$0")/dufo_worker.cpp" -o "$out/dufo_worker"
cp "$headers/LICENSE" "$out/DUFOMap-LICENSE"
