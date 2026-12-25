"""Shared loopback defaults. CLI flags override environment values."""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.append(str(ROOT))
DIST = ROOT / "frontend/dist"
SENSOR_CACHE = ROOT / ".cache/sensors"
DASHBOARD_PORT = int(os.getenv("AS2_DASHBOARD_PORT", "8765"))
SENSOR_PORT = int(os.getenv("AS2_SENSOR_PORT", "8780"))
CONTROL_PORT = 8766
CAMERA_PORT = 8767
DIAGNOSTIC_PORT = 8770
NAVIGATION_PORT = CONTROL_PORT
CLOUD_PORT = DASHBOARD_PORT
ROS_DISTRO = os.getenv("AS2_ROS_DISTRO", "AS2-ROS2")
DDS_PYTHON = ROOT / ".venvs/dds310/Scripts/python.exe"
RESOURCE_HOME = Path(os.getenv("AS2_RESOURCE_HOME", ROOT / "data")).resolve()
DEFAULT_RECORDINGS = RESOURCE_HOME / "recordings"
# Keep existing downloads and partial transfers together on unmigrated checkouts.
_legacy = ROOT / "sensor-maps"
DEFAULT_CLOUDS = (
    _legacy if any(_legacy.glob("pcd-*")) else RESOURCE_HOME / "pointclouds"
)
MAPS = Path(os.getenv("AS2_MAPS", DEFAULT_CLOUDS)).resolve()


def use_localization_package():
    """Use checkout algorithms without starting ROS or importing the simulation runtime."""
    source = str(ROOT / "simulation/src/as2_localization")
    if source not in sys.path:
        sys.path.insert(0, source)
