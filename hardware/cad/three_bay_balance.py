"""Three-bay static layout study. Coordinates in AS2 base_link, mm and kg."""
from math import pi, radians

import numpy as np
from trimesh.transformations import rotation_matrix
from yourdfpy import URDF

from assembly import AS2, PIPER, RAIL_MID

# Study inputs, not measured masses, limits or motion commands.
STRUCTURE = (2.0, (0, 0, 185))
ELECTRONICS = (1.0, (0, -110, 145))
CARGO_CENTER = (-280, 0, 200)
MOUNT_Z = RAIL_MID[2] + 40
MOUNT_YAW = radians(-32)  # Same orientation as transport.py
LEGS = ("FL", "FR", "RR", "RL")


def body_mass(robot):
    masses, points = [], []
    for name, link in robot.link_map.items():
        if link.inertial and link.inertial.mass:
            pose = robot.get_transform(name, "base_link") @ link.inertial.origin
            masses.append(link.inertial.mass)
            points.append(pose[:3, 3] * 1000)
    return sum(masses), np.average(points, axis=0, weights=masses)


def study(fixed, positions, cargo_center):
    dog = URDF.load(str(AS2 / "urdf/as2.urdf"), load_meshes=False)
    arm = URDF.load(str(PIPER / "urdf/piper_description.urdf"),
                    filename_handler=lambda fname: str(PIPER.parent / fname.removeprefix("package://")))
    dog.update_cfg({f"{leg}_{joint}_joint": q for leg in LEGS
                    for joint, q in (("thigh", 0.81), ("calf", -1.62))})
    feet = np.array([dog.get_transform(leg + "_foot", "base_link")[:2, 3]
                     for leg in LEGS]) * 1000
    # Clockwise polygon. Each edge has a unit inward normal.
    edges = np.roll(feet, -1, axis=0) - feet
    normals = edges[:, ::-1] * [1, -1] / np.linalg.norm(edges, axis=1)[:, None]
    dog_mass = body_mass(dog)
    print("feet XY", feet.round(1), "dog", dog_mass)
    print("pose mountX cargo grip | tipXYZ | totalKg COMxyz | front right rear left (mm)")
    for label, yaw in (("fold", -pi), ("front", 0), ("left", pi/2), ("right", -pi/2)):
        folded = label == "fold"
        q2, q3, q5 = (0.005, -0.005, 0.32) if folded else (3.005, -2.926, 0)
        q = np.array([yaw - MOUNT_YAW, q2, q3, 0, q5, 0, 0.002, -0.002])
        for joint, angle in zip(arm.actuated_joints, q):
            if not joint.limit.lower <= angle <= joint.limit.upper:
                raise ValueError(joint.name)
        arm.update_cfg(q)
        rot = rotation_matrix(MOUNT_YAW, [0, 0, 1])
        if folded:
            vertices = arm.scene.to_geometry().apply_transform(rot).vertices * 1000
            bounds = np.array([vertices.min(axis=0), vertices.max(axis=0)])
        mass, center = body_mass(arm)
        fingers = [arm.get_transform(f"link{i}", "base_link")[:3, 3] for i in (7, 8)]
        for x in positions:
            # Axis of joint 1, not the mounting hole centre.
            base = np.array([x, 0, MOUNT_Z])
            tip = base + 1000 * (rot[:3, :3] @ np.mean(fingers, axis=0))
            if folded:
                print("folded bounds", (base + bounds).round(1))
                # Camera envelope of the head-stereo layout in base_link.
                pts = vertices + base
                region = pts[(pts[:, 0] >= 215) & (pts[:, 0] <= 245) & (abs(pts[:, 1]) <= 63)]
                if len(region):
                    print("sampled arm Z over camera minus camera top", region[:, 2].min() - 173)
            for cargo in (0, 2):
                for grip in ((0,) if folded else (0, 1)):
                    parts = [dog_mass, (mass, base + rot[:3, :3] @ center), *fixed,
                             (cargo, cargo_center), (grip, tip)]
                    weights, points = zip(*parts)
                    com = np.average(points, axis=0, weights=weights)
                    gaps = ((com[:2] - feet) * normals).sum(axis=1)
                    print(label, x, cargo, grip, tip.round(1), round(sum(weights), 2),
                          com.round(1), gaps.round(1))


if __name__ == "__main__":
    study([STRUCTURE, ELECTRONICS], (120, 0), CARGO_CENTER)
