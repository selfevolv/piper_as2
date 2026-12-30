#!/usr/bin/env bash
# Sourced only by project commands. Never modify the login shell or system ROS settings.
set -eo pipefail
umask 077
export AS2_HOME="$HOME/as2_platform"
export ROS_LOG_DIR="$AS2_HOME/logs"
release=$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
export PYTHONDONTWRITEBYTECODE=1
source /opt/ros/foxy/setup.bash
source ~/cyclonedds_ws/install/local_setup.bash
source ~/unitree_ros2/cyclonedds_ws/install/local_setup.bash
export RMW_IMPLEMENTATION=rmw_cyclonedds_cpp ROS_DOMAIN_ID=0
export CYCLONEDDS_URI='<CycloneDDS><Domain><General><Interfaces><NetworkInterface address="192.168.123.18"/></Interfaces><AllowMulticast>spdp</AllowMulticast></General></Domain></CycloneDDS>'
ldd /opt/ros/foxy/lib/librmw_cyclonedds_cpp.so | grep -F "$HOME/cyclonedds_ws/install/cyclonedds/lib/libddsc.so" >/dev/null
test "$(basename "$(readlink -f "$HOME/cyclonedds_ws/install/cyclonedds/lib/libddsc.so.0")")" = libddsc.so.0.10.2
cd "$AS2_HOME"
ulimit -c 0
if [[ "$1" == ssh || "$1" == ssh-check ]]; then
    cd "$release"
    if [[ "$1" == ssh-check ]]; then
        if [[ ! -f libikcp.so ]]; then
            gcc -O2 -shared -fPIC ikcp.c -o libikcp.so
        fi
        python3 -B -c 'import ssh_service, rclpy, std_msgs.msg; ssh_service.ssh_kcp.library(); ssh_service.wire.load_key(ssh_service.Path("../config/ssh.key"))'
        exit 0
    fi
    exec python3 -Bu ssh_service.py
fi
if [[ "$1" == storage || "$1" == storage-check ]]; then
    export ROS_LOG_DIR=/tmp/as2-storage
    if [[ "$1" == storage-check ]]; then
        cd "$release"
        python3 -B -c 'import storage_service, rclpy, std_msgs.msg; storage_service.wire.load_key(storage_service.Path("../config/storage.key"))'
        exit 0
    fi
    exec python3 -Bu "$release/storage_service.py"
fi
if [[ "$1" == slam-check || "$1" == slam ]]; then
    export AS2_RTAB_WORKER="$release/worker"
    export AS2_STATIC_SCRIPT="$release/static_cloud.py"
    export AS2_STATIC_PYTHON="$AS2_HOME/static-map/bin/python"
fi
if [[ "$1" == slam-check ]]; then
    test -x "$AS2_RTAB_WORKER" && test -x "$AS2_STATIC_PYTHON" || exit 1
    env -u LD_LIBRARY_PATH -u PYTHONPATH "$AS2_STATIC_PYTHON" -B "$AS2_STATIC_SCRIPT" --help >/dev/null
    env -u LD_LIBRARY_PATH -u PYTHONPATH "$AS2_STATIC_PYTHON" -B -c '
from importlib.metadata import version
from dufomap import dufomap
if version("dufomap") != "1.1.1":
    raise SystemExit("Expected dufomap 1.1.1")
dufomap(.05, .05, 1, num_threads=1)'
    env -u LD_LIBRARY_PATH "$AS2_RTAB_WORKER" </dev/null || test "$?" = 2
    (cd "$release" && python3 -B -c '
import registered_survey as r
import numpy as np
pixels = np.full((32, 32), r.UNKNOWN, np.uint8)
pixels[:, 16] = r.OCCUPIED
grid = dict(width=32, height=32, pixels=pixels, origin=[0, 0], resolution=r.RESOLUTION)
r.estimate_rotation(grid)
r.rotated_pixels(grid, np.eye(2))')
    (cd "$release" && python3 -B -c 'import live_mapping, registered_survey as r; r.mounting()')
    if test -f config/visual-survey.json; then
        sync_mode=$(python3 -c '
import json
with open("config/visual-survey.json") as f:
    cfg = json.load(f)
if not cfg.get("capture_only"):
    print(cfg.get("time_sync", "fixed"))')
        if [[ $sync_mode == openvins ]]; then
            test -x "$release/camera_clock" || { echo "OpenVINS camera_clock missing"; exit 1; }
            env -u LD_LIBRARY_PATH "$release/camera_clock" </dev/null || test "$?" = 2
        fi
    fi
    test -r "$release/sensors.yaml"
    ros2 bag record --help | grep -F -- '--qos-profile-overrides-path' >/dev/null
    test -r /opt/ros/foxy/lib/libsqlite3_storage_plugin.so || ros2 pkg prefix rosbag2_storage_default_plugins >/dev/null
    python3 -B -c 'import numpy, yaml, rclpy, sensor_msgs.msg, nav_msgs.msg, std_msgs.msg, std_srvs.srv'
    bin=ros2_ws/install/fast_lio/lib/fast_lio/fastlio_mapping
    test -x "$bin" && test -r "$release/fastlio.yaml" || exit 1
    deps=$(ldd "$bin")
    if grep -q 'not found' <<<"$deps"; then echo "$deps" >&2; exit 1; fi
    for d in logs recordings maps; do test -w "$d"; done
    exit 0
fi
if [[ "$1" == slam ]]; then
    until python3 -c 'import socket; socket.socket(socket.AF_INET, socket.SOCK_DGRAM).bind(("192.168.123.18",0))' 2>/dev/null; do
        sleep 3
    done
    exec python3 -Bu "$release/slam.py"
fi
exec 8>logs/acquire.lock
flock -n 8 || { echo 'AS2 acquisition already running' >&2; exit 3; }
exec python3 -B current/profile_as2.py "$@"
