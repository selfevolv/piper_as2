"""Local read-only preflight for the Jetson. No network, shell, ROS, or elevation."""
import argparse
import json
import platform
import shutil
import subprocess
from pathlib import Path


def read(path):
    try:
        return Path(path).read_bytes()[:2048].replace(b'\0', b' ').decode(errors='replace').strip()
    except OSError:
        return None


def query(*args):
    try:
        result = subprocess.run(args, timeout=4, capture_output=True, text=True)
        return result.stdout.strip() if not result.returncode else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def inventory(storage, load=read, run=query, disk=shutil.disk_usage, kernel=platform.release):
    os_release = load('/etc/os-release') or ''
    packages = {}
    for pkg in ('nvidia-l4t-core', 'nvidia-jetpack', 'ros-foxy-rosbag2', 'ros-humble-rosbag2'):
        packages[pkg] = run('dpkg-query', '-W', '-f=${Version}', pkg)
    try:
        free = disk(storage).free
    except OSError:
        free = None
    return dict(os=next((r[12:].strip('"') for r in os_release.splitlines()
                         if r.startswith('PRETTY_NAME=')), None),
                kernel=kernel(), l4t=load('/etc/nv_tegra_release'), packages=packages,
                model=load('/proc/device-tree/model'), compatible=load('/proc/device-tree/compatible'),
                root_fs=run('findmnt', '-no', 'FSTYPE', '/'),
                storage_fs=run('findmnt', '-no', 'FSTYPE', '-T', str(storage)),
                free_bytes=free, ntp=run('timedatectl', 'show', '-p', 'NTPSynchronized', '--value'),
                scope="read_only_inventory", source_rate_verified=False,
                calibration_verified=False, recovery_verified=False)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--storage', type=Path, default=Path.cwd())
    print(json.dumps(inventory(parser.parse_args().storage), ensure_ascii=False, indent=2))
