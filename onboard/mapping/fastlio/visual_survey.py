"""Opt-in AS2 front RTP camera recording and calibrated RTAB-Map observations."""
from bisect import bisect_left, bisect_right
from contextlib import contextmanager, closing
import json
from pathlib import Path
from types import SimpleNamespace
import sqlite3
import struct
import threading
import time

import numpy as np

CONFIG = Path("config/visual-survey.json")
FRONT_720P = Path(__file__).with_name("as2-front-720p.json")


def initial_camera(doc):
    """Resolve the AS2 geometry once and store it with this recording."""
    if not doc.get("calibrate_camera") or doc.get("capture_only"):
        return doc
    doc = doc.copy()
    if "intrinsics" not in doc or "distortion" not in doc:
        seed = json.loads(FRONT_720P.read_bytes())
        if any(doc.get(key, seed[key]) != seed[key] for key in ("model", "size", "intrinsics")):
            raise ValueError("Custom camera intrinsics need matching distortion")
        # Older profiles supplied D explicitly with the same implicit 400 px K.
        doc = {**seed, **doc}
    if "body_from_optical" not in doc:
        from scipy.spatial.transform import Rotation
        from nav_calibration import load
        body, _ = load()
        if body is None:
            raise ValueError("AS2 camera initialization needs navigation-frames.json")
        # Nominal mechanical origins in base, metres. Use the calibrated body
        # axes, not the raw scanner axes, for the decoded FAST-LIO observations.
        camera_xyz = np.array([.260949879, .058425665, .083565534])
        lidar_xyz = np.array([.276663160, 0., .078862547])
        base_from_housing = Rotation.from_euler("xyz", [0, 84, 180], degrees=True)
        # Optical right, down, forward = housing +Y, +X, -Z.
        housing_from_optical = Rotation.from_matrix([[0,1,0],[1,0,0],[0,0,-1]])
        body_from_base = Rotation.from_quat(body[3:]).inv()
        q = body_from_base * base_from_housing * housing_from_optical
        doc["body_from_optical"] = body_from_base.apply(camera_xyz-lidar_xyz).tolist() + q.as_quat().tolist()
    return doc


def calibration(doc):
    import cv2
    from nav_sensors import rigid
    if doc.get("time_sync", "fixed") not in ("fixed", "openvins"):
        raise ValueError("Unknown camera time_sync setting")
    if type(doc.get("calibrate_camera", False)) is not bool:
        raise ValueError("calibrate_camera must be boolean")
    if doc.get("calibrate_camera") and (doc.get("time_sync") != "openvins" or doc["model"] != "fisheye"):
        raise ValueError("Joint camera calibration requires OpenVINS and raw fisheye frames")
    initial = doc.get("offset_ns", 0 if doc.get("time_sync") == "openvins" else None)
    w, h = doc["size"]
    fx, fy, cx, cy = doc["intrinsics"]
    d = np.asarray(doc["distortion"], dtype=float)
    if (type(w) is not int or type(h) is not int or (w, h) != (1280, 720) or not np.isfinite([fx, fy, cx, cy]).all()
            or min(fx, fy) <= 0 or not (0 <= cx < w and 0 <= cy < h)
            or not np.isfinite(d).all() or type(initial) is not int
            or type(doc["max_skew_ns"]) is not int or doc["max_skew_ns"] < 0):
        raise ValueError("Invalid AS2 video calibration or timestamp parameters")
    k = np.array([[fx, 0, cx], [0, fy, cy], [0, 0, 1.]], dtype=float)
    if doc["model"] == "fisheye" and d.shape == (4,):
        rectify = cv2.fisheye.initUndistortRectifyMap
    elif doc["model"] == "plumb_bob" and d.shape in ((4,), (5,), (8,)):
        rectify = cv2.initUndistortRectifyMap
    else:
        raise ValueError("Unsupported AS2 distortion model")
    return rigid(doc["body_from_optical"]), rectify(k, d, np.eye(3), k, (w,h), cv2.CV_32FC1)


def capture(path, doc, stop, wake):
    import gi
    gi.require_version("Gst", "1.0")
    from gi.repository import Gst
    Gst.init(None)
    pipe = Gst.parse_launch(
        "udpsrc address=230.1.1.1 port=1720 multicast-iface=eth0 "
        "! application/x-rtp,media=video,encoding-name=H264,clock-rate=90000 "
        "! rtph264depay ! h264parse ! avdec_h264 ! videoconvert ! jpegenc "
        "! appsink name=frames sync=false drop=false wait-on-eos=false")
    sink = pipe.get_by_name("frames")
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE calibration(doc TEXT)")
        db.execute("INSERT INTO calibration VALUES(?)", (json.dumps(doc),))
        db.execute("CREATE TABLE frames(pts_ns INTEGER PRIMARY KEY, jpeg BLOB)")
        db.commit()
        try:
            pipe.set_state(Gst.State.PLAYING)
            draining = False
            while True:
                if stop.is_set() and not draining:
                    if not pipe.send_event(Gst.Event.new_eos()):
                        raise RuntimeError("Cannot finalize AS2 camera stream")
                    draining = True
                sample = sink.emit("try-pull-sample", Gst.SECOND // 10)
                if not sample:
                    error = pipe.get_bus().pop_filtered(Gst.MessageType.ERROR | Gst.MessageType.EOS)
                    if draining and error and error.type == Gst.MessageType.EOS:
                        break
                    if error:
                        raise RuntimeError("AS2 RTP stream stopped: " + str(error))
                    continue
                buf = sample.get_buffer()
                if buf.pts == Gst.CLOCK_TIME_NONE:
                    raise ValueError("Missing camera PTS")
                running = sample.get_segment().to_running_time(Gst.Format.TIME, buf.pts)
                if running == Gst.CLOCK_TIME_NONE:
                    raise ValueError("Invalid camera segment")
                # Pipeline presentation time on the Orin wall clock, not exposure time.
                elapsed = pipe.get_clock().get_time() - pipe.get_base_time()
                stamp = time.time_ns() - elapsed + running
                db.execute("INSERT INTO frames VALUES(?,?)",
                           (stamp, buf.extract_dup(0, buf.get_size())))
                db.commit()
                wake.set()
        finally:
            pipe.set_state(Gst.State.NULL)
        if not db.execute("SELECT 1 FROM frames LIMIT 1").fetchone():
            raise RuntimeError("No AS2 front camera frames recorded")


@contextmanager
def recording(folder):
    if not CONFIG.exists():
        yield
        return
    from concurrent.futures import ThreadPoolExecutor
    doc = initial_camera(json.loads(CONFIG.read_bytes()))
    session = SimpleNamespace(clock=None, camera=None)
    online = doc.get("time_sync") == "openvins" and not doc.get("capture_only")
    if doc.get("capture_only") is not True:
        mount, maps = calibration(doc)
    stop, wake, done = threading.Event(), threading.Event(), threading.Event()
    with ThreadPoolExecutor(max_workers=2) as pool:
        clock = None
        if online:
            from camera_clock import estimate, WORKER
            if not WORKER.is_file():
                raise RuntimeError("Missing OpenVINS camera_clock worker")
            session.clock = {"initialized": False}
            clock = pool.submit(estimate, folder, doc, mount, maps, wake, done, session)
        session.camera = pool.submit(capture, folder.with_suffix(".camera.sqlite"), doc, stop, wake)
        try:
            yield session
        finally:
            stop.set()
            try:
                session.camera.result()
            finally:
                done.set()
                wake.set()
            if clock:
                clock.result()


def compensated_mount(mount, poses, stamp, exposure):
    """T_body(stamp)<-optical(exposure) from bracketing FAST-LIO body poses."""
    from scipy.spatial.transform import Rotation, Slerp
    times = [p[0] for p in poses]
    if not times[0] <= exposure <= times[-1]:
        raise ValueError("Camera exposure outside FAST-LIO trajectory")
    if exposure == stamp:
        return mount
    # Subtract int64 nanoseconds before conversion to double.
    dt = np.array([t-stamp for t in times], dtype=float)
    rotations = Rotation.from_quat([p[4:] for p in poses])
    index = times.index(stamp)
    ref = rotations[index].as_matrix()
    rot = Slerp(dt, rotations)(float(exposure-stamp)).as_matrix()
    pos = np.asarray([p[1:4] for p in poses])
    position = np.array([np.interp(exposure-stamp, dt, axis) for axis in pos.T])
    relative = np.eye(4)
    relative[:3,:3] = ref.T @ rot
    relative[:3,3] = ref.T @ (position-pos[index])
    return relative @ mount


def project(scan, image, transform, intrinsics, field=None):
    """Return metric optical Z and a packed BGR + observation flag per laser return."""
    fx, fy, cx, cy = intrinsics
    h, w = image.shape[:2]
    camera = (scan - transform[:,3]) @ transform[:,:3]
    index = np.flatnonzero(camera[:,2] > 0)
    x, y, z = camera[index].T
    u, v = np.rint(fx*x/z + cx), np.rint(fy*y/z + cy)
    valid = (u >= 0) & (u < w) & (v >= 0) & (v < h)
    index = index[valid]
    pixels = v[valid].astype(int)*w + u[valid].astype(int)
    depth = np.full(h*w, np.inf, dtype="<f4")
    distances = z[valid].astype("<f4")
    np.minimum.at(depth, pixels, distances)
    if field is not None:
        depth[~field.ravel()] = np.inf
    visible = distances == depth[pixels]
    colors = np.zeros((len(scan),4), dtype=np.uint8)
    colors[index[visible],:3] = image.reshape(-1,3)[pixels[visible]]
    colors[index[visible],3] = 1
    depth[~np.isfinite(depth)] = 0
    return depth.reshape(h,w), colors


class Camera:
    def __init__(self, path):
        self.uri = path.resolve().as_uri()+"?mode=ro&immutable=1"
        with closing(sqlite3.connect(self.uri, uri=True)) as db:
            self.doc = json.loads(db.execute("SELECT doc FROM calibration").fetchone()[0])
            self.times = [r[0] for r in db.execute("SELECT pts_ns FROM frames ORDER BY pts_ns")]
        if not self.times:
            raise ValueError("Empty camera recording")
        override = path.with_suffix(".json")
        if override.is_file():
            self.doc = json.loads(override.read_bytes())
        if self.doc.get("capture_only") is True:
            raise ValueError("Calibration capture only, missing " + override.name)
        self.initial = self.doc
        self.clock = None
        if self.doc.get("time_sync") == "openvins":
            from camera_clock import result
            self.clock = result(path, self.doc)
            if self.doc.get("calibrate_camera"):
                geometry = self.clock["camera"]
                self.doc = dict(self.initial, intrinsics=geometry["intrinsics"],
                                distortion=geometry["distortion"], body_from_optical=geometry["body_from_optical"])
        self.mount, self.maps = calibration(self.doc)
        w, h = self.doc["size"]
        u, v = self.maps
        self.valid = (u >= 0) & (u <= w-1) & (v >= 0) & (v <= h-1)
        self.max_skew = 0
        self.matches = []
        self.counts = []

    def match(self, ns, poses=None):
        offset = self.clock["offset_ns"] if self.clock else self.doc["offset_ns"]
        target = ns - offset
        lo, hi = 0, len(self.times)
        if poses is not None:
            lo = bisect_left(self.times, poses[0][0]-offset)
            hi = bisect_right(self.times, poses[-1][0]-offset)
            if lo >= hi:
                raise ValueError(f"No camera frame bracketed by FAST-LIO at {ns}")
        i = bisect_left(self.times, target, lo, hi)
        pts = min(self.times[max(lo,i-1):min(hi,i+1)], key=lambda t: abs(target-t))
        skew = abs(pts-target)
        if skew > self.doc["max_skew_ns"]:
            raise ValueError(f"Camera skew {skew} ns at {ns} exceeds calibration")
        return pts, pts-target

    def write(self, stream, root, ns, scan, tilt):
        import cv2
        poses = None
        if self.clock:
            tilt, poses = tilt
        pts, residual = self.match(ns, poses)
        self.max_skew = max(self.max_skew, abs(residual))
        self.matches.append((ns, pts, residual))
        self.counts.append(len(scan))
        with closing(sqlite3.connect(self.uri, uri=True)) as db:
            raw, = db.execute("SELECT jpeg FROM frames WHERE pts_ns=?", (pts,)).fetchone()
        image = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
        if image is None or list(image.shape[1::-1]) != self.doc["size"]:
            raise ValueError("Unexpected camera resolution")
        image = cv2.remap(image, *self.maps, cv2.INTER_LINEAR)
        mount = compensated_mount(self.mount, poses, ns, ns+residual) if poses else self.mount
        write_projection(stream, root, scan, image, tilt @ mount[:3], self.doc, self.valid)


def write_projection(stream, root, scan, image, transform, doc, valid):
    """One camera model and depth convention for recorded and synchronized images."""
    intrinsics = doc["intrinsics"]
    depth, colors = project(scan, image, transform, intrinsics, valid)
    with (root/"colors.bin").open("ab") as f:
        colors.tofile(f)
    stream.write(struct.pack("<2I4d", *doc["size"], *intrinsics))
    stream.write(transform.astype("<f4").tobytes())
    stream.write(image.tobytes())
    stream.write(depth.tobytes())
