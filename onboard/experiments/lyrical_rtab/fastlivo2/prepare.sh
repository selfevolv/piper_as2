#!/bin/bash
# Stage the Lyrical port for the AS2 Orin. Build in its final release directory.
set -eo pipefail
here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/../../../.." && pwd)
cache=$repo/.cache
mkdir "$1"
cd "$1"
extract() {
    local checkout="$cache/$1" url=$2 commit=$3
    shift 3
    if [[ ! -d "$checkout" ]]; then
        git clone --no-checkout "https://github.com/$url.git" "$checkout"
    fi
    git -C "$checkout" archive "$commit" "$@" | tar -x
    echo "$url $commit" >>SOURCES
}

extract livo-lyrical Stars-Js/FAST-LIVO2-Lyrical ac791c26017921c24925c567696b49e717a3d3c7
extract sophus-1.22 strasdat/Sophus de0f8d3d92bf776271e16de56d1803940ebccab9 sophus LICENSE.txt
mv LICENSE.txt Sophus.LICENSE
extract livo-vikit xuankuzcr/rpg_vikit 6c886c8e5d83997806e00294826d528cea3581dd vikit_common
sed -i 's@sophus/se3.h>@sophus/se3.hpp>@;s/ Matrix<double,2,6>/ Eigen::Matrix<double,2,6>/' vikit_common/include/vikit/math_utils.h
# The patch targets the exact archive above, including its line numbers.
sed -i 's/^ *$//' src/{LIVMapper,preprocess}.cpp
git apply --no-index --unidiff-zero "$here/as2.patch"
cp -R "$repo/simulation/include/pcl_conversions" include/
cp "$repo/simulation/fastlivo2/"{exposure,live_input,sweeps}.hpp include/
cp "$here/main.cpp" src/
cp "$here/build.sh" .
