"""Measure AS2 visual meshes and collision primitives at sampled workbench poses.

This is forward kinematics, not a locomotion controller or a physical gait test.
"""
import argparse
import json
from pathlib import Path
import subprocess
import sys

import numpy as np
from scipy.spatial import ConvexHull

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "workstation"), str(ROOT / "simulation/src/as2_localization")]
from shared.as2 import SWEEP_RADIUS, LENGTH, WIDTH, CRUISE, SIDESTEP, TURN, RADIUS, PADDING, STOP_RADIUS
from as2_localization.envelope import sampled_footprint
from simulation.runtime.physics import Drop, REV, mj


def gait_samples():
    # Use the actual frontend IK, motor order and step amplitude limits.
    program = """
    import {sample,posture} from './frontend/shared/renderers/gait.js'
    const [x,y,w]=JSON.parse(process.argv[1])
    const samples={}
    for(const vx of [-x,0,x]) for(const vy of [-y,0,y]) for(const wz of [-w,0,w]){
      const velocity=[vx,vy,wz]
      const poses=samples[velocity]=[]
      for(const gait of ['walk','trot','high']){
        const frame={truth:[0,0,0],velocity,gait}
        sample(frame)
        for(let i=0;i<32;i++){
          frame.motion.phase=i/32
          poses.push(posture(frame).joints)
        }
      }
    }
    console.log(JSON.stringify(samples))
    """
    return json.loads(subprocess.check_output(
        ["node", "--input-type=module", "-e", program, json.dumps([CRUISE, SIDESTEP, TURN])], cwd=ROOT))


def meshes(model):
    for j in range(model.nmesh):
        start = model.mesh_vertadr[j]
        vertices = model.mesh_vert[start:start + model.mesh_vertnum[j]]
        yield vertices[ConvexHull(vertices).vertices]


ANGLES = np.arange(0, 181, 15)
NORMALS = np.column_stack((-np.sin(np.radians(ANGLES)), np.cos(np.radians(ANGLES))))


def bounds(scene, hulls, supports):
    model, data = scene.model, scene.data
    points = []
    radius = 0.
    primitive, corners = [], []
    for i, kind in enumerate(model.geom_type):
        if not model.geom_bodyid[i]:
            continue
        xy = data.geom_xpos[i, :2] - data.qpos[:2]
        axes = data.geom_xmat[i].reshape(3, 3)[:2]
        size = model.geom_size[i]
        if kind == mj.mjtGeom.mjGEOM_MESH:
            mesh = hulls[model.geom_dataid[i]] @ axes.T + xy
            points.append(mesh)
            radius = max(radius, np.sqrt(np.einsum("ij,ij->i", mesh, mesh).max()))
            continue
        if kind == mj.mjtGeom.mjGEOM_SPHERE:
            extent = support = size[0]
        elif kind == mj.mjtGeom.mjGEOM_BOX:
            extent = np.abs(axes) @ size
            support = np.abs(NORMALS @ axes) @ size
        elif kind == mj.mjtGeom.mjGEOM_CYLINDER:
            extent = np.linalg.norm(axes[:, :2], axis=1)*size[0] + np.abs(axes[:, 2])*size[1]
            projection = NORMALS @ axes
            support = np.linalg.norm(projection[:, :2], axis=1)*size[0] + np.abs(projection[:, 2])*size[1]
        else:
            raise ValueError(f"Unsupported AS2 geometry {kind}")
        # Each primitive lies inside its projected bounding rectangle.
        radius = max(radius, np.linalg.norm(np.abs(xy) + extent))
        corners.extend((xy - extent, xy + extent))
        primitive.append(np.abs(NORMALS @ xy) + support)
    xy = np.vstack(points)
    mesh = np.abs(np.einsum("ij,kj->ik", xy, NORMALS)).max(axis=0)
    supports.append(np.maximum(mesh, np.max(primitive, axis=0)))
    xy = np.vstack((xy, corners))
    return np.array([xy[:, 0].max(), -xy[:, 0].min(), np.abs(xy[:, 1]).max(), radius])


def measure(supports):
    scene = Drop()
    hulls = list(meshes(scene.model))
    result = {"standing": bounds(scene, hulls, supports)}
    for command, poses in gait_samples().items():
        samples = []
        for pose in poses:
            scene.data.qpos[scene.indices] = pose
            mj.mj_forward(scene.model, scene.data)
            samples.append(bounds(scene, hulls, supports))
        result[command] = np.max(samples, axis=0)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--payload", type=Path, help="JSON array of swept hull vertices [x,y,z] in base_footprint, m")
    args = parser.parse_args()
    supports = []
    measured = measure(supports)
    print(REV, "front, rear, half width, radial upper bound (mm)")
    for name, values in measured.items():
        print(name, np.ceil(1000*values).astype(int))
    front, rear, half, radius = np.max(list(measured.values()), axis=0)
    box = sampled_footprint()
    if front > box[0][0] or rear > -box[1][0] or half > box[0][1]:
        raise ValueError("Recompute the candidate envelope for these poses")
    print("aligned corridor width (m), padded polygon / circle / stop circle",
          2*sampled_footprint(PADDING)[0][1], 2*RADIUS, 2*STOP_RADIUS)
    print("minimum sampled radial reserve (m)", RADIUS - radius)

    sweep = np.maximum(np.max(supports, axis=0), np.abs(NORMALS) @ [LENGTH/2, WIDTH/2])
    if radius > SWEEP_RADIUS or sweep.max() > SWEEP_RADIUS:
        raise ValueError("Measured geometry exceeds physics sweep")
    loaded = None
    if args.payload:
        xyz = np.asarray(json.loads(args.payload.read_text("utf8")), dtype=float)
        if xyz.ndim != 2 or xyz.shape[1] != 3 or len(xyz) < 3 or not np.isfinite(xyz).all():
            raise ValueError("Expected finite 3D hull vertices")
        loaded = np.maximum(sweep, np.abs(xyz[:, :2] @ NORMALS.T).max(axis=0))
        print("payload radial excess over physics (mm)", max(0., np.linalg.norm(xyz[:, :2], axis=1).max()-SWEEP_RADIUS)*1000)
    polygon = np.abs(np.asarray(sampled_footprint(PADDING)) @ NORMALS.T).max(axis=0)
    print("centered widths mm: yaw, sampled + body, padded polygon, planning circle, loaded")
    for i, angle in enumerate(ANGLES):
        print(angle, *np.ceil(np.round(2000*np.array([sweep[i], polygon[i], RADIUS]), 9)).astype(int),
              "-" if loaded is None else int(np.ceil(2000*loaded[i])))
