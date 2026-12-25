"""Obstacle sensor sources for the isolated simulator."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import subprocess

import numpy as np

from shared.recorded_obstacles import endpoints, configure as configure_sources


def adapter():
    if os.getenv("AS2_SIM_BASE") == "unitree":
        return os.getenv("AS2_SIM_CMU")


def adapt_sensors(params):
    """Unitree publishes both measured clouds. The planar plant only publishes LaserScan."""
    if os.getenv("AS2_SIM_BASE") == "unitree":
        if not adapter():
            raise ValueError("Unitree onboard profile requires AS2_SIM_CMU")
        return
    for name in ("global_costmap", "local_costmap"):
        layer = params[name][name]["ros__parameters"]["obstacle_layer"]
        layer["observation_sources"] = "scan"
        layer.pop("ground")
        layer["scan"].update(topic="/scan", data_type="LaserScan")


def configure(params):
    configure_sources(params)
    for key in ("global_costmap", "local_costmap"):
        layer = params[key][key]["ros__parameters"]
        # Overwrite only cells observed by the obstacle layer. Unknown cells
        # remain NO_INFORMATION and do not overwrite the underlying static map.
        layer["track_unknown_space"] = True
        layer["obstacle_layer"]["combination_method"] = 0


class Terrain:
    """Process one FAST-LIO scan at a time outside the control callback."""
    def __init__(self, node):
        from sensor_msgs.msg import PointCloud2
        self.hits = node.create_publisher(PointCloud2, "measured_hits", 5)
        self.floor = node.create_publisher(PointCloud2, "measured_ground", 5)
        binary = Path(adapter()).resolve()
        env = dict(os.environ, LD_LIBRARY_PATH=str(binary.parent/"lib")+":"+os.getenv("LD_LIBRARY_PATH", ""))
        self.child = subprocess.Popen([str(binary)], env=env, stdin=subprocess.PIPE,
                                      stdout=subprocess.PIPE)
        self.pool = ThreadPoolExecutor(1)
        self.pending = None
        self.node = node
        self.published = 0

    def compute(self, cloud, pose, bins, stamp):
        # Pose is FAST-LIO body -> odom, without the map correction.
        relative = cloud @ pose[:3, :3].T
        p = np.asarray(pose[:3, 3], dtype="<f8")
        frame = (len(cloud).to_bytes(4, "little") + p.tobytes()
                 + (relative+p).astype("<f4").tobytes())
        self.child.stdin.write(frame)
        self.child.stdin.flush()
        height = np.frombuffer(self.child.stdout.read(4*len(cloud)), "<f4")
        if len(height) != len(cloud):
            raise RuntimeError("CMU stream ended before the scan was complete")
        yaw = np.arctan2(pose[1, 0], pose[0, 0])
        return stamp, endpoints(relative, height, yaw, bins, .08, 10., 6., (-.03, .065), (.065, .62))

    def offer(self, lio, bins, stamp):
        from sensor_msgs_py.point_cloud2 import create_cloud_xyz32
        from std_msgs.msg import Header
        if self.pending:
            if not self.pending.done():
                return
            when, pair = self.pending.result()
            for pub, xy in zip((self.hits, self.floor), pair):
                xyz = np.zeros((len(xy), 3), dtype=np.float32)
                xyz[:, :2] = xy
                pub.publish(create_cloud_xyz32(Header(stamp=when, frame_id="virtual_scan"), xyz))
            self.published += 1
        self.pending = self.pool.submit(self.compute, lio.body_cloud, lio.sensor_pose.copy(), bins, stamp)

    def close(self):
        self.child.terminate()
        self.pool.shutdown()
        self.child.wait()
        self.child.stdin.close()
        self.child.stdout.close()
        self.node.get_logger().info(f"CMU paired observations published: {self.published}")
