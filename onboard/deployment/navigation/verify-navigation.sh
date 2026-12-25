#!/usr/bin/env bash
# Verify artifacts and native dependencies. No navigation goals or motor output.
set -euo pipefail
release_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
cd "$release_dir"
sha256sum -c SHA256SUMS
for file in ./*.sh; do bash -n "$file"; done
: "${AS2_PLATFORM_ROOT:=$HOME/as2_platform}"
test -f "$AS2_PLATFORM_ROOT/config/navigation.env" || { echo 'Missing config/navigation.env' >&2; exit 1; }
set -a
source "$AS2_PLATFORM_ROOT/config/navigation.env"
set +a
bash "$release_dir/navigation_frontend.sh" --check
: "${AS2_NAV_PREFIX:?Configure existing Nav2 installation in config/navigation.env}"
test -x "$AS2_NAV_PREFIX/bin/python"
export CONDA_PREFIX="$AS2_NAV_PREFIX"
export PATH="$AS2_NAV_PREFIX/bin:$PATH"
export LD_LIBRARY_PATH="$AS2_NAV_PREFIX/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export AMENT_PREFIX_PATH="$AS2_NAV_PREFIX${AMENT_PREFIX_PATH:+:$AMENT_PREFIX_PATH}"
export AS2_NAV_PARAMETERS="${AS2_NAV_PARAMETERS:-$release_dir/navigation.yaml}"
"$AS2_NAV_PREFIX/bin/python" -B - "$release_dir" <<'PY'
import ast,os,sys,subprocess
from pathlib import Path
release=Path(sys.argv[1]);sys.path.insert(0,str(release))
for file in release.glob('*.py'):ast.parse(file.read_text(encoding='utf-8-sig'))
from lifecycle_service import Service
from lifecycle_client import RemoteLauncher
if not (release/'as2-lifecycle.service').is_file():
    raise RuntimeError('Missing lifecycle service')
from nav_stack import check_ekf
check_ekf()
from nav_gicp import load_gicp
load_gicp()
from nav_launch import NODES,executable,verified_parameters,normalize
config=verified_parameters(os.environ['AS2_NAV_PARAMETERS'],os.environ.get('AS2_NAV_PARAMETERS_MANIFEST'))
prefixes=os.environ['AMENT_PREFIX_PATH'].split(os.pathsep)
normalize(config,release,os.environ['AS2_NAV_PARAMETERS'],prefixes)
if (release/'libas2_scan.so').is_file():
    import ctypes
    ctypes.CDLL(str(release/'libas2_scan.so'))
    env = dict(os.environ, LD_LIBRARY_PATH=f"{release}:{os.environ['AS2_NAV_PREFIX']}/lib", LC_ALL='C')
    for name in ('scan_planner_node', 'closed_loop_controller',
                 'libscan_planner_msgs__rosidl_typesupport_cpp.so',
                 'libscan_planner_msgs__rosidl_typesupport_introspection_cpp.so'):
        result = subprocess.run(['ldd', '-r', str(release/name)], env=env, text=True,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        if result.returncode or any(m in result.stdout for m in ('not found', 'undefined symbol', '/opt/ros/foxy/')):
            raise RuntimeError(f'Incompatible Lyrical SCAN artifact {name}\n{result.stdout}')
for package,name in NODES:
    binary=executable(package,name,prefixes)
    check=subprocess.run(['ldd',str(binary)],capture_output=True,text=True)
    if check.returncode or 'not found' in check.stdout:
        raise RuntimeError('Missing native dependencies for '+name+'\n'+check.stdout+check.stderr)
import rclpy,nav2_msgs.action,lifecycle_msgs.srv,tf2_ros,sensor_msgs.msg
from nav_diagnostics import MotionDiagnostics
print('Native Nav2 dependencies and frozen configuration verified; no goals sent')
PY
