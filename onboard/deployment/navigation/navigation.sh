#!/usr/bin/env bash
# Task bridge stays idle until the webpage submits a map or task.
set -euo pipefail
bridge_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
: "${AS2_NAV_PREFIX:?Set AS2_NAV_PREFIX to the installed Nav2 ROS prefix}"
source "$bridge_dir/lyrical-env.sh"
export AS2_NAV_PARAMETERS="${AS2_NAV_PARAMETERS:-$bridge_dir/navigation.yaml}"
export AS2_NAV_PARAMETERS_MANIFEST="${AS2_NAV_PARAMETERS_MANIFEST:-$AS2_NAV_PARAMETERS.sha256}"
export AS2_NAV_FREE_BT="${AS2_NAV_FREE_BT:-$bridge_dir/navigate-free.xml}"
export AS2_NAV_CMU="${AS2_NAV_CMU:-$bridge_dir/cmu_live}"
export PYTHONDONTWRITEBYTECODE=1
if [[ ${1:-} == --supervisor ]]; then
    exec "$AS2_NAV_PREFIX/bin/python" -Bu "$bridge_dir/lifecycle_service.py"
fi
if [[ ${1:-} == --check ]]; then
    bash "$bridge_dir/navigation_frontend.sh" --check
    exec "$AS2_NAV_PREFIX/bin/python" -B "$bridge_dir/nav_stack.py" --check
fi
exec "$AS2_NAV_PREFIX/bin/python" -Bu "$bridge_dir/navigation.py"
