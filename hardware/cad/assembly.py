"""Assemble the inspection chassis in the rail frame. CAD in mm, glTF and URDF in m."""

from collections import defaultdict
from itertools import chain
from pathlib import Path

import cadquery as cq
import numpy as np
import trimesh
from trimesh.visual.material import PBRMaterial
from trimesh.visual.texture import TextureVisuals
from yourdfpy import URDF

from four_rails import ARM_X, PLATE_T, carrier
from geometry import INK, TOP, box, loom, up
from inspection_pod import pod

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
AS2 = ROOT / "references/as2/robots/as2_description"
PIPER = ROOT / "references/piper/src/piper_description"

# Layout estimates only. rail_mid is on the top plane of the two rails.
RAIL_MID = (-10, 0, 86)
Y_UP = np.array([[1, 0, 0, 0], [0, 0, 1, 0], [0, -1, 0, 0], [0, 0, 0, 1]])
FRONT, REAR = (1.0, 0.55, 0.09), (0.02, 0.76, 0.72)
BOOT = (0.14, 0.21, 0.28)
# Component estimates for retained frame and instrument meshes only.
GRAMS = {"Orin": 500, "Dust": 26, "Pump": 30, "RH": 5, "Gas": 40, "Control": 25}
DENSITY = {"Al": 2.7, "Print": 0.8, "Steel": 7.85}


def harness():
    # The photos show two short factory jumpers at the recessed end.
    # Heights, plug bodies and bend radii are space claims, not pinouts.
    yield "front_panel", box((16, 61, 2), (109, 0, 7), 2), BOOT
    for tag, y, z, radius in [("lan", 19, 24, 2.5), ("bat", 0, 20, 2.2)]:
        yield "front_boot_" + tag, box((12, 13, 14), (90, y, 11)).edges().fillet(1), BOOT
        yield "front_jack_" + tag, box((12, 13, 9), (110, y, 12.5)).edges().fillet(1), BOOT
        path = (
            cq.Workplane("XZ", origin=(0, y, 0))
            .moveTo(90, 18)
            .lineTo(90, z)
            .threePointArc((100, z + 10), (110, z))
            .lineTo(110, 17)
        )
        yield "front_loop_" + tag, cq.Workplane(origin=(90, y, 18)).circle(radius).sweep(path), FRONT
    yield "front_m8", cq.Workplane("YZ", origin=(84, -19, 10)).circle(5).extrude(5), BOOT

    # Route outer sockets first, then the inner pair. Leads stop at the
    # sides of the chassis; their external destinations are unknown.
    for tag, y, width, height, radius, bend in [
        ("typec", 33, 11, 7, 2, -145),
        ("lan", 11, 15, 14, 2.75, -178),
        ("aux", -10, 13, 11, 2.25, -178),
        ("usb", -34, 16, 9, 2, -145),
    ]:
        z = 7.5
        yield "rear_plug_" + tag, box((24, width, height), (-107, y, z)).edges().fillet(1.4), BOOT
        yield "rear_band_" + tag, box((3, width + 0.4, height + 0.4), (-100, y, z)).edges("|X").fillet(1), REAR
        yield (
            "rear_lead_" + tag,
            loom([(-119, y, z), (bend, y, z), (bend, 116 if y > 0 else -116, z)], radius),
            REAR,
        )


def arm_plug():
    """Illustrative clearance gauge, not a specified or purchased connector."""
    plug = cq.Workplane("YZ", origin=(-41.5, 0, 58.5)).circle(11.5).extrude(38)
    yield "gauge_arm_plug", plug.edges().fillet(1.2), (0.72, 0.36, 0.09)
    elbow = box((11, 12, 12), (-47, 0, 58.5)).edges("|Y").fillet(3)
    yield (
        "gauge_arm_cable",
        elbow.union(up(0, 0, 0, 3, 40).rotate((0, 0, 0), (1, 0, 0), -90).translate((-47, 6, 58.5))),
        INK,
    )


def add_mesh(scene, name, shape, color):
    # The two pod solids use their original STL tolerances, independent of export order.
    if name in ("gas_shell", "gas_tray"):
        verts, faces = shape.tessellate(0.04, 0.12)
    else:
        verts, faces = shape.tessellate(0.03)
    mesh = trimesh.Trimesh([(v.x / 1000, v.z / 1000, -v.y / 1000) for v in verts], faces)
    mesh.unmerge_vertices()
    mesh.visual = TextureVisuals(
        material=PBRMaterial(baseColorFactor=[*color, 1.0], metallicFactor=0.36, roughnessFactor=0.56)
    )
    scene.add_geometry(mesh, node_name=name, geom_name=name)


def mass_group(k):
    if k.startswith(("rear_", "front_", "L_rail", "R_rail", "L_strap", "R_strap", "L_cap", "R_cap")):
        return None
    if k == "cover":
        return "Orin"
    if k in ("deck", "L_beam", "R_beam"):
        return "Al"
    if k.startswith(("inner_", "L_angle", "R_angle", "gas_shell", "gas_tray")):
        return "Print"
    if k.startswith("gas_"):
        return {
            "dust": "Dust",
            "pump": "Pump",
            "rh": "RH",
            "sensor": "Gas",
            "sense": "Gas",
            "rim": "Gas",
            "filter": "Gas",
        }.get(k.split("_")[1], "Control")
    return "Steel"


def annotate_frame(scene):
    volumes = defaultdict(float)
    parts = {}
    for k, m in scene.geometry.items():
        g = mass_group(k)
        if not g:
            continue
        v = abs(m.volume) * 1e6
        volumes[g] += v
        c = m.center_mass
        if not np.all((m.bounds[0] <= c) & (c <= m.bounds[1])):
            c = m.bounds.mean(0)
        parts[k] = g, v, Y_UP[:3, :3].T @ c * 1000
    for key, (kind, volume, center) in parts.items():
        grams = GRAMS[kind] * volume / volumes[kind] if kind in GRAMS else DENSITY[kind] * volume
        scene.geometry[key].metadata.update(mass_kg=grams / 1000, com_rail_mm=center.tolist(), group=kind)


def piper(scene):
    model = URDF.load(str(PIPER / "urdf/piper_description.urdf"), load_meshes=False)
    model.update_cfg({"joint5": 0.0, "joint7": 0.002, "joint8": -0.002})
    mount = trimesh.transformations.translation_matrix(((ARM_X + 5) / 1000, 0, (TOP + PLATE_T) / 1000))
    for link in model.robot.links:
        frame = mount @ model.get_transform(link.name)
        for visual in link.visuals:
            mesh = trimesh.load_mesh(PIPER / "meshes" / Path(visual.geometry.mesh.filename).name)
            mesh.apply_transform(Y_UP @ frame @ visual.origin)
            name = "piper_base" if link.name == "base_link" else "fold_" + link.name
            light = link.name in ("link2", "link3")
            mesh.visual = trimesh.visual.TextureVisuals(
                material=trimesh.visual.material.PBRMaterial(
                    baseColorFactor=[151, 170, 190, 255] if light else [67, 79, 95, 255],
                    metallicFactor=0.28,
                    roughnessFactor=0.64,
                )
            )
            scene.add_geometry(mesh, node_name=name, geom_name=name)


def as2(scene):
    """Display only, with the factory body located relative to the rail datum."""
    model = URDF.load(str(AS2 / "urdf/as2.urdf"), load_meshes=False)
    model.update_cfg(
        {
            f"{leg}_{joint}_joint": angle
            for leg in ("FL", "FR", "RL", "RR")
            for joint, angle in (("thigh", 0.81), ("calf", -1.62))
        }
    )
    offset = trimesh.transformations.translation_matrix(-np.array(RAIL_MID) / 1000)
    for link in model.robot.links:
        for visual in link.visuals:
            mesh = trimesh.load_mesh(AS2 / "meshes" / Path(visual.geometry.mesh.filename).name)
            mesh.apply_transform(Y_UP @ offset @ model.get_transform(link.name, "base_link") @ visual.origin)
            rgb = [43, 54, 69] if link.name.endswith(("foot", "calf")) else [138, 154, 170]
            mesh.visual = trimesh.visual.TextureVisuals(
                material=trimesh.visual.material.PBRMaterial(
                    baseColorFactor=[*rgb, 255], metallicFactor=0.28, roughnessFactor=0.64
                )
            )
            name = "dog_" + link.name
            if link.inertial is not None:
                frame = offset @ model.get_transform(link.name, "base_link")
                center = (frame @ link.inertial.origin)[:3, 3] * 1000
                mesh.metadata.update(mass_kg=link.inertial.mass, com_rail_mm=center.tolist(), group="AS2")
            scene.add_geometry(mesh, node_name=name, geom_name=name)


def inspection_scene():
    scene = trimesh.Scene()
    for name, part, color in chain(carrier(), pod(), harness()):
        solid = part.val()
        if not solid.isValid() or len(solid.Solids()) != 1:
            raise ValueError(name)
        add_mesh(scene, name, solid, color)
    annotate_frame(scene)
    as2(scene)
    piper(scene)
    return scene
