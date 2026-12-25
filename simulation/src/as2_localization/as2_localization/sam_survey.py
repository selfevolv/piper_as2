"""Isolated SAM trial. Only the simulator benchmark can construct this backend."""

from pathlib import Path
import os
import queue
import struct
import subprocess
import tempfile
import threading
import math
import numpy as np
from shared.lio_map import Survey


ROOT = Path(__file__).resolve().parents[4] / ".cache/ros-lab/lyrical/sam"


def command(session):
    # The incoming stream has already been selected by the shared spatial/angle thresholds.
    return [
        "taskset",
        "-c",
        ",".join(str(i) for i in sorted(os.sched_getaffinity(0))[:4]),
        ROOT / "manager",
        session,
        "--ros-args",
        "--params-file",
        ROOT / "slam_config.yaml",
        "--log-level",
        "warn",
        "-p",
        "keyframe.keyframe_threshold:=0.0",
        "-p",
        "voxel_resolution:=0.08",
        "-p",
        "loop.loop_detection_radius:=1.0",
        "-p",
        "loop.loop_detection_timediff_threshold:=10.0",
        "-p",
        "loop.verbose:=false",
        "-p",
        "local_reg.num_threads:=2",
    ]


class SamSurvey(Survey):
    def __init__(self, mount):
        super().__init__()
        if (os.getenv("AS2_NAV_BENCH") != "1" or os.getenv("AS2_MEMORY_DIR")
                or os.getenv("AS2_RTAB_SURVEY") == "1"):
            raise RuntimeError("SAM requires a private benchmark without a production library")
        self.mount = mount
        self.temp = tempfile.TemporaryDirectory(dir="/tmp")
        self.path = Path(self.temp.name)
        self.queue = queue.Queue(128)
        self.error = None
        self.stop = threading.Event()
        self.count = 0
        self.thread = threading.Thread(target=self.feed, daemon=True)
        self.thread.start()

    def feed(self):
        try:
            with (self.path / "scans").open("xb") as spool, (self.path / "worker.log").open("xb") as log:
                libs = (ROOT / "libs").read_text().strip()
                env = dict(os.environ, LD_LIBRARY_PATH=libs + ":" + os.environ["LD_LIBRARY_PATH"])
                child = subprocess.Popen(
                    command(self.path / "session.txt"),
                    env=env,
                    stdin=subprocess.PIPE,
                    stdout=log,
                    stderr=log,
                )
                try:
                    while not self.stop.is_set() or not self.queue.empty():
                        try:
                            ns, pose, scan = self.queue.get(timeout=0.05)
                        except queue.Empty:
                            continue
                        header = struct.pack("<5d", ns * 1e-9, *pose, len(scan))
                        data = np.ascontiguousarray(scan, dtype="<f4").tobytes()
                        for dest in (spool, child.stdin):
                            dest.write(header)
                            dest.write(data)
                        child.stdin.flush()
                    child.stdin.close()
                    if child.wait(timeout=30):
                        raise RuntimeError(
                            "SAM worker failed: "
                            + (self.path / "worker.log").read_text(errors="replace")[-200:]
                        )
                finally:
                    if child.poll() is None:
                        child.kill()
                        child.wait()
        except Exception as e:
            self.error = str(e)

    def add(self, ns, pose, body):
        if self.error:
            raise RuntimeError(self.error)
        if (
            self.last is not None
            and math.dist(self.last[:2], pose[:2]) < 0.08
            and abs(math.remainder(pose[2] - self.last[2], math.tau)) < 0.12
        ):
            return False
        if body.ndim != 2 or body.shape[1] != 3:
            raise ValueError("Expected deskewed XYZ points")
        if not math.isfinite(ns) or not np.isfinite(pose).all() or not np.isfinite(body).all():
            raise ValueError("Invalid timestamp")
        try:
            self.queue.put_nowait((ns, pose, body))
        except queue.Full as exc:
            raise RuntimeError("SAM did not keep up with the survey") from exc
        self.count += 1
        # Only a provisional display. Never retain a second unoptimized global cloud.
        changed = super().add(pose, body, self.mount)
        self.frames.clear()
        return changed

    def finish(self, stage):
        self.stop.set()
        self.thread.join(timeout=45)
        if self.thread.is_alive() or self.error:
            raise RuntimeError(self.error or "SAM did not finish")
        log = (self.path / "session.txt").read_text().splitlines()
        if not log or log[-1] != "closed":
            raise ValueError("Missing SAM output")
        poses = {
            round(float(t), 6): tuple(map(float, (x, y, a)))
            for k, t, x, y, a, *_ in (line.split() for line in log if line.startswith("pose "))
        }
        if len(poses) != self.count or not np.isfinite(list(poses.values())).all():
            raise ValueError("Missing or invalid optimized poses")
        Survey.__init__(self)
        with (self.path / "scans").open("rb") as f:
            while header := f.read(40):
                t, _, _, _, n = struct.unpack("<5d", header)
                cloud = np.frombuffer(f.read(int(n) * 12), "<f4").reshape(int(n), 3)
                pose = poses.pop(round(t, 6), None)
                if pose is not None:
                    self.last = None
                    super().add(pose, cloud, self.mount)
        if poses:
            raise ValueError("Unmatched SAM keyframes")
        with (self.path / "worker.log").open(errors="replace") as f:
            log.extend(s.rstrip() for s in f if s.startswith("EDGE "))
        (stage / "session.txt").write_text("\n".join(log) + "\n")
        return self.cloud()

    def close(self):
        self.stop.set()
        self.thread.join(timeout=45)
        if not self.thread.is_alive():
            self.temp.cleanup()
