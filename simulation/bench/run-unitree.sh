#!/usr/bin/env bash
# Both DDS implementations run in a private network namespace with loopback only.
set -euo pipefail
cd "$(dirname "$0")/../.."
export AS2_SIM_BASE=unitree
exec unshare -Urn bash -ec '
    ip link set lo up
    if [[ "${AS2_NAV_PROFILE:-onboard}" == onboard && "$1" != response && "$1" != --teach-trial && "$1" != --export-candidate ]]; then
        export AS2_SIM_CMU="$HOME/.local/share/as2-cmu/live"
    fi
    if [[ "$1" == mission ]]; then
        if [[ -x "$HOME/.local/share/as2-unitree-cpp/unitree-as2" ]]; then
            export AS2_UNITREE_PREFIX="${AS2_UNITREE_PREFIX:-$HOME/.local/share/as2-unitree-cpp}"
        fi
        export AS2_UNITREE_WEB=1
        if [[ "${AS2_NAV_PROFILE:-onboard}" == experimental ]]; then export AS2_RTAB_SURVEY=1 AS2_NAV_ROUTE=1; fi
        if [[ "${2:-}" == --cmu ]]; then
            export AS2_SIM_CMU="$HOME/.local/share/as2-cmu/live" AS2_SIM_FOOTPRINT=unitree
            set -- mission "${@:3}"
        fi
    fi
    if [[ -n "${AS2_SIM_CMU:-}" && ! -x "$AS2_SIM_CMU" ]]; then
        echo "Install CMU stream first (simulation/build/install-cmu-stream.sh)" >&2
        exit 1
    fi
    if [[ "$1" == mission ]]; then
        exec bash simulation/bench/run-offline.sh --lyrical "$@"
    fi
    if [[ "$1" == response ]]; then
        p=$HOME/.local/share/as2-ros/lyrical/current/ros
        export LD_LIBRARY_PATH="$p/lib" OPENBLAS_NUM_THREADS=1 AS2_NAV_BENCH=1
        export PYTHONPATH="$PWD:$PWD/simulation/src/as2_localization"
        exec "$p/bin/python" -B -u simulation/bench/unitree_response.py
    fi
    exec bash simulation/bench/run-offline.sh --lyrical nav-bench "$@"
' as2 "${@}"
