#!/usr/bin/env bash
# Run from the repository root. Use a dedicated WSL prefix, never the robot environment.
set -eo pipefail
root="$(cd "$(dirname "$0")/../.." && pwd)"
caller="$PWD"
lab="$root/.cache/ros-lab/lyrical"
store="$HOME/.local/share/as2-ros/lyrical"
export ROS_DISTRO=lyrical
if [[ "$1" == --lyrical ]]; then shift; fi
# Keep the benchmark clock and writable state separate from interactive sessions.
unset AS2_NAV_BENCH
domain=75
if [[ "$1" == nav-bench ]]; then
    domain=76
    export AS2_NAV_BENCH=1
    lab="$lab/bench"
fi
mkdir -p "$lab"
mkdir -p -m 700 "$HOME/.local/share/as2-ros"
# Domain separation prevents DDS cross-talk, not CPU and I/O contention.
# Benchmark runs also need exclusive access to the simulator host.
if [[ "$domain" == 76 ]]; then
    exec 7>"$HOME/.local/share/as2-ros/domain-75.lock"
    flock -n 7 || { echo "Stop the interactive simulation before benchmarking" >&2; exit 3; }
fi
exec 9>"$HOME/.local/share/as2-ros/domain-$domain.lock"
flock -n 9 || { echo "AS2 ROS domain $domain is already in use" >&2; exit 3; }
exec 8>"$lab/runtime.lock"
flock -n 8 || { echo 'Another isolated run is active' >&2; exit 3; }
python3 "$root/simulation/build/prepare.py"
candidate="$(readlink -e "$store/current")"
[[ "$candidate" == "$store"/env-* ]] || exit 2
prefix="$candidate/ros"
[[ -x "$prefix/bin/python" ]] || { echo "$ROS_DISTRO prefix unavailable" >&2; exit 2; }
export AS2_SCAN_ROOT="${AS2_SCAN_ROOT:-$HOME/.local/share/as2-scan}"
export AS2_STATIC_PACKAGES="${AS2_STATIC_PACKAGES:-$HOME/.local/share/as2-static/pkgs}"
export AS2_STATIC_SCRIPT="$root/scripts/mapping/static_cloud.py"
export HOME="$lab/runtime" TMPDIR="$lab/runtime" ROS_HOME="$lab/runtime/.ros"
export ROS_LOG_DIR="$ROS_HOME/log" ROS_DOMAIN_ID="$domain"
export RMW_IMPLEMENTATION=rmw_cyclonedds_cpp
unset ROS_LOCALHOST_ONLY ROS_STATIC_PEERS
export ROS_AUTOMATIC_DISCOVERY_RANGE=SYSTEM_DEFAULT
CYCLONEDDS_URI="$(python3 "$root/simulation/src/as2_localization/as2_localization/loopback.py" "$1")"
export CYCLONEDDS_URI
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1
export MAMBA_ROOT_PREFIX="$lab/flat"
mkdir -p "$ROS_LOG_DIR"
cd "$lab/runtime"
export PATH="$prefix/bin:$PATH" CONDA_PREFIX="$prefix" AMENT_PREFIX_PATH="$prefix"
export LD_LIBRARY_PATH="$prefix/lib"
unset PYTHONPATH
scan="$AS2_SCAN_ROOT/install"
if [[ "$1" == mission || "$1" == nav-bench ]]; then
    export LD_LIBRARY_PATH="$scan/lib:$LD_LIBRARY_PATH"
    export AMENT_PREFIX_PATH="$scan:$AMENT_PREFIX_PATH"
    for pkg in "$scan"/lib/python*/site-packages; do
        [[ ! -d "$pkg" ]] || export AS2_SCAN_PY="$pkg"
    done
fi
case "$1" in
    walk-grid)
        export PYTHONPATH="$root:$root/simulation/src/as2_localization"
        cd "$caller"
        exec python "$root/simulation/bench/check_walk_grid.py" "${@:2}"
        ;;
    nav-bench)
        [[ "$AS2_NAV_BENCH" == 1 ]] || exit 2
        export PYTHONPATH="$root:$root/simulation/src/as2_localization${AS2_SCAN_PY:+:$AS2_SCAN_PY}"
        if [[ "$2" == --teach-trial ]]; then
            export AS2_NAV_PROFILE=experimental
            exec prlimit --core=1:1 -- python -u "$root/simulation/bench/teach_bench.py" "${@:3}"
        fi
        if [[ "$2" == --export-candidate ]]; then
            export AS2_NAV_PROFILE=experimental
            exec prlimit --core=1:1 -- python -u "$root/simulation/bench/export_candidate.py" "${@:3}"
        fi
        exec prlimit --core=1:1 -- python -u "$root/simulation/bench/nav_bench.py" "${@:2}"
        ;;
    check-manipulation)
        export PYTHONPATH="$root:$root/simulation/src/as2_localization:$root/workstation:$root/.cache/ros-lab/mink"
        exec prlimit --core=1:1 -- python -u "$root/simulation/bench/check_manipulation.py" "${@:2}"
        ;;
    check-patrol)
        export PYTHONPATH="$root:$root/simulation/src/as2_localization"
        exec prlimit --core=1:1 -- python -u "$root/simulation/bench/check_patrol.py" "${@:2}"
        ;;
    mission)
        # Mission uses the live Python source and the ROS prefix above, no colcon overlay.
        export PYTHONPATH="$root:$root/simulation/src/as2_localization${AS2_SCAN_PY:+:$AS2_SCAN_PY}"
        exec prlimit --core=1:1 -- python -u -m as2_localization.mission --work "$lab/runtime/arena" "${@:2}"
        ;;
    build)
        colcon --log-base log build --base-paths "$root/simulation/src" --packages-select as2_localization --event-handlers console_direct+
        ;;
    cdr)
        source install/local_setup.bash
        cd "$caller"
        exec python "$root/scripts/data/check-ros2-cdr.py" "${@:2}"
        ;;
    check)
        python -c 'import rclpy, sensor_msgs, nav2_msgs, tf2_ros, mujoco, numpy, yaml; print("ROS dependencies ready")'
        cd "$root"
        python -B -m unittest discover -s tests/simulation -p test_navigation_stations.py
        python -B -m unittest \
            tests.simulation.test_tracking.OnboardTracking tests.onboard.test_sim_localization_config \
            tests.simulation.test_tracking.Tracking.test_dense_route_with_installed_nav2 \
            tests.simulation.test_lio_registration.Registration.test_independent_ray_returns \
            tests.onboard.test_onboard_navigation.DiagnosticsTests.test_linux_telemetry_without_ros_graph
        ;;
    *) echo 'Use check, build, cdr, walk-grid, mission, check-patrol, check-manipulation or nav-bench' >&2; exit 2;;
esac
