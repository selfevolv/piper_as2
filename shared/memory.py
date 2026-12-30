"""FAST-LIO to RTAB-Map keyframe writer for surveys and isolated replay."""
import json
import math
import os
from pathlib import Path
import queue
import struct
import subprocess
import threading

import numpy as np

WORKER = Path(os.environ["AS2_RTAB_WORKER"]) if "AS2_RTAB_WORKER" in os.environ else (
    Path(__file__).resolve().parents[1]/".cache/ros-lab/lyrical/memory/worker")


def near(a, b):
    return math.dist(a[:2], b[:2]) < .28 and math.cos(a[2]-b[2]) > math.cos(.24)


class Memory:
    """One writer per map revision. No database or pipe I/O on the control thread."""

    def __init__(self, folder, worker=WORKER, mapping=None, camera=None, *, replay_transform=None, native_grid=False):
        if mapping is None and replay_transform is None:
            raise ValueError("Replay requires a planar pose transform")
        self.replay_transform = replay_transform
        self.native_grid = native_grid
        self.camera = camera
        self.mapping = mapping
        self.folder = folder
        self.worker = worker
        self.pending = queue.Queue(maxsize=128 if mapping is not None else 8)
        self.done = threading.Event()
        self.last = None
        self.error = None
        self.dropped = self.sent = self.skipped = 0
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def offer(self, ns, odom, pose, level, tilt=None):
        if self.done.is_set() or (self.mapping is None and self.last is not None
                                 and near(pose, self.last)):
            return
        # Native segmentation consumes the completed recording offline. Apply
        # backpressure instead of dropping keyframes while LocalGridMaker runs.
        if self.native_grid:
            while not self.done.is_set():
                try:
                    self.pending.put((ns, odom, pose, level, tilt), timeout=.1)
                    return True
                except queue.Full:
                    continue
            return
        try:
            self.pending.put_nowait((ns, odom, pose, level, tilt))
            self.last = pose
            return True
        except queue.Full:
            self.dropped += 1

    def close(self):
        self.done.set()
        self.thread.join(timeout=None if self.native_grid else 30)
        if self.thread.is_alive():
            self.error = "RTAB-Map flush still pending"

    def run(self):
        import fcntl
        import shutil
        import sqlite3
        child = lock = log = None
        count = 0
        try:
            root = self.folder
            root.mkdir(parents=True, exist_ok=True)
            lock = (root/"writer.lock").open("a")
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            db = root/"memory.db"
            initial = db.stat().st_size if db.exists() else 0
            if initial:
                with sqlite3.connect(db) as conn:
                    count = conn.execute("select count(*) from Node").fetchone()[0]
                    if conn.execute("PRAGMA quick_check").fetchone() != ("ok",):
                        raise ValueError("RTAB-Map database check failed")
                conn.close()
            index = root/"coverage.json"
            covered = json.loads(index.read_text()) if index.exists() and initial else []
            fresh = []
            anchor = overlap = None
            before = count
            while not self.done.is_set() or not self.pending.empty():
                try:
                    stamp, odom, pose, cloud, tilt = self.pending.get(timeout=.1)
                except queue.Empty:
                    continue
                if not child and any(near(pose, p) for p in covered):
                    overlap = stamp, odom, pose, cloud, tilt
                    self.skipped += 1
                    continue
                if shutil.disk_usage(root).free < 512*1024**2:
                    raise OSError("Insufficient space for memory updates")
                if child is None:
                    log = (root/"worker.log").open("wb")
                    args = [self.worker, db, root/"session.txt"]
                    if self.mapping is not None:
                        args.extend([root, str(self.mapping)])
                    if self.camera:
                        args.append("--visual")
                    env = dict(os.environ, LD_LIBRARY_PATH="", OMP_NUM_THREADS="1")
                    if self.native_grid:
                        env["AS2_RTAB_NATIVE_GRID"] = "1"
                    child = subprocess.Popen(args, stdin=subprocess.PIPE,
                        stdout=log, stderr=log, env=env)
                    if self.mapping is None:
                        planar = self.replay_transform
                        anchor = planar(*pose) @ np.linalg.inv(planar(*odom))
                # Seed a new session with the last shared observation for registration.
                frames = [(stamp, odom, pose, cloud, tilt)]
                if overlap:
                    frames.insert(0, overlap)
                    overlap = None
                for ns, local, location, scan, rotation in frames:
                    if self.mapping is None:
                        mat = anchor @ planar(*local)
                        location = (mat[0,3], mat[1,3], math.atan2(mat[1,0], mat[0,0]))
                    xyz = np.ascontiguousarray(scan, dtype="<f4")
                    child.stdin.write(struct.pack("<5d", ns*1e-9, *location, len(xyz)))
                    child.stdin.write(xyz.tobytes())
                    if self.camera:
                        self.camera.write(child.stdin, root, ns, xyz, rotation)
                    child.stdin.flush()
                    self.sent += 1
                    if self.mapping is None and not any(near(location, p) for p in covered):
                        fresh.append(location)
                if child.poll() is not None:
                    raise RuntimeError("RTAB-Map ended before flush")
            if child:
                child.stdin.close()
                if child.wait(timeout=20) or not (root/"session.txt").read_text().endswith("closed\n"):
                    raise RuntimeError("RTAB-Map session did not commit")
                with sqlite3.connect(db) as conn:
                    count = conn.execute("select count(*) from Node").fetchone()[0]
                conn.close()
                if count <= before:
                    raise RuntimeError("RTAB-Map saved no keyframes")
                if count-before != self.sent:
                    fresh.clear()  # Never claim uncommitted coverage.
                tmp = index.with_suffix(".new")
                tmp.write_text(json.dumps(covered+fresh))
                tmp.replace(index)
            lines = (root/"session.txt").read_text().splitlines() if child else []
            self.stats = dict(nodesBefore=before, nodesAfter=count, bytesBefore=initial,
                joins=sum(s.startswith("join ") for s in lines),
                proximity=sum(int(s.split()[3]) > 0 for s in lines if s.startswith("frame ")),
                peakWM=max([int(s.split()[2]) for s in lines if s.startswith("frame ")] or [0]),
                bytesAfter=db.stat().st_size if db.exists() else 0, sent=self.sent,
                skipped=self.skipped, dropped=self.dropped)
            if self.camera:
                self.stats.update(cameraFrames=len(self.camera.times), maxSkewNs=self.camera.max_skew,
                    loopClosures=sum(int(s.split()[4]) > 0 for s in lines if s.startswith("frame ")))
            (root/"status.json").write_text(json.dumps(self.stats))
        except Exception as exc:
            self.error = str(exc)
            self.done.set()
        finally:
            if child and child.poll() is None:
                child.kill()
                child.wait()

            if log:
                log.close()
            if lock:
                lock.close()
