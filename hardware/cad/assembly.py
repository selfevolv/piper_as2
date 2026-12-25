"""AS2 + standard PiPER layout. CAD dimensions in mm, URDF and glTF in m."""

import math
import xml.etree.ElementTree as ET
from pathlib import Path

import cadquery as cq
from trimesh.viewer.notebook import scene_to_html
from trimesh.visual import TextureVisuals
from trimesh.visual.material import PBRMaterial
from yourdfpy import URDF

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
AS2 = ROOT / "references/as2/robots/as2_description"
PIPER = ROOT / "references/piper/src/piper_description"

# Layout estimates only. rail_mid is on the top plane of the two rails.
RAIL_MID = (-10, 0, 86)
PLATE_MM = (110, 172, 8)
HOLE_CENTER_X = 0  # along the rails, relative to rail_mid
YAW_DEG = 0


def xyz_m(*mm):
    return " ".join(f"{v / 1000:.10g}" for v in mm)


def append_robot(robot, directory, filename, prefix, virtual_root):
    source = ET.parse(directory / "urdf" / filename)
    for link in source.findall("link"):
        if link.get("name") == virtual_root:
            continue
        name = prefix + link.attrib["name"]
        link.set("name", name)
        for mesh in link.iter("mesh"):
            path = directory / "meshes" / Path(mesh.attrib["filename"]).name
            mesh.set("filename", "../" + path.relative_to(ROOT).as_posix())
        robot.append(link)
    for joint in source.findall("joint"):
        if joint.find("parent").get("link") == virtual_root:
            continue
        joint.set("name", prefix + joint.attrib["name"])
        for tag in ("parent", "child"):
            ref = joint.find(tag)
            ref.set("link", prefix + ref.attrib["link"])
        robot.append(joint)


def attach(robot, parent, child, position, yaw=0):
    joint = ET.SubElement(robot, "joint", name=f"mount_{child}", type="fixed")
    ET.SubElement(joint, "parent", link=parent)
    ET.SubElement(joint, "child", link=child)
    ET.SubElement(joint, "origin", xyz=xyz_m(*position), rpy=f"0 0 {yaw}")


def assembly(deck=None):
    robot = ET.Element("robot", name="as2_piper_layout")
    append_robot(robot, AS2, "as2.urdf", "", "world")
    append_robot(robot, PIPER, "piper_description.urdf", "piper_", "dummy_link")

    # Approximate the sloped underside and slot from the manual cross section.
    rails = ET.SubElement(robot, "link", name="rail_mid")
    attach(robot, "base_link", "rail_mid", RAIL_MID)
    section = [(-10, -12), (10, -18), (10, 0), (3, 0), (3, -2),
               (5, -2), (5, -5), (3, -7), (-3, -7), (-5, -5),
               (-5, -2), (-3, -2), (-3, 0), (-10, 0)]
    for side, sign in (("left", 1), ("right", -1)):
        rail = (cq.Workplane("YZ", origin=(-70, 0, 0))
                .polyline([(sign * y, z) for y, z in section]).close().extrude(140))
        file = f"rail_{side}.stl"
        cq.exporters.export(rail, str(BUILD / file))
        visual = ET.SubElement(rails, "visual")
        ET.SubElement(visual, "origin", xyz=xyz_m(0, sign * 76, 0))
        ET.SubElement(ET.SubElement(visual, "geometry"), "mesh",
                      filename=file, scale="0.001 0.001 0.001")

    if deck is None:
        plate = ET.SubElement(robot, "link", name="bridge_placeholder")
        attach(robot, "rail_mid", plate.get("name"), (HOLE_CENTER_X, 0, PLATE_MM[2]))
        visual = ET.SubElement(plate, "visual")
        ET.SubElement(visual, "origin", xyz=xyz_m(0, 0, -PLATE_MM[2] / 2))
        ET.SubElement(ET.SubElement(visual, "geometry"), "box", size=xyz_m(*PLATE_MM))
        mount = plate.get("name")
    else:
        mount = deck(robot)
    # The hole group is at (-5, 0) in PiPER base_link. Rotate its offset too.
    yaw = math.radians(YAW_DEG)
    attach(robot, mount, "piper_base_link",
           (5 * math.cos(yaw), 5 * math.sin(yaw), 0), yaw)

    for link in robot.findall("link"):
        name = link.get("name")
        color = "0.76 0.8 0.84 1"
        if name.startswith("piper_"):
            color = "0.22 0.52 0.72 1"
        if name.endswith(("_calf", "_foot", "_hip", "link7", "link8")):
            color = "0.24 0.29 0.35 1"
        if name in ("rail_mid", "bridge_placeholder"):
            color = "0.96 0.59 0.16 1"
        for i, visual in enumerate(link.findall("visual")):
            visual.set("name", f"{name}_{i}")
            if (material := visual.find("material")) is not None:
                if material.get("name"):
                    continue
                visual.remove(material)
            material = ET.SubElement(visual, "material", name=f"{name}_{i}_material")
            ET.SubElement(material, "color", rgba=color)
    return robot


def build(stem="as2_piper", deck=None, *, arm_pose=None, viewer=scene_to_html):
    BUILD.mkdir(exist_ok=True)
    robot = assembly(deck)
    ET.indent(robot)
    path = BUILD / f"{stem}.urdf"
    ET.ElementTree(robot).write(path, encoding="utf-8", xml_declaration=True)
    model = URDF.load(str(path))
    # Display posture only, in radians and metres. Never sent to hardware.
    pose = arm_pose.copy() if arm_pose else {"piper_joint2": 1.25, "piper_joint3": -0.95,
            "piper_joint7": 0.018, "piper_joint8": -0.018}
    for leg in ("FL", "FR", "RL", "RR"):
        pose[f"{leg}_thigh_joint"] = 0.81
        pose[f"{leg}_calf_joint"] = -1.62
    model.update_cfg(pose)
    scene = model.scene
    if len(scene.geometry) != len(robot.findall("link/visual")):
        raise ValueError("Incomplete visual assembly")
    # glTF is Y-up. Keep the URDF's X-forward direction.
    scene.apply_transform([[1, 0, 0, 0], [0, 0, 1, 0], [0, -1, 0, 0], [0, 0, 0, 1]])
    for mesh in scene.geometry.values():
        material = PBRMaterial(baseColorFactor=mesh.visual.main_color,
                               metallicFactor=0.46, roughnessFactor=0.65)
        mesh.visual = TextureVisuals(material=material)
    scene.set_camera(angles=(math.radians(-15), math.radians(28), 0),
                     distance=1.55, center=scene.centroid)
    scene.export(path.with_suffix(".glb"))
    path.with_suffix(".html").write_text(viewer(scene), encoding="utf-8")


if __name__ == "__main__":
    build()
