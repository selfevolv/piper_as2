#!/usr/bin/env bash
# Install the project-local Cyclone DDS library and uv environment on macOS.
set -euo pipefail
cd "$(dirname "$0")/../.."

for command in git cmake uv; do
    if ! command -v "$command" >/dev/null 2>&1; then
        printf '需要先提供 %s。\n' "$command" >&2
        exit 1
    fi
done

export UV_CACHE_DIR="$PWD/.cache/uv"
export UV_PYTHON_INSTALL_DIR="$PWD/.cache/uv-python"
export CYCLONEDDS_HOME="$PWD/.cache/cyclonedds"
cyclone_source="$PWD/.cache/cyclonedds-src"
cyclone_build="$PWD/.cache/cyclonedds-build"
mkdir -p "$PWD/.cache"

if [[ ! -e "$CYCLONEDDS_HOME/lib/libddsc.dylib" ]]; then
    if [[ ! -d "$cyclone_source/.git" ]]; then
        git clone --depth 1 --branch 0.10.5 \
            https://github.com/eclipse-cyclonedds/cyclonedds.git "$cyclone_source"
    fi
    cmake -S "$cyclone_source" -B "$cyclone_build" \
        -DCMAKE_INSTALL_PREFIX="$CYCLONEDDS_HOME" -DCMAKE_BUILD_TYPE=Release \
        -DCMAKE_POLICY_VERSION_MINIMUM=3.5 -DBUILD_EXAMPLES=OFF -DBUILD_TESTING=OFF \
        -DENABLE_SECURITY=OFF -DENABLE_SSL=OFF -DENABLE_SHM=OFF
    cmake --build "$cyclone_build" --target install --parallel 6
fi

uv sync --project dependencies/python --locked --python 3.12
