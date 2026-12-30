"""Feed time-matched FAST-LIO body scans to the shared planar RTAB-Map worker."""
import base64
import json
import zlib
import math
import numpy as np
from scipy.spatial.transform import Rotation

from nav_calibration import load
from nav_sensors import rigid
from rtab_survey import RtabSurvey
from lio_map import RESOLUTION, save_cloud
from direction import estimate_rotation
from grid import FREE, OCCUPIED, UNKNOWN, rotated_pixels, save_grid


def export_grid(output, graph):
    """Use the final optimized grid, leaving RTAB's session and database in graph axes."""
    cells = graph.pixels()
    # RTAB-Map's minimum square includes a large unknown margin. Preserve
    # all observed cells and adjust the metric origin before rotating.
    rows = np.flatnonzero((cells != -1).any(axis=1))
    cols = np.flatnonzero((cells != -1).any(axis=0))
    if not rows.size:
        raise ValueError("Empty RTAB-Map grid")
    cells = cells[rows[0]:rows[-1]+1, cols[0]:cols[-1]+1]
    origin = (graph.origin + [cols[0], rows[0]]) * RESOLUTION
    pixels = np.where(cells == 100, OCCUPIED, np.where(cells == 0, FREE, UNKNOWN)).astype(np.uint8)
    grid = dict(pixels=pixels, width=pixels.shape[1], height=pixels.shape[0],
                origin=origin, resolution=RESOLUTION)
    degrees = estimate_rotation(grid)
    rotation = Rotation.from_euler("z", degrees or 0., degrees=True).as_matrix()
    if degrees:
        pixels, origin = rotated_pixels(grid, rotation[:2, :2])
    save_grid(output, pixels, RESOLUTION, origin)
    return degrees, rotation


def mounting():
    values, _ = load()
    if not values or values[2] <= 0:
        raise ValueError("Missing calibrated body height in config/navigation-frames.json")
    return rigid(values)


def xyz(msg):
    fields = {f.name: f for f in msg.fields}
    if (msg.header.frame_id != "body" or msg.is_bigendian or not msg.width or not msg.height
            or msg.row_step < msg.width*msg.point_step or len(msg.data) != msg.row_step*msg.height):
        raise ValueError("Invalid FAST-LIO body cloud")
    columns = []
    for axis in "xyz":
        f = fields[axis]
        if f.datatype != 7 or f.count != 1 or f.offset+4 > msg.point_step:
            raise ValueError("Expected float32 XYZ")
        columns.append(np.ndarray((msg.height,msg.width), dtype="<f4", buffer=msg.data,
                                  offset=f.offset, strides=(msg.row_step,msg.point_step)).ravel())
    points = np.column_stack(columns)
    if not np.isfinite(points).all():
        raise ValueError("Invalid registered points")
    return points


class RegisteredSurvey:
    def __init__(self, camera=None):
        mount = mounting()
        self.level = mount[:3,:3]
        self.graph = RtabSurvey(float(mount[2,3]), camera=camera, native_grid=True)
        self.pending = {}
        self.paired = []
        self.compensate = camera is not None and camera.clock is not None
        self.previous = self.buffered = None

    def collect(self, stamp, index, value):
        pair = self.pending.setdefault(stamp, [None, None])
        if pair[index] is not None or len(self.pending)>64:
            raise ValueError("Unpaired FAST-LIO cloud or odometry")
        pair[index] = value
        if pair[0] is None or pair[1] is None:
            return
        row, points = self.pending.pop(stamp)
        self.collect_pair(row, points)

    def collect_pose(self, row):
        """Keep the trajectory sample even when a lidar sweep is still open."""
        stamp = row[0]
        if self.paired and self.paired[-1]>=stamp:
            raise ValueError("Out-of-order FAST-LIO pair")
        self.paired.append(stamp)

    def collect_pair(self, row, points, *, image=None):
        """Ingest a complete observation. A rectified image shares this exact pose."""
        if image is not None and (self.compensate or self.graph.mem.camera is None):
            raise ValueError("Synchronized images require a frame-aligned camera")
        self.collect_pose(row)
        if self.compensate:
            # Keep one future pose for a frame exposed after the scan.
            if self.buffered is not None:
                self.add(*self.buffered, following=row)
                self.previous = self.buffered[0]
            self.buffered = row, points
        else:
            self.add(row, points, image=image)

    def add(self, row, points, following=None, *, image=None):
        stamp = row[0]
        x,y,_ = self.level @ row[1:4]
        body = self.level @ Rotation.from_quat(row[4:]).as_matrix()
        # Heading follows the calibrated base forward axis, even with a tilted IMU.
        base = body @ self.level.T
        yaw = math.atan2(base[1,0],base[0,0])
        tilt = Rotation.from_rotvec([0,0,-yaw]).as_matrix() @ body
        view = tilt if image is None else (tilt, image)
        if self.compensate:
            view = (tilt, tuple(p for p in (self.previous, row, following) if p is not None))
        self.graph.add(stamp,(x,y,yaw),points @ tilt.T, view)

    def finish(self, output, rows, progress):
        if self.pending or self.paired != [row[0] for row in rows] or len(rows)<3:
            raise ValueError("Incomplete FAST-LIO pairs")
        if self.buffered is not None:
            self.add(*self.buffered)
            self.buffered = None
        points = self.graph.finish(output, progress)
        degrees, rotation = export_grid(output, self.graph)
        self.alignment = dict(rotationDegrees=degrees, levelFromCameraInit=self.level.tolist(),
                              grid="map.yaml", resolution=RESOLUTION, lidarHeight=self.graph.mem.mapping)
        # Bind the two exact exported files to the same checksum-verified transfer as the poses.
        self.native_grid = dict(yaml=(output/"map.yaml").read_text(encoding="ascii"),
                                pgm=base64.b64encode(zlib.compress((output/"map.pgm").read_bytes())).decode("ascii"))
        # Keep the original camera_init contract for the PCD and every trajectory stamp.
        # Interpolate the optimized planar correction between retained keyframes.
        keys = self.graph.stamps
        poses = np.loadtxt(output/"rays.txt",ndmin=2)
        if poses.shape != (len(keys),6) or not np.isfinite(poses).all():
            raise ValueError("RTAB trajectory and keyframe counts differ")
        indices = np.searchsorted(self.paired,keys)
        t = (np.asarray(self.paired,dtype=np.int64)-self.paired[0])*1e-9
        raw = np.asarray(rows,dtype=float)
        origins = raw[:,1:4] @ self.level.T
        body = self.level @ Rotation.from_quat(raw[:,4:]).as_matrix()
        base = body[indices] @ self.level.T
        angle = np.unwrap(poses[:,5]-np.arctan2(base[:,1,0],base[:,0,0]))
        yaw = np.interp(t,t[indices],angle)
        delta = Rotation.from_rotvec(np.column_stack((yaw*0,yaw*0,yaw))).as_matrix()
        shifted = np.einsum("nij,nj->ni",delta,origins)
        for axis in range(2):
            shift = poses[:,axis+2]-shifted[indices,axis]
            shifted[:,axis] += np.interp(t,t[indices],shift)
        # Apply yaw in the level plane, then return both products to the
        # tilted native convention used by the transfer and projection code.
        aligned_to_native = self.level.T @ rotation
        rotations = Rotation.from_matrix(aligned_to_native @ delta @ body).as_quat()
        corrected = [[stamp,*pos,*q] for stamp,pos,q in zip(self.paired,shifted @ aligned_to_native.T,rotations)]
        (output/"fastlio-original.poses.json").write_text(json.dumps(rows))
        colors = None
        if self.graph.mem.camera:
            camera = self.graph.mem.camera
            if len(camera.matches) != len(keys) or list(poses[:,1].astype(int)) != camera.counts:
                raise ValueError("Camera and optimized scan order differ")
            (output/"camera-pairs.json").write_text(json.dumps(dict(
                fields=["lio_ns", "camera_pts_ns", "residual_ns"], pairs=camera.matches)))
            colors = np.fromfile(self.graph.folder/"static.rgb", dtype="<u4")
        save_cloud(output,points @ aligned_to_native.T, colors)
        return corrected
