#!/usr/bin/env bash
set -eo pipefail
umask 077
release=$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")
export AS2_HOME="$HOME/as2_platform"
cd "$AS2_HOME"
source ./lyrical-env.sh
export PYTHONNOUSERSITE=1
export ROS_LOG_DIR="$AS2_HOME/logs"
export AS2_STATIC_PYTHON="$release/runtime/bin/python" AS2_STATIC_SCRIPT="$release/static_cloud.py"
export AS2_RTAB_WORKER="$release/worker"
export AS2_LIVO_ROOT="$release/livo"
ulimit -c 0
if [[ ${1:-} == --check ]]; then
    test -x "$AS2_LIVO_ROOT/fastlivo_mapping"
    test -r "$AS2_LIVO_ROOT/config/avia.yaml"
    test -r "$AS2_LIVO_ROOT/config/HILTI22.yaml"
    if ldd -r "$AS2_LIVO_ROOT/fastlivo_mapping" 2>&1 | grep -E 'not found|undefined symbol|/opt/ros/(foxy|noetic)/'; then
        exit 1
    fi
    env -u LD_LIBRARY_PATH -u PYTHONPATH -u CONDA_PREFIX LD_PRELOAD=libgomp.so.1 \
        /usr/bin/python3 -B "$release/livo_camera.py" --check
    test -r navigation-current/nav_jt128.py
    test -r navigation-current/fastlio.yaml
    test -x "$release/worker"
    test ! -e config/visual-survey.json
    env -u LD_LIBRARY_PATH -u CONDA_PREFIX PYTHONPATH="$release" "$AS2_STATIC_PYTHON" -B -c '
import registered_survey, static_cloud, preview, cv2
cv2.createLineSegmentDetector(cv2.LSD_REFINE_ADV)
registered_survey.mounting()
preview.compressor()
m = static_cloud.StreamingMap()
m.model.close()
'
    PYTHONPATH="$release" "$AS2_NAV_PREFIX/bin/python" -B -c 'import slam, record, preview, live_mapping, livo_session, livo_survey; preview.compressor()'
    exit
fi
exec "$AS2_NAV_PREFIX/bin/python" -Bu "$release/slam.py" "$@"
