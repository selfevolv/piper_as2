"""FAST-LIO2 keyframes to RTAB-Map and static map export, shared with Orin."""
import os
import subprocess
import time
import math
from pathlib import Path
import shutil
import tempfile

import numpy as np

if __package__:
    from .memory import Memory
    from .lio_map import RESOLUTION
else:  # flat Orin release
    from memory import Memory
    RESOLUTION = .05


def install(stage, target):
    # Atomic first publication. Never replace a database containing later sessions.
    target.mkdir(parents=True, exist_ok=True)
    if not (target/"memory.db").exists():
        with tempfile.TemporaryDirectory(dir=target) as tmp:
            import os
            copy = Path(tmp)/"memory.db"
            shutil.copyfile(stage/"memory.db", copy)
            os.link(copy, target/"memory.db")


class RtabSurvey:
    algorithm = "FAST-LIO2 + RTAB-Map"
    cleanup = "DUFOMap + SOR"

    def __init__(self, mount, prior=None, camera=None, *, native_grid=False):
        self.temp = tempfile.TemporaryDirectory(prefix="as2-survey-", dir="/tmp")
        self.folder = Path(self.temp.name)
        if prior:
            shutil.copyfile(prior/"memory.db", self.folder/"memory.db")
        if camera:
            if prior:
                raise ValueError("Visual survey requires a new map")
            self.algorithm = "FAST-LIO2 + RTAB-Map (VisIcp)"
        self.mem = Memory(self.folder, mapping=mount, camera=camera, native_grid=native_grid)
        self.stamps = []
        self.last = self.image = self.version = None
        self.origin = None

    def add(self, stamp, pose, body, tilt=None):
        if self.mem.error:
            raise RuntimeError(self.mem.error)
        if (not self.last or math.dist(self.last[:2], pose[:2]) >= .08
                or abs(math.remainder(pose[2]-self.last[2], math.tau)) >= .12):
            if self.mem.offer(stamp, pose, pose, body, tilt):
                self.stamps.append(stamp)
                self.last = tuple(pose)
        return self.read()

    def read(self):
        path = self.folder/"grid.bin"
        if not path.exists() or path.stat().st_mtime_ns == self.version:
            return False
        self.version = path.stat().st_mtime_ns
        raw = path.read_bytes()
        x,y,h,w = np.frombuffer(raw, "<f8", 4)
        self.image = np.frombuffer(raw, np.int8, offset=32).reshape(int(h),int(w))
        self.origin = np.array([x,y])/RESOLUTION
        return True

    def pixels(self):
        return self.image

    def finish(self, stage, progress=None):
        self.mem.close()
        if self.mem.error or self.mem.dropped or not self.mem.sent:
            raise RuntimeError(self.mem.error or f"Incomplete RTAB-Map keyframe stream: {self.mem.sent} sent, {self.mem.dropped} dropped")
        if self.mem.stats["nodesBefore"] and not self.mem.stats["joins"]:
            raise RuntimeError("RTAB-Map 未关联历史地图，保留原图")
        self.version = None
        if not self.read() or not np.isin(self.image, [-1,0,100]).all():
            raise ValueError("Invalid RTAB-Map occupancy map")
        for name in ("memory.db", "session.txt", "status.json"):
            shutil.copyfile(self.folder/name, stage/name)
        shutil.copyfile(self.folder/"rays.txt", stage/"rays.txt")
        sessions = {}
        for line in (self.folder/"session.txt").read_text().splitlines():
            if line.startswith("trace "):
                _, key, x, y = line.split()
                sessions.setdefault(key, []).append([float(x), float(y)])
        self.traces = list(sessions.values())
        script = Path(os.environ["AS2_STATIC_SCRIPT"])
        output = self.folder/"static.pcd"
        env = {k:v for k,v in os.environ.items() if k not in ("LD_LIBRARY_PATH","PYTHONPATH","PYTHONHOME","CONDA_PREFIX")}
        if os.getenv("AS2_STATIC_PACKAGES"):
            env["PYTHONPATH"] = os.environ["AS2_STATIC_PACKAGES"]
        with (stage/"cleanup.log").open("wb") as log:
            with subprocess.Popen([os.environ.get("AS2_STATIC_PYTHON","/usr/bin/python3"),
                                   str(script), str(self.folder), str(output)],
                                  stdout=log, stderr=subprocess.STDOUT, env=env) as result:
                deadline = time.monotonic()+300
                try:
                    while result.poll() is None:
                        if progress:
                            progress(self.cleanup)
                        if time.monotonic() >= deadline:
                            raise TimeoutError("DUFOMap + SOR timeout")
                        try:
                            result.wait(timeout=1)
                        except subprocess.TimeoutExpired:
                            pass
                finally:
                    if result.poll() is None:
                        result.kill()
        if result.returncode:
            raise RuntimeError("DUFOMap + SOR failed: "+(stage/"cleanup.log").read_text()[-400:])
        with output.open("rb") as stream:
            for line in stream:
                if line.strip() == b"DATA binary":
                    break
            xyz = np.fromfile(stream, "<f4").reshape(-1,3)
        if len(xyz)<100 or not np.isfinite(xyz).all():
            raise RuntimeError("Invalid static map")
        return xyz

    def close(self):
        self.mem.close()
        if not self.mem.thread.is_alive():
            self.temp.cleanup()
