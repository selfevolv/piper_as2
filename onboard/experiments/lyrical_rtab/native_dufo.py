"""Private adapter for registered XYZ only, using the upstream C++ DUFOMap."""
from pathlib import Path
import struct
import subprocess
import weakref

import numpy as np


def stop(proc):
    try:
        proc.stdin.close()
    except BrokenPipeError:
        pass
    proc.stdout.close()
    try:
        proc.wait(timeout=3)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


class NativeMap:
    def __init__(self, resolution, distance, padding, *, num_threads):
        if (resolution, distance, padding, num_threads) != (.05, .05, 1, 1):
            raise ValueError("Rebuild the native DUFOMap worker for this profile")
        self.proc = subprocess.Popen([Path(__file__).with_name("dufo_worker")],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.close = weakref.finalize(self, stop, self.proc)

    def write(self, command, xyz, pose, transform):
        xyz = np.ascontiguousarray(xyz, dtype="<f4")
        if transform or xyz.shape != (len(xyz), 3) or not np.isfinite(xyz).all():
            raise ValueError("Expected registered XYZ")
        self.proc.stdin.write(struct.pack("<II3f", command, len(xyz), *pose[:3]))
        self.proc.stdin.write(xyz.tobytes())
        self.proc.stdin.flush()

    def run(self, xyz, pose, *, cloud_transform):
        self.write(1, xyz, pose, cloud_transform)

    def oncePropagateCluster(self, *, if_propagate, if_cluster):
        if not if_propagate or if_cluster:
            raise ValueError("Only propagation without clustering is supported")
        self.write(2, np.empty((0, 3)), (0, 0, 0), False)

    def segment(self, xyz, pose, *, cloud_transform):
        self.write(3, xyz, pose, cloud_transform)
        data = self.proc.stdout.read(len(xyz))
        if len(data) != len(xyz):
            raise RuntimeError("Incomplete DUFOMap response")
        return np.frombuffer(data, dtype=np.uint8)
